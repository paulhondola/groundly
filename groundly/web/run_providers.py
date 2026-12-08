"""Discover ACP-capable agent CLIs on the serving machine and resolve run drivers."""

import sys
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from itertools import repeat

from groundly.web import provider_usage, shell_path
from groundly.web.acp_driver import (
    ACP_PROFILES,
    AcpDriver,
    AcpProfile,
    assert_profile_isolation_capable,
    index_profiles,
    validate_profile_id,
)
from groundly.web.driver import AgentDriver, RunError
from groundly.web.schemas import ProviderInfo, ProviderUsage, RunSelection, UsagePool


def build_drivers(
    profiles: Sequence[AcpProfile] | Mapping[str, AcpProfile] = ACP_PROFILES,
) -> tuple[AgentDriver, ...]:
    """Derive ordered AgentDrivers once from a validated ACP profile collection."""
    lookup = index_profiles(profiles)
    return tuple(AcpDriver(profile) for profile in lookup.values())


def driver_lookup(drivers: Sequence[AgentDriver]) -> dict[str, AgentDriver]:
    """Validate driver IDs, profile consistency, and isolation capability."""
    lookup: dict[str, AgentDriver] = {}
    for driver in drivers:
        validate_profile_id(driver.id)
        profile = getattr(driver, "profile", None)
        if isinstance(profile, AcpProfile):
            if driver.id != profile.id:
                raise ValueError(
                    f"ACP profile/key mismatch: driver.id {driver.id!r} != profile.id {profile.id!r}"
                )
            assert_profile_isolation_capable(profile, exc_type=ValueError)
        if driver.id in lookup:
            raise ValueError(f"duplicate ACP driver id {driver.id!r}")
        lookup[driver.id] = driver
    return lookup


DRIVERS: tuple[AgentDriver, ...] = build_drivers(ACP_PROFILES)


def default_selection(drivers: Sequence[AgentDriver] | None = None) -> RunSelection | None:
    """Return the fallback selection targeting the first registered profile, if any."""
    active = tuple(driver_lookup(DRIVERS if drivers is None else drivers).values())
    if active:
        return RunSelection(provider=active[0].id)
    if drivers is None and ACP_PROFILES:
        return RunSelection(provider=ACP_PROFILES[0].id)
    return None


def _unavailable_info(
    driver: AgentDriver,
    reason: str,
    detail: str | None = None,
    install_command: str | None = None,
) -> ProviderInfo:
    profile = getattr(driver, "profile", None)
    supports_default = profile.supports_default_model if isinstance(profile, AcpProfile) else False
    return ProviderInfo(
        id=driver.id,
        label=driver.label,
        available=False,
        reason=reason,
        detail=detail,
        install_command=install_command,
        supports_default_model=supports_default,
        models=None,
        default_model=None,
    )


def _probe_driver(driver: AgentDriver, path_env: str) -> ProviderInfo:
    try:
        info = driver.discover(path_env)
    except RunError as exc:
        detail = exc.detail.strip() if isinstance(exc.detail, str) and exc.detail.strip() else None
        install_command = (
            exc.install_command.strip()
            if isinstance(exc.install_command, str) and exc.install_command.strip()
            else None
        )
        return _unavailable_info(driver, exc.reason, detail=detail, install_command=install_command)
    if info.id != driver.id:
        return _unavailable_info(
            driver,
            "incompatible_host",
            detail=f"{driver.label} reported an incompatible provider identity.",
        )
    return info


def discover_providers(
    drivers: Sequence[AgentDriver] | None = None,
) -> tuple[list[ProviderInfo], str | None]:
    """Probe all registered drivers concurrently and return all profiles in registry order."""
    active_drivers = tuple(driver_lookup(DRIVERS if drivers is None else drivers).values())
    if not active_drivers:
        return [], "no_host"
    if sys.platform not in {"darwin", "linux"}:
        return (
            [
                _unavailable_info(
                    driver,
                    "unsupported_platform",
                    detail="Page runs need macOS or Linux.",
                )
                for driver in active_drivers
            ],
            "unsupported_platform",
        )
    providers: list[ProviderInfo] = []
    reason: str | None = None
    for refresh in (False, True):
        path_env = shell_path.agent_path(refresh=refresh)
        with ThreadPoolExecutor(max_workers=len(active_drivers)) as pool:
            providers = list(pool.map(_probe_driver, active_drivers, repeat(path_env)))
        if any(info.available for info in providers):
            return providers, None
        reasons = [info.reason for info in providers if info.reason is not None]
        reason = next((r for r in reasons if r != "no_host"), reasons[0] if reasons else None)
        if any(r != "no_host" for r in reasons):
            break
    return providers, reason


def pool_for_selection(provider: ProviderInfo, model_id: str | None) -> UsagePool | None:
    """Return the usage pool governing `model_id` (or `provider.default_model`), if known."""
    usage = provider.usage
    if usage is None or not usage.pools:
        return None
    if len(usage.pools) == 1:
        return usage.pools[0]
    target_id = model_id if model_id is not None else provider.default_model
    if not target_id:
        return None
    model_info = next((m for m in (provider.models or []) if m.id == target_id), None)
    raw_label = model_info.label if model_info is not None else target_id
    needle = (raw_label.strip() if raw_label.strip() else target_id).lower()
    for pool in usage.pools:
        if any(lbl.strip().lower() == needle for lbl in pool.model_labels):
            return pool
    if "gemini" in needle:
        return next((p for p in usage.pools if p.id == "gemini"), None)
    if "claude" in needle or "gpt" in needle:
        return next((p for p in usage.pools if p.id == "claude_gpt"), None)
    return None


def _reset_suffix(resets_at: str | None, resets_label: str | None) -> str:
    if resets_at:
        try:
            dt = datetime.fromisoformat(resets_at).astimezone()
            now_local = datetime.now().astimezone()
            if dt.date() == now_local.date():
                return f" — resets at {dt.strftime('%H:%M')}"
            return f" — resets {dt.strftime('%b')} {dt.day}, {dt.strftime('%H:%M')}"
        except ValueError:
            pass
    if resets_label:
        return f" — resets {resets_label}"
    return " — try again after reset"


def quota_error_detail(label: str, target: UsagePool | ProviderUsage) -> str:
    """Format a path-free 429 quota_exhausted detail message for a provider or pool."""
    pool_label = target.label if isinstance(target, UsagePool) and target.label else label
    suffix = _reset_suffix(target.resets_at, target.resets_label)
    return f"{pool_label} limit reached{suffix}."


def _blocking_usage(info: ProviderInfo, model_id: str | None) -> UsagePool | ProviderUsage | None:
    usage = info.usage
    if usage is None:
        return None
    matched = pool_for_selection(info, model_id)
    if matched is not None and matched.exhausted:
        return matched
    if usage.exhausted:
        return usage
    return None


def _discover_for_resolve(driver: AgentDriver, path_env: str, *, probe_usage: bool) -> ProviderInfo:
    if isinstance(driver, AcpDriver):
        return driver.discover(path_env, probe_usage=probe_usage)
    return driver.discover(path_env)


def resolve_driver(
    selection: RunSelection,
    *,
    drivers: Sequence[AgentDriver] | None = None,
) -> tuple[AgentDriver, str]:
    """Validate selection against discovered provider capabilities and return (driver, path_env)."""
    lookup = driver_lookup(DRIVERS if drivers is None else drivers)
    driver = lookup.get(selection.provider)
    if driver is None:
        raise RunError(
            "provider_unavailable",
            f"{selection.provider} is unavailable for page runs",
            503,
        )
    path_env = shell_path.agent_path()
    info = _discover_for_resolve(driver, path_env, probe_usage=False)
    if info.id != driver.id:
        raise RunError(
            "provider_unavailable",
            f"{driver.label} catalog id {info.id!r} mismatched {driver.id!r}",
            503,
        )
    if not info.available:
        raise RunError(
            info.reason or "provider_unavailable",
            f"{driver.label} is unavailable for page runs",
            503,
        )
    models = info.models
    if models is None:
        if selection.model is None and selection.effort is None and info.supports_default_model:
            blocking = _blocking_usage(info, None)
            if blocking is not None and provider_usage.has_reset_passed(blocking.resets_at):
                provider_usage.invalidate(driver.id)
                info = _discover_for_resolve(driver, path_env, probe_usage=True)
                blocking = _blocking_usage(info, None)
            if blocking is not None:
                raise RunError("quota_exhausted", quota_error_detail(driver.label, blocking), 429)
            return driver, path_env
        raise RunError("catalog_unavailable", f"{driver.label} model options are unavailable", 503)
    if selection.model is None and not info.supports_default_model:
        raise RunError("invalid_selection", f"Choose an available {driver.label} model", 400)
    model_id = selection.model if selection.model is not None else info.default_model
    model = next((entry for entry in models if entry.id == model_id), None)
    if selection.model is not None and model is None:
        raise RunError("invalid_selection", f"Choose an available {driver.label} model", 400)
    if selection.effort is not None and (model is None or selection.effort not in model.efforts):
        raise RunError("invalid_selection", "Choose an effort supported by the selected model", 400)
    blocking = _blocking_usage(info, selection.model)
    if blocking is not None and provider_usage.has_reset_passed(blocking.resets_at):
        provider_usage.invalidate(driver.id)
        info = _discover_for_resolve(driver, path_env, probe_usage=True)
        blocking = _blocking_usage(info, selection.model)
    if blocking is not None:
        raise RunError("quota_exhausted", quota_error_detail(driver.label, blocking), 429)
    return driver, path_env
