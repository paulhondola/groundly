"""Privacy-safe normalization and verified probing for ACP host 5h/weekly quota usage."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import acp
from acp import schema

from groundly.web.schemas import ProviderUsage, UsagePool, UsageWindow

if TYPE_CHECKING:
    from groundly.web.acp_driver import AcpProfile, VerifiedLaunch

logger = logging.getLogger(__name__)

USAGE_TIMEOUT_S = 8.0
USAGE_TTL_S = 90.0
USAGE_ERROR_TTL_S = 30.0
_MAX_PROBE_OUTPUT_BYTES = 524_288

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


@dataclass(frozen=True)
class _CachedUsage:
    cache_key: tuple[Any, ...]
    usage: ProviderUsage | None
    expires_at: float


@dataclass
class _InFlightProbe:
    event: threading.Event
    result: ProviderUsage | None = None


_CACHE_LOCK = threading.Lock()
_USAGE_CACHE: dict[str, _CachedUsage] = {}
_IN_FLIGHT: dict[str, _InFlightProbe] = {}
_CACHE_GEN = 0


def clear_cache() -> None:
    """Clear all cached provider usage snapshots (primarily for test isolation)."""
    global _CACHE_GEN
    with _CACHE_LOCK:
        _CACHE_GEN += 1
        _USAGE_CACHE.clear()


def invalidate(provider_id: str | None = None) -> None:
    """Drop cached usage for one provider or all providers."""
    global _CACHE_GEN
    with _CACHE_LOCK:
        _CACHE_GEN += 1
        if provider_id is None:
            _USAGE_CACHE.clear()
        else:
            _USAGE_CACHE.pop(provider_id, None)


def has_reset_passed(resets_at: str | None, *, now: datetime | None = None) -> bool:
    """Return True when an ISO-8601 reset timestamp is already at or before `now`."""
    if not resets_at:
        return False
    try:
        parsed = datetime.fromisoformat(resets_at)
    except ValueError:
        return False
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    current = datetime.now(UTC) if now is None else now
    return parsed <= current


def _has_exhausted_reset_passed(entry: _CachedUsage, now_utc: datetime) -> bool:
    if entry.usage is None:
        return False
    return any(
        pool.exhausted and has_reset_passed(pool.resets_at, now=now_utc)
        for pool in entry.usage.pools
    )


def _is_entry_expired(entry: _CachedUsage, now_mono: float, now_utc: datetime) -> bool:
    if now_mono >= entry.expires_at:
        return True
    return _has_exhausted_reset_passed(entry, now_utc)


def cached_usage(profile_id: str, cache_key: tuple[Any, ...] | None = None) -> ProviderUsage | None:
    """Return a non-expired cached usage snapshot for `profile_id`, or `None`."""
    with _CACHE_LOCK:
        entry = _USAGE_CACHE.get(profile_id)
        if entry is None:
            return None
        if cache_key is not None and entry.cache_key != cache_key:
            return None
        if _is_entry_expired(entry, time.monotonic(), datetime.now(UTC)):
            _USAGE_CACHE.pop(profile_id, None)
            return None
        return entry.usage


async def _probe_agy_usage(
    profile: AcpProfile, verified: VerifiedLaunch, path_env: str
) -> ProviderUsage | None:
    from groundly.web import acp_driver

    with tempfile.TemporaryDirectory(prefix="groundly-usage-agy-") as tmp_dir:
        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                verified.cli.real_path,
                "usage",
                "--json",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                cwd=tmp_dir,
                env=acp_driver.build_subprocess_env(profile, path_env),
                start_new_session=True,
            )
            assert proc.stdout is not None
            raw = await asyncio.wait_for(
                proc.stdout.read(_MAX_PROBE_OUTPUT_BYTES + 1), timeout=USAGE_TIMEOUT_S
            )
            await asyncio.wait_for(proc.wait(), timeout=1.0)
            if proc.returncode != 0 or not raw or len(raw) > _MAX_PROBE_OUTPUT_BYTES:
                return None
            payload = json.loads(raw.decode("utf-8"))
            return normalize_agy_usage(payload)
        except (OSError, TimeoutError, UnicodeDecodeError, ValueError) as exc:
            logger.debug("agy usage probe failed: %s", type(exc).__name__)
            return None
        finally:
            if proc is not None:
                with contextlib.suppress(Exception):
                    await acp_driver.terminate_proc(proc, None, term_grace_s=1.0)


async def _probe_codex_usage(
    profile: AcpProfile, verified: VerifiedLaunch, path_env: str
) -> ProviderUsage | None:
    from groundly.web import acp_driver

    with tempfile.TemporaryDirectory(prefix="groundly-usage-codex-") as tmp_dir:
        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                verified.cli.real_path,
                "app-server",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                cwd=tmp_dir,
                env=acp_driver.build_subprocess_env(profile, path_env),
                start_new_session=True,
                limit=acp_driver.SUBPROCESS_LINE_LIMIT,
            )
            assert proc.stdin is not None and proc.stdout is not None
            stdin = proc.stdin
            stdout = proc.stdout

            async def _send(msg: dict[str, Any]) -> None:
                stdin.write((json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8"))
                await stdin.drain()

            async def _recv_id(target_id: int) -> dict[str, Any] | None:
                while True:
                    line = await stdout.readline()
                    if not line:
                        return None
                    stripped = line.strip()
                    if not stripped:
                        continue
                    obj = json.loads(stripped.decode("utf-8"))
                    if isinstance(obj, dict) and obj.get("id") == target_id:
                        return obj

            async def _run_rpc() -> ProviderUsage | None:
                await _send(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "clientInfo": {
                                "name": "groundly",
                                "version": acp_driver.GROUNDLY_VERSION,
                            },
                            "capabilities": {"experimentalApi": True},
                        },
                    }
                )
                init_resp = await _recv_id(1)
                if init_resp is None or "error" in init_resp:
                    return None
                await _send({"jsonrpc": "2.0", "method": "initialized"})
                await _send({"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read"})
                limits_resp = await _recv_id(2)
                if limits_resp is None or "error" in limits_resp:
                    return None
                return normalize_codex_usage(limits_resp)

            return await asyncio.wait_for(_run_rpc(), timeout=USAGE_TIMEOUT_S)
        except (
            OSError,
            TimeoutError,
            UnicodeDecodeError,
            ValueError,
            EOFError,
            asyncio.IncompleteReadError,
        ) as exc:
            logger.debug("codex usage probe failed: %s", type(exc).__name__)
            return None
        finally:
            if proc is not None:
                with contextlib.suppress(Exception):
                    await acp_driver.terminate_proc(proc, None, term_grace_s=1.0)


async def _probe_claude_usage(
    profile: AcpProfile, verified: VerifiedLaunch, path_env: str
) -> ProviderUsage | None:
    from groundly.web import acp_driver

    chunks: list[str] = []

    class _UsageProbeClient(acp_driver.ProbeClient):
        async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
            content = getattr(update, "content", None)
            if getattr(content, "type", None) == "text" and isinstance(
                text := getattr(content, "text", None), str
            ):
                chunks.append(text)

    with tempfile.TemporaryDirectory(prefix="groundly-usage-claude-") as tmp_dir:
        proc: asyncio.subprocess.Process | None = None
        conn: Any | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *verified.argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                cwd=tmp_dir,
                env=acp_driver.build_subprocess_env(profile, path_env),
                start_new_session=True,
                limit=acp_driver.SUBPROCESS_LINE_LIMIT,
            )
            assert proc.stdin is not None and proc.stdout is not None
            transport = acp_driver.StrictStdioTransport(proc.stdout, proc.stdin)
            conn = acp.connect_to_agent(
                _UsageProbeClient(),
                cast(Any, transport),
                use_unstable_protocol=True,
            )

            async def _run_prompt() -> ProviderUsage | None:
                init_resp = await conn.initialize(
                    protocol_version=acp.PROTOCOL_VERSION,
                    client_capabilities=acp_driver.client_capabilities(),
                    client_info=schema.Implementation(
                        name="groundly", version=acp_driver.GROUNDLY_VERSION
                    ),
                )
                if init_resp.protocol_version != acp.PROTOCOL_VERSION:
                    return None
                sess = await conn.new_session(cwd=tmp_dir, mcp_servers=[], **profile.session_meta)
                resp = await conn.prompt(
                    session_id=sess.session_id,
                    prompt=[schema.TextContentBlock(type="text", text="/usage")],
                )
                if getattr(resp, "stop_reason", None) == "refusal":
                    return None
                return normalize_claude_usage("".join(chunks))

            return await asyncio.wait_for(_run_prompt(), timeout=USAGE_TIMEOUT_S)
        except (
            acp.RequestError,
            OSError,
            TimeoutError,
            ValueError,
            EOFError,
            asyncio.IncompleteReadError,
            RuntimeError,
        ) as exc:
            logger.debug("claude usage probe failed: %s", type(exc).__name__)
            return None
        finally:
            if proc is not None:
                with contextlib.suppress(Exception):
                    await acp_driver.terminate_proc(proc, conn, term_grace_s=1.0)


def _probe_verified(
    profile: AcpProfile, verified: VerifiedLaunch, path_env: str
) -> ProviderUsage | None:
    from groundly.web import acp_driver

    if profile.id == "agy":
        return acp_driver.run_coro_sync(lambda: _probe_agy_usage(profile, verified, path_env))
    if profile.id == "codex":
        return acp_driver.run_coro_sync(lambda: _probe_codex_usage(profile, verified, path_env))
    if profile.id == "claude":
        return acp_driver.run_coro_sync(lambda: _probe_claude_usage(profile, verified, path_env))
    return None


def get_provider_usage(
    profile: AcpProfile,
    verified: VerifiedLaunch,
    path_env: str,
    *,
    force: bool = False,
    probe_on_miss: bool = True,
) -> ProviderUsage | None:
    """Return cached or freshly probed 5h/weekly usage for an already-verified ACP host."""
    if profile.id not in {"agy", "codex", "claude"}:
        return None

    in_flight: _InFlightProbe | None = None
    own_probe: _InFlightProbe | None = None
    probe_gen = 0
    with _CACHE_LOCK:
        if not force:
            entry = _USAGE_CACHE.get(profile.id)
            if entry is not None and entry.cache_key == verified.cache_key:
                now_mono = time.monotonic()
                now_utc = datetime.now(UTC)
                if not _is_entry_expired(entry, now_mono, now_utc):
                    return entry.usage
                reset_passed = _has_exhausted_reset_passed(entry, now_utc)
                _USAGE_CACHE.pop(profile.id, None)
                if not probe_on_miss and not reset_passed:
                    return None
            elif not probe_on_miss:
                return None
        in_flight = _IN_FLIGHT.get(profile.id)
        if in_flight is None:
            own_probe = _InFlightProbe(event=threading.Event())
            _IN_FLIGHT[profile.id] = own_probe
            probe_gen = _CACHE_GEN

    if in_flight is not None:
        in_flight.event.wait(timeout=USAGE_TIMEOUT_S + 2.0)
        return in_flight.result

    assert own_probe is not None
    usage: ProviderUsage | None = None
    try:
        usage = _probe_verified(profile, verified, path_env)
        own_probe.result = usage
        ttl = USAGE_TTL_S if usage is not None else USAGE_ERROR_TTL_S
        with _CACHE_LOCK:
            if _CACHE_GEN == probe_gen:
                _USAGE_CACHE[profile.id] = _CachedUsage(
                    cache_key=verified.cache_key,
                    usage=usage,
                    expires_at=time.monotonic() + ttl,
                )
        return usage
    finally:
        with _CACHE_LOCK:
            _IN_FLIGHT.pop(profile.id, None)
            own_probe.event.set()
