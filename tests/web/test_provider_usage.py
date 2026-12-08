"""Unit and subprocess-probe tests for provider usage quota schemas, caching, and normalization."""

from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from groundly.web import acp_driver, provider_usage
from groundly.web.provider_usage import (
    USAGE_ERROR_TTL_S,
    USAGE_TTL_S,
    cached_usage,
    clear_cache,
    get_provider_usage,
    invalidate,
    normalize_agy_usage,
    normalize_claude_usage,
    normalize_codex_usage,
)
from groundly.web.schemas import ProviderInfo, ProviderUsage, UsagePool, UsageWindow
from tests.web import fake_acp as fake_acp_helpers

_NOW = datetime(2026, 12, 8, 12, 50, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _reset_usage_cache() -> Any:
    clear_cache()
    yield
    clear_cache()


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


def _path_env(bin_dir: Path) -> str:
    return f"{bin_dir}{os.pathsep}/usr/bin"


def test_probe_agy_usage_executes_only_verified_binary_and_normalizes(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    count_file = tmp_path / "count.txt"
    agy_script = f"""#!{sys.executable}
import json, pathlib, sys
count_p = pathlib.Path({str(count_file)!r})
count_p.write_text(str(int(count_p.read_text()) + 1) if count_p.exists() else "1")
assert sys.argv[1:] == ["usage", "--json"], sys.argv
print(json.dumps({{
    "command": {{
        "name": "usage",
        "data": {{
            "groups": [
                {{
                    "name": "Gemini Models",
                    "description": "Models within this group: Gemini 4 Neon",
                    "buckets": [
                        {{"window": "5h", "remaining_fraction": 0.4, "reset_time": "2026-12-08T16:00:00Z"}},
                        {{"window": "weekly", "remaining_fraction": 0.25, "reset_time": "2026-12-12T00:00:00Z"}},
                    ],
                }},
                {{
                    "name": "Claude and GPT models",
                    "description": "Models within this group: Claude Opus 5.5",
                    "buckets": [
                        {{"window": "5h", "remaining_fraction": 1.0, "reset_time": "1970-01-01T00:00:00Z"}},
                    ],
                }},
            ]
        }},
    }}
}}))
"""
    _link, _real, meta = fake_acp_helpers.install_bundle_binary(
        tmp_path, bin_dir, cli_name="agy", bundle_id="dev.groundly.test.agy", body=agy_script
    )
    profile = fake_acp_helpers.qualify_profile(acp_driver.PROFILES["agy"], host_cli=meta)
    path_env = _path_env(bin_dir)
    verified = acp_driver.resolve_qualified_launch(profile, path_env)

    usage = get_provider_usage(profile, verified, path_env)
    assert usage is not None
    assert len(usage.pools) == 2
    assert usage.pools[0].five_hour is not None
    assert usage.pools[0].five_hour.used_percent == 60
    assert count_file.read_text() == "1"

    # Cached within TTL -> zero additional subprocess spawns
    again = get_provider_usage(profile, verified, path_env)
    assert again == usage
    assert count_file.read_text() == "1"

    # Binary change -> new cache_key invalidates immediately
    _link2, _real2, meta2 = fake_acp_helpers.install_bundle_binary(
        tmp_path / "v2",
        bin_dir,
        cli_name="agy",
        bundle_id="dev.groundly.test.agy",
        body=agy_script + "\n#v2\n",
        version="1.0.1",
    )
    profile2 = fake_acp_helpers.qualify_profile(acp_driver.PROFILES["agy"], host_cli=meta2)
    verified2 = acp_driver.resolve_qualified_launch(profile2, path_env)
    assert verified2.cache_key != verified.cache_key
    assert cached_usage("agy", verified2.cache_key) is None


def test_probe_codex_usage_speaks_app_server_jsonrpc(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    future_reset = int((datetime.now(UTC) + timedelta(hours=2)).timestamp())
    codex_script = f"""#!{sys.executable}
import json, sys
assert sys.argv[1:] == ["app-server"], sys.argv
init = json.loads(sys.stdin.readline())
assert init["method"] == "initialize"
assert init["params"]["capabilities"]["experimentalApi"] is True
print(json.dumps({{"id": init["id"], "result": {{}}}}), flush=True)
inited = json.loads(sys.stdin.readline())
assert inited["method"] == "initialized"
req = json.loads(sys.stdin.readline())
assert req["method"] == "account/rateLimits/read"
print(json.dumps({{
    "id": req["id"],
    "result": {{
        "ordinaryUsageAllowed": False,
        "accountId": "secret-account",
        "rateLimits": {{
            "primary": {{"usedPercent": 100, "windowDurationMins": 300, "resetsAt": {future_reset}}},
            "secondary": {{"usedPercent": 42, "windowDurationMins": 10080, "resetsAt": {future_reset + 86400}}},
        }},
    }},
}}), flush=True)
"""
    _cli_link, _cli_real, cli_meta = fake_acp_helpers.install_bundle_binary(
        tmp_path, bin_dir, cli_name="codex", bundle_id="dev.groundly.test.codex", body=codex_script
    )
    _adp_link, _adp_real, adp_meta = fake_acp_helpers.install_npm_binary(
        tmp_path,
        bin_dir,
        package_name="@agentclientprotocol/codex-acp",
        bin_name="codex-acp",
        body=f"#!{sys.executable}\n",
    )
    profile = fake_acp_helpers.qualify_profile(
        acp_driver.PROFILES["codex"], host_cli=cli_meta, adapter=adp_meta
    )
    path_env = _path_env(bin_dir)
    verified = acp_driver.resolve_qualified_launch(profile, path_env)

    usage = get_provider_usage(profile, verified, path_env)
    assert usage is not None
    assert usage.exhausted is True
    assert usage.pools[0].five_hour is not None
    assert usage.pools[0].five_hour.used_percent == 100
    assert usage.pools[0].weekly is not None
    assert usage.pools[0].weekly.used_percent == 42
    assert "secret-account" not in usage.model_dump_json()


def test_probe_claude_usage_runs_hardened_acp_session_prompt(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    session_meta_log = tmp_path / "claude-meta.json"
    adapter_script = f"""#!{sys.executable}
import asyncio, json, pathlib, sys
import acp
from acp import schema

class FakeClaude:
    def on_connect(self, conn):
        self._conn = conn
    async def initialize(self, protocol_version, client_capabilities=None, client_info=None, **kwargs):
        return schema.InitializeResponse(protocol_version=acp.PROTOCOL_VERSION, agent_capabilities=schema.AgentCapabilities())
    async def new_session(self, cwd, mcp_servers=None, **kwargs):
        pathlib.Path({str(session_meta_log)!r}).write_text(json.dumps({{"mcp_servers": mcp_servers, "kwargs": kwargs}}))
        return schema.NewSessionResponse(session_id="u-1")
    async def prompt(self, session_id, prompt, **kwargs):
        assert len(prompt) == 1 and prompt[0].text == "/usage"
        md = (
            "## Usage\\n\\n"
            "> Claude pro subscription usage\\n\\n"
            "### Limits\\n\\n"
            "**5-hour limit** — **12%** · Resets Dec 8, 5:30 PM GMT+2\\n\\n"
            "**Weekly · all models** — **88%** · Resets Dec 9, 6:00 PM GMT+2\\n\\n"
            "### What’s using your limits?\\n\\n"
            "| MCP server | Usage |\\n| ccd_turn | 5% |\\n"
        )
        await self._conn.session_update(
            session_id=session_id,
            update=schema.AgentMessageChunk(
                session_update="agent_message_chunk",
                content=schema.TextContentBlock(type="text", text=md),
            ),
        )
        return schema.PromptResponse(stop_reason="end_turn")

asyncio.run(acp.run_agent(FakeClaude(), use_unstable_protocol=True))
"""
    _cli_link, _cli_real, cli_meta = fake_acp_helpers.install_bundle_binary(
        tmp_path,
        bin_dir,
        cli_name="claude",
        bundle_id="dev.groundly.test.claude",
        body=f"#!{sys.executable}\n",
    )
    _adp_link, _adp_real, adp_meta = fake_acp_helpers.install_npm_binary(
        tmp_path,
        bin_dir,
        package_name="@agentclientprotocol/claude-agent-acp",
        bin_name="claude-agent-acp",
        body=adapter_script,
    )
    profile = fake_acp_helpers.qualify_profile(
        acp_driver.PROFILES["claude"], host_cli=cli_meta, adapter=adp_meta
    )
    path_env = _path_env(bin_dir)
    verified = acp_driver.resolve_qualified_launch(profile, path_env)

    usage = get_provider_usage(profile, verified, path_env)
    assert usage is not None
    assert usage.pools[0].five_hour is not None
    assert usage.pools[0].five_hour.used_percent == 12
    assert usage.pools[0].weekly is not None
    assert usage.pools[0].weekly.used_percent == 88
    assert "ccd_turn" not in usage.model_dump_json()

    recorded = json.loads(session_meta_log.read_text())
    assert recorded["mcp_servers"] == []
    assert recorded["kwargs"]["claudeCode"]["options"]["tools"] == []
    assert recorded["kwargs"]["claudeCode"]["options"]["strictMcpConfig"] is True


def test_probe_timeout_kills_pgroup_and_negative_caches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    pid_file = tmp_path / "pid.txt"
    count_file = tmp_path / "count.txt"
    hanging_agy = f"""#!{sys.executable}
import pathlib, subprocess, sys, time
count_p = pathlib.Path({str(count_file)!r})
count_p.write_text(str(int(count_p.read_text()) + 1) if count_p.exists() else "1")
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
pathlib.Path({str(pid_file)!r}).write_text(f"{{child.pid}}")
time.sleep(60)
"""
    _link, _real, meta = fake_acp_helpers.install_bundle_binary(
        tmp_path, bin_dir, cli_name="agy", bundle_id="dev.groundly.test.agy", body=hanging_agy
    )
    profile = fake_acp_helpers.qualify_profile(acp_driver.PROFILES["agy"], host_cli=meta)
    path_env = _path_env(bin_dir)
    verified = acp_driver.resolve_qualified_launch(profile, path_env)

    monkeypatch.setattr(provider_usage, "USAGE_TIMEOUT_S", 0.2)
    usage = get_provider_usage(profile, verified, path_env)
    assert usage is None
    assert count_file.read_text() == "1"

    child_pid = int(pid_file.read_text())
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        try:
            os.kill(child_pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail(f"grandchild {child_pid} survived timeout cleanup")

    assert USAGE_ERROR_TTL_S > 0
    assert get_provider_usage(profile, verified, path_env) is None
    assert count_file.read_text() == "1"

    invalidate("agy")
    assert get_provider_usage(profile, verified, path_env) is None
    assert count_file.read_text() == "2"


def test_cache_expires_immediately_at_resets_at_and_coalesces_concurrent_probes(
    tmp_path: Path,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    count_file = tmp_path / "count.txt"
    past_reset = (datetime.now(UTC) - timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    state_file = tmp_path / "state.json"
    state_file.write_text(
        json.dumps(
            {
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
                                        "reset_time": past_reset,
                                    }
                                ],
                            }
                        ]
                    }
                }
            }
        )
    )
    slow_agy = f"""#!{sys.executable}
import pathlib, sys, time
count_p = pathlib.Path({str(count_file)!r})
count_p.write_text(str(int(count_p.read_text()) + 1) if count_p.exists() else "1")
time.sleep(0.15)
sys.stdout.write(pathlib.Path({str(state_file)!r}).read_text())
"""
    _link, _real, meta = fake_acp_helpers.install_bundle_binary(
        tmp_path, bin_dir, cli_name="agy", bundle_id="dev.groundly.test.agy", body=slow_agy
    )
    profile = fake_acp_helpers.qualify_profile(acp_driver.PROFILES["agy"], host_cli=meta)
    path_env = _path_env(bin_dir)
    verified = acp_driver.resolve_qualified_launch(profile, path_env)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(lambda _: get_provider_usage(profile, verified, path_env), range(4))
        )
    assert all(r is not None and r.exhausted for r in results)
    assert count_file.read_text() == "1"

    assert USAGE_TTL_S > 30
    assert cached_usage("agy", verified.cache_key) is None
    state_file.write_text(
        json.dumps(
            {
                "command": {
                    "data": {
                        "groups": [
                            {
                                "name": "Gemini Models",
                                "description": "Models within this group: Gemini 4 Neon",
                                "buckets": [
                                    {
                                        "window": "5h",
                                        "remaining_fraction": 1.0,
                                        "reset_time": "1970-01-01T00:00:00Z",
                                    }
                                ],
                            }
                        ]
                    }
                }
            }
        )
    )
    refreshed = get_provider_usage(profile, verified, path_env)
    assert refreshed is not None
    assert refreshed.exhausted is False
    assert count_file.read_text() == "2"


def test_unknown_profile_returns_none_without_spawning(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = tmp_path / "ran.txt"
    script = f'#!/bin/sh\necho ran >> "{marker}"\n'
    _link, _real, meta = fake_acp_helpers.install_bundle_binary(
        tmp_path, bin_dir, cli_name="fourth", bundle_id="dev.groundly.test.fourth", body=script
    )
    fourth = fake_acp_helpers.qualify_profile(
        acp_driver.AcpProfile(
            id="fourth",
            label="Fourth",
            cli_name="fourth",
            adapter_bin=None,
            adapter_package=None,
            cli_args=("acp",),
            target_mode="default",
            skill_delivery="system_prompt",
        ),
        host_cli=meta,
    )
    path_env = _path_env(bin_dir)
    verified = acp_driver.resolve_qualified_launch(fourth, path_env)
    assert get_provider_usage(fourth, verified, path_env) is None
    assert not marker.exists()


def test_probe_on_miss_false_uses_cache_only_and_reprobes_after_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _link, _real, meta = fake_acp_helpers.install_bundle_binary(
        tmp_path, bin_dir, cli_name="agy", bundle_id="dev.groundly.test.agy", body="#!/bin/sh\n"
    )
    profile = fake_acp_helpers.qualify_profile(acp_driver.PROFILES["agy"], host_cli=meta)
    path_env = _path_env(bin_dir)
    verified = acp_driver.resolve_qualified_launch(profile, path_env)

    past_reset = (datetime.now(UTC) - timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    future_reset = (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    healthy = ProviderUsage(
        pools=[
            UsagePool(
                id="gemini",
                label="Gemini Models",
                five_hour=UsageWindow(window="5h", used_percent=15, resets_at=future_reset),
            )
        ],
        exhausted=False,
        checked_at="2026-12-08T12:50:00Z",
    )
    refreshed = ProviderUsage(
        pools=[
            UsagePool(
                id="gemini",
                label="Gemini Models",
                five_hour=UsageWindow(window="5h", used_percent=5, resets_at=future_reset),
            )
        ],
        exhausted=False,
        checked_at="2026-12-08T12:51:00Z",
    )
    responses = iter([healthy, refreshed])
    probe_calls = 0

    def _fake_probe(_profile: Any, _verified: Any, _path_env: str) -> ProviderUsage:
        nonlocal probe_calls
        probe_calls += 1
        return next(responses)

    monkeypatch.setattr(provider_usage, "_probe_verified", _fake_probe)

    # Empty cache: probe_on_miss=False returns None without probing.
    assert get_provider_usage(profile, verified, path_env, probe_on_miss=False) is None
    assert probe_calls == 0

    # Populate cache, then verify cache hit with probe_on_miss=False.
    assert get_provider_usage(profile, verified, path_env) == healthy
    assert probe_calls == 1
    assert get_provider_usage(profile, verified, path_env, probe_on_miss=False) == healthy
    assert probe_calls == 1

    # Invalidated cache: probe_on_miss=False does not re-probe.
    invalidate("agy")
    assert get_provider_usage(profile, verified, path_env, probe_on_miss=False) is None
    assert probe_calls == 1

    # Normal TTL expiry (non-exhausted): probe_on_miss=False returns None and evicts.
    provider_usage._USAGE_CACHE["agy"] = provider_usage._CachedUsage(
        cache_key=verified.cache_key,
        usage=healthy,
        expires_at=time.monotonic() - 1.0,
    )
    assert get_provider_usage(profile, verified, path_env, probe_on_miss=False) is None
    assert cached_usage("agy", verified.cache_key) is None
    assert probe_calls == 1

    # Exhausted entry whose resets_at has passed: probe_on_miss=False forces one fresh probe.
    exhausted_past = ProviderUsage(
        pools=[
            UsagePool(
                id="gemini",
                label="Gemini Models",
                five_hour=UsageWindow(window="5h", used_percent=100, resets_at=past_reset),
                exhausted=True,
                resets_at=past_reset,
            )
        ],
        exhausted=True,
        resets_at=past_reset,
        checked_at="2026-12-08T12:49:00Z",
    )
    provider_usage._USAGE_CACHE["agy"] = provider_usage._CachedUsage(
        cache_key=verified.cache_key,
        usage=exhausted_past,
        expires_at=time.monotonic() + 90.0,
    )
    assert get_provider_usage(profile, verified, path_env, probe_on_miss=False) == refreshed
    assert probe_calls == 2
    assert cached_usage("agy", verified.cache_key) == refreshed
