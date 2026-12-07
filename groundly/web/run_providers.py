"""Discover ACP-capable agent CLIs on the serving machine and resolve run drivers."""

import sys
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from itertools import repeat

from groundly.web import shell_path
from groundly.web.acp_driver import (
    ACP_PROFILES,
    AcpDriver,
    AcpProfile,
    assert_profile_isolation_capable,
    index_profiles,
    validate_profile_id,
)
from groundly.web.driver import AgentDriver, RunError
from groundly.web.schemas import ProviderInfo, RunSelection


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


def _probe_driver(driver: AgentDriver, path_env: str) -> tuple[ProviderInfo | None, str | None]:
    try:
        return driver.discover(path_env), None
    except RunError as exc:
        return None, exc.reason


def discover_providers(
    drivers: Sequence[AgentDriver] | None = None,
) -> tuple[list[ProviderInfo], str | None]:
    """Probe all registered drivers concurrently, refreshing login-shell PATH once if none resolve."""
    active_drivers = tuple(driver_lookup(DRIVERS if drivers is None else drivers).values())
    if sys.platform not in {"darwin", "linux"}:
        return [], "unsupported_platform"
    if not active_drivers:
        return [], "no_host"
    reason: str | None = None
    for refresh in (False, True):
        path_env = shell_path.agent_path(refresh=refresh)
        with ThreadPoolExecutor(max_workers=len(active_drivers)) as pool:
            results = list(pool.map(_probe_driver, active_drivers, repeat(path_env)))
        found = [info for info, _ in results if info is not None]
        reasons = [err for _, err in results if err is not None]
        if found:
            return found, None
        reason = next((r for r in reasons if r != "no_host"), reasons[0] if reasons else None)
        if any(r != "no_host" for r in reasons):
            break
    return [], reason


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
    info = driver.discover(path_env)
    if info.id != driver.id:
        raise RunError(
            "provider_unavailable",
            f"{driver.label} catalog id {info.id!r} mismatched {driver.id!r}",
            503,
        )
    models = info.models
    if models is None and (selection.model is not None or selection.effort is not None):
        raise RunError("catalog_unavailable", f"{driver.label} model options are unavailable", 503)
    model_id = selection.model if selection.model is not None else info.default_model
    model = next((entry for entry in models or [] if entry.id == model_id), None)
    if selection.model is not None and model is None:
        raise RunError("invalid_selection", f"Choose an available {driver.label} model", 400)
    if selection.effort is not None and (model is None or selection.effort not in model.efforts):
        raise RunError("invalid_selection", "Choose an effort supported by the selected model", 400)
    return driver, path_env
