"""Unit tests for provider usage quota schemas, privacy filtering, and normalization."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from groundly.web.provider_usage import (
    normalize_agy_usage,
    normalize_claude_usage,
    normalize_codex_usage,
)
from groundly.web.schemas import ProviderInfo, ProviderUsage, UsagePool, UsageWindow

_NOW = datetime(2026, 12, 8, 12, 50, 0, tzinfo=UTC)


def test_usage_schema_bounds_and_pool_id_grammar() -> None:
    win = UsageWindow(window="5h", used_percent=55, resets_at="2026-12-08T14:29:09Z")
    pool = UsagePool(id="gemini", label="Gemini Models", five_hour=win)
    usage = ProviderUsage(pools=[pool], exhausted=False, checked_at="2026-12-08T12:50:00Z")
    info = ProviderInfo(
        id="agy",
        label="Antigravity",
        available=True,
        reason=None,
        supports_default_model=True,
        models=None,
        usage=usage,
    )
    assert info.usage is not None
    assert info.usage.pools[0].five_hour is not None
    assert info.usage.pools[0].five_hour.used_percent == 55

    with pytest.raises(ValidationError):
        UsageWindow(window="5h", used_percent=101)

    with pytest.raises(ValidationError):
        UsageWindow(window="weekly", used_percent=-1)

    with pytest.raises(ValidationError):
        UsagePool(id="Invalid Pool!")


def test_normalize_agy_usage_extracts_both_pools_and_normalizes_epoch0() -> None:
    payload = {
        "conversation_id": "secret-conv-123",
        "status": "SUCCESS",
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "description": (
                            "Models within this group: Gemini 4 Neon, Gemini 4 Carbon, "
                            "Gemini 4 Hydrogen, Orchestrator (Neon)"
                        ),
                        "buckets": [
                            {
                                "id": "gemini-weekly",
                                "name": "Weekly Limit Remaining",
                                "window": "weekly",
                                "remaining_fraction": 0.17765291035175323,
                                "reset_time": "2026-12-13T00:28:21Z",
                            },
                            {
                                "id": "gemini-5h",
                                "name": "Five Hour Limit Remaining",
                                "window": "5h",
                                "remaining_fraction": 0.44935867190361023,
                                "reset_time": "2026-12-08T14:29:09Z",
                            },
                        ],
                    },
                    {
                        "name": "Claude and GPT models",
                        "description": "Models within this group: Claude Opus 5.5, Claude Sonnet 5.5",
                        "buckets": [
                            {
                                "id": "3p-weekly",
                                "window": "weekly",
                                "remaining_fraction": 1,
                                "reset_time": "1970-01-01T00:00:00Z",
                            },
                            {
                                "id": "3p-5h",
                                "window": "5h",
                                "remaining_fraction": 1,
                                "reset_time": "1970-01-01T00:00:00Z",
                            },
                        ],
                    },
                ]
            },
        },
    }

    usage = normalize_agy_usage(payload, checked_at=_NOW)
    assert usage is not None
    assert usage.exhausted is False
    assert usage.checked_at == "2026-12-08T12:50:00Z"
    assert len(usage.pools) == 2

    gemini, three_p = usage.pools
    assert gemini.id == "gemini"
    assert gemini.label == "Gemini Models"
    assert gemini.model_labels == [
        "Gemini 4 Neon",
        "Gemini 4 Carbon",
        "Gemini 4 Hydrogen",
        "Orchestrator (Neon)",
    ]
    assert gemini.five_hour is not None
    assert gemini.five_hour.used_percent == 55
    assert gemini.five_hour.resets_at == "2026-12-08T14:29:09Z"
    assert gemini.weekly is not None
    assert gemini.weekly.used_percent == 82
    assert gemini.weekly.resets_at == "2026-12-13T00:28:21Z"
    assert gemini.exhausted is False

    assert three_p.id == "claude_gpt"
    assert three_p.label == "Claude and GPT models"
    assert three_p.model_labels == ["Claude Opus 5.5", "Claude Sonnet 5.5"]
    assert three_p.five_hour is not None
    assert three_p.five_hour.used_percent == 0
    assert three_p.five_hour.resets_at is None
    assert three_p.weekly is not None
    assert three_p.weekly.used_percent == 0
    assert three_p.weekly.resets_at is None
    assert "secret-conv-123" not in usage.model_dump_json()


def test_normalize_agy_usage_partial_and_full_exhaustion() -> None:
    partial_payload = {
        "command": {
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "description": "Models within this group: Gemini 4 Neon",
                        "buckets": [
                            {
                                "window": "5h",
                                "remaining_fraction": 0.0,
                                "reset_time": "2026-12-08T16:00:00Z",
                            },
                            {
                                "window": "weekly",
                                "remaining_fraction": 0.5,
                                "reset_time": "2026-12-12T00:00:00Z",
                            },
                        ],
                    },
                    {
                        "name": "Claude and GPT models",
                        "description": "Models within this group: Claude Opus 5.5",
                        "buckets": [
                            {
                                "window": "5h",
                                "remaining_fraction": 0.9,
                                "reset_time": "2026-12-08T17:00:00Z",
                            }
                        ],
                    },
                ]
            }
        }
    }
    partial = normalize_agy_usage(partial_payload, checked_at=_NOW)
    assert partial is not None
    assert partial.pools[0].exhausted is True
    assert partial.pools[0].resets_at == "2026-12-08T16:00:00Z"
    assert partial.pools[1].exhausted is False
    assert partial.exhausted is False
    assert partial.resets_at is None

    full_payload = {
        "command": {
            "data": {
                "groups": [
                    partial_payload["command"]["data"]["groups"][0],
                    {
                        "name": "Claude and GPT models",
                        "description": "Models within this group: Claude Opus 5.5",
                        "buckets": [
                            {
                                "window": "weekly",
                                "remaining_fraction": 0.0,
                                "reset_time": "2026-12-09T10:00:00Z",
                            }
                        ],
                    },
                ]
            }
        }
    }
    full = normalize_agy_usage(full_payload, checked_at=_NOW)
    assert full is not None
    assert full.exhausted is True
    assert full.resets_at == "2026-12-08T16:00:00Z"


def test_normalize_codex_usage_strips_pii_and_handles_api_key_none() -> None:
    exhausted_payload = {
        "ordinaryUsageAllowed": False,
        "accountId": "cd836a6e-e150-4aa0-b138-89716be1deb7",
        "planType": "plus",
        "credits": {"hasCredits": False, "balance": "0"},
        "rateLimitUpsell": {"banner_type": "plus_rate_limit_reached", "title": "Upgrade"},
        "rateLimits": {
            "limitId": "codex",
            "primary": {"usedPercent": 100, "windowDurationMins": 300, "resetsAt": 1796734520},
            "secondary": {"usedPercent": 28, "windowDurationMins": 10080, "resetsAt": 1797285655},
            "planType": "plus",
        },
    }
    usage = normalize_codex_usage(exhausted_payload, checked_at=_NOW)
    assert usage is not None
    assert usage.exhausted is True
    assert usage.resets_at == "2026-12-08T12:55:20Z"
    assert len(usage.pools) == 1
    pool = usage.pools[0]
    assert pool.id == "default"
    assert pool.label is None
    assert pool.five_hour is not None
    assert pool.five_hour.used_percent == 100
    assert pool.five_hour.resets_at == "2026-12-08T12:55:20Z"
    assert pool.weekly is not None
    assert pool.weekly.used_percent == 28
    assert pool.weekly.resets_at == "2026-12-14T22:00:55Z"

    dumped = usage.model_dump_json()
    for secret in ("cd836a6e", "plus_rate_limit_reached", "credits", "planType", "accountId"):
        assert secret not in dumped

    assert normalize_codex_usage({"ordinaryUsageAllowed": True, "rateLimits": None}) is None
    assert normalize_codex_usage("not-a-dict") is None


def test_normalize_claude_usage_parses_limits_and_strips_local_diagnostics() -> None:
    markdown = """## Usage

> Claude pro subscription usage

### Limits

**5-hour limit** — **0%** · Resets Dec 8, 5:30 PM GMT+2

`░░░░░░░░░░░░░░░░░░░░`

**Weekly · all models** — **97%** · Resets Dec 9, 6:00 PM GMT+2

`███████████████████░`

---

### This session

| Cost | API time | Active |
|:--|:--|:--|
| $0.00 | 0s | 3s |

---

### What’s using your limits?

**Last 7d** · 2439 requests · 66 sessions

| MCP server | Usage |
|:--|--:|
| ccd_turn | `█░░░░░░░░░░░░░░░░░░░` 5% |
| Claude Browser | `█░░░░░░░░░░░░░░░░░░░` 4% |
"""
    usage = normalize_claude_usage(markdown, checked_at=_NOW)
    assert usage is not None
    assert usage.exhausted is False
    assert len(usage.pools) == 1
    pool = usage.pools[0]
    assert pool.five_hour is not None
    assert pool.five_hour.used_percent == 0
    assert pool.five_hour.resets_label == "Dec 8, 5:30 PM GMT+2"
    assert pool.weekly is not None
    assert pool.weekly.used_percent == 97
    assert pool.weekly.resets_label == "Dec 9, 6:00 PM GMT+2"

    dumped = usage.model_dump_json()
    for sensitive in ("ccd_turn", "Claude Browser", "2439", "$0.00", "subscription"):
        assert sensitive not in dumped

    # Exhausted Claude week/5h sets exhausted=True and surfaces resets_label
    exhausted_md = """## Usage

### Limits

**5-hour limit** — **100%** · Resets Dec 8, 6:00 PM GMT+2
"""
    ex = normalize_claude_usage(exhausted_md, checked_at=_NOW)
    assert ex is not None
    assert ex.exhausted is True
    assert ex.resets_label == "Dec 8, 6:00 PM GMT+2"

    # Missing Limits section (e.g. API key user or upstream format drift) -> None
    assert normalize_claude_usage("## Usage\n\n### This session\n| Cost |\n|$0.00|") is None
