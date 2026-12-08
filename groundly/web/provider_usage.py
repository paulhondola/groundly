"""Privacy-safe normalization and verified probing for ACP host 5h/weekly quota usage."""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from typing import Any

from groundly.web.schemas import ProviderUsage, UsagePool, UsageWindow

_EPOCH_CUTOFF_S = 86_400
_MODELS_PREFIX = "Models within this group:"
_LIMITS_HEADER = "### Limits"
_CLAUDE_LIMIT_RE = re.compile(
    r"^\*\*(?P<label>[^*]+)\*\*\s+[—–-]\s+\*\*(?P<pct>\d{1,3})%\*\*"
    r"(?:\s+·\s+Resets\s+(?P<reset>.+))?$"
)
_POOL_ID_MAP = {
    "gemini models": "gemini",
    "claude and gpt models": "claude_gpt",
}


def _utc_iso(dt: datetime | None = None) -> str:
    target = datetime.now(UTC) if dt is None else dt.astimezone(UTC)
    return target.strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_iso_reset(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    if parsed.timestamp() <= _EPOCH_CUTOFF_S:
        return None
    return parsed.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_epoch_reset(raw: object) -> str | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    if not math.isfinite(raw) or raw <= _EPOCH_CUTOFF_S:
        return None
    return datetime.fromtimestamp(raw, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clamp_percent(value: float) -> int:
    if not math.isfinite(value):
        return 0
    return max(0, min(100, round(value)))


def _slug_pool_id(name: str, fallback_index: int) -> str:
    mapped = _POOL_ID_MAP.get(name.strip().lower())
    if mapped is not None:
        return mapped
    slug = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")[:32]
    if slug and slug[0].isalnum():
        return slug
    return f"pool_{fallback_index}"


def _parse_model_labels(description: object) -> list[str]:
    if not isinstance(description, str) or _MODELS_PREFIX not in description:
        return []
    after = description.split(_MODELS_PREFIX, 1)[1]
    return [part.strip() for part in after.split(",") if part.strip()]


def _pool_blocking_reset(
    windows: tuple[UsageWindow | None, ...], *, force_exhausted: bool = False
) -> tuple[bool, str | None, str | None]:
    exhausted_windows = [w for w in windows if w is not None and w.used_percent >= 100]
    exhausted = force_exhausted or bool(exhausted_windows)
    if not exhausted:
        return False, None, None
    candidates = exhausted_windows or [w for w in windows if w is not None]
    iso_resets = sorted(w.resets_at for w in candidates if w.resets_at is not None)
    if iso_resets:
        return True, iso_resets[0], None
    labels = [w.resets_label for w in candidates if w.resets_label]
    return True, None, labels[0] if labels else None


def _aggregate_usage(
    pools: list[UsagePool], *, checked_at: datetime | None = None
) -> ProviderUsage:
    all_exhausted = bool(pools) and all(pool.exhausted for pool in pools)
    resets_at: str | None = None
    resets_label: str | None = None
    if all_exhausted:
        iso_resets = sorted(pool.resets_at for pool in pools if pool.resets_at is not None)
        if iso_resets:
            resets_at = iso_resets[0]
        else:
            labels = [pool.resets_label for pool in pools if pool.resets_label]
            if labels:
                resets_label = labels[0]
    return ProviderUsage(
        pools=pools,
        exhausted=all_exhausted,
        resets_at=resets_at,
        resets_label=resets_label,
        checked_at=_utc_iso(checked_at),
    )


def normalize_agy_usage(
    payload: object, *, checked_at: datetime | None = None
) -> ProviderUsage | None:
    """Normalize `agy usage --json` output into privacy-safe quota pools."""
    if not isinstance(payload, dict):
        return None
    command = payload.get("command")
    if not isinstance(command, dict):
        return None
    data = command.get("data")
    if not isinstance(data, dict):
        return None
    groups = data.get("groups")
    if not isinstance(groups, list) or not groups:
        return None

    pools: list[UsagePool] = []
    seen_ids: set[str] = set()
    for idx, group in enumerate(groups):
        if not isinstance(group, dict):
            continue
        name = group.get("name")
        label = name.strip() if isinstance(name, str) and name.strip() else f"Pool {idx + 1}"
        pool_id = _slug_pool_id(label, idx + 1)
        if pool_id in seen_ids:
            pool_id = f"{pool_id[:28]}_{idx + 1}"
        seen_ids.add(pool_id)

        five_hour: UsageWindow | None = None
        weekly: UsageWindow | None = None
        buckets = group.get("buckets")
        if isinstance(buckets, list):
            for bucket in buckets:
                if not isinstance(bucket, dict):
                    continue
                window_name = bucket.get("window")
                rem = bucket.get("remaining_fraction")
                if window_name not in {"5h", "weekly"} or isinstance(rem, bool):
                    continue
                if not isinstance(rem, (int, float)) or not math.isfinite(rem):
                    continue
                used_pct = _clamp_percent((1.0 - float(rem)) * 100.0)
                win = UsageWindow(
                    window=window_name,
                    used_percent=used_pct,
                    resets_at=_normalize_iso_reset(bucket.get("reset_time")),
                )
                if window_name == "5h":
                    five_hour = win
                else:
                    weekly = win

        if five_hour is None and weekly is None:
            continue
        exhausted, resets_at, resets_label = _pool_blocking_reset((five_hour, weekly))
        pools.append(
            UsagePool(
                id=pool_id,
                label=label,
                model_labels=_parse_model_labels(group.get("description")),
                five_hour=five_hour,
                weekly=weekly,
                exhausted=exhausted,
                resets_at=resets_at,
                resets_label=resets_label,
            )
        )

    if not pools:
        return None
    return _aggregate_usage(pools, checked_at=checked_at)


def _codex_window(raw: object, default_kind: str) -> UsageWindow | None:
    if not isinstance(raw, dict):
        return None
    pct = raw.get("usedPercent")
    if isinstance(pct, bool) or not isinstance(pct, (int, float)):
        return None
    mins = raw.get("windowDurationMins")
    if isinstance(mins, (int, float)) and not isinstance(mins, bool):
        kind = "5h" if mins <= 1440 else "weekly"
    else:
        kind = default_kind
    window_kind = "5h" if kind == "5h" else "weekly"
    return UsageWindow(
        window=window_kind,
        used_percent=_clamp_percent(float(pct)),
        resets_at=_normalize_epoch_reset(raw.get("resetsAt")),
    )


def normalize_codex_usage(
    payload: object, *, checked_at: datetime | None = None
) -> ProviderUsage | None:
    """Normalize Codex `account/rateLimits/read` result, stripping account metadata."""
    if not isinstance(payload, dict):
        return None
    source: dict[str, Any] = payload
    if isinstance(payload.get("result"), dict):
        source = payload["result"]
    rate_limits = source.get("rateLimits")
    if not isinstance(rate_limits, dict):
        return None

    five_hour: UsageWindow | None = None
    weekly: UsageWindow | None = None
    for raw_win, default_kind in (
        (rate_limits.get("primary"), "5h"),
        (rate_limits.get("secondary"), "weekly"),
    ):
        parsed = _codex_window(raw_win, default_kind)
        if parsed is None:
            continue
        if parsed.window == "5h" and five_hour is None:
            five_hour = parsed
        elif parsed.window == "weekly" and weekly is None:
            weekly = parsed

    if five_hour is None and weekly is None:
        return None

    ordinary_allowed = source.get("ordinaryUsageAllowed")
    force_exhausted = ordinary_allowed is False
    exhausted, resets_at, resets_label = _pool_blocking_reset(
        (five_hour, weekly), force_exhausted=force_exhausted
    )
    pool = UsagePool(
        id="default",
        label=None,
        model_labels=[],
        five_hour=five_hour,
        weekly=weekly,
        exhausted=exhausted,
        resets_at=resets_at,
        resets_label=resets_label,
    )
    return _aggregate_usage([pool], checked_at=checked_at)


def normalize_claude_usage(
    markdown: str, *, checked_at: datetime | None = None
) -> ProviderUsage | None:
    """Parse only the `### Limits` section of Claude ACP `/usage` Markdown output."""
    if not isinstance(markdown, str) or _LIMITS_HEADER not in markdown:
        return None

    in_limits = False
    five_hour: UsageWindow | None = None
    weekly: UsageWindow | None = None
    for raw_line in markdown.splitlines():
        line = raw_line.strip()
        if not in_limits:
            if line == _LIMITS_HEADER:
                in_limits = True
            continue
        if line == "---" or (line.startswith("### ") and line != _LIMITS_HEADER):
            break
        match = _CLAUDE_LIMIT_RE.match(line)
        if not match:
            continue
        label = match.group("label").strip().lower()
        pct = _clamp_percent(float(int(match.group("pct"))))
        reset_raw = match.group("reset")
        reset_label = reset_raw.strip() if reset_raw and reset_raw.strip() else None
        if "5-hour" in label or "5h" in label:
            five_hour = UsageWindow(window="5h", used_percent=pct, resets_label=reset_label)
        elif label == "weekly · all models" or (label.startswith("weekly") and weekly is None):
            weekly = UsageWindow(window="weekly", used_percent=pct, resets_label=reset_label)

    if five_hour is None and weekly is None:
        return None

    exhausted, resets_at, resets_label = _pool_blocking_reset((five_hour, weekly))
    pool = UsagePool(
        id="default",
        label=None,
        model_labels=[],
        five_hour=five_hour,
        weekly=weekly,
        exhausted=exhausted,
        resets_at=resets_at,
        resets_label=resets_label,
    )
    return _aggregate_usage([pool], checked_at=checked_at)
