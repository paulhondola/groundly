"""Discover ACP-capable agent CLIs on the serving machine and resolve run drivers."""

import sys
from concurrent.futures import ThreadPoolExecutor
from itertools import repeat

from groundly.web import shell_path
from groundly.web.acp_driver import PROFILES, AcpDriver
from groundly.web.driver import AgentDriver, RunError
from groundly.web.schemas import ProviderInfo, RunSelection

DRIVERS: tuple[AgentDriver, ...] = (
    AcpDriver(PROFILES["claude"]),
    AcpDriver(PROFILES["codex"]),
    AcpDriver(PROFILES["agy"]),
)


def _probe_driver(driver: AgentDriver, path_env: str) -> tuple[ProviderInfo | None, str | None]:
    try:
        return driver.discover(path_env), None
    except RunError as exc:
        return None, exc.reason


def discover_providers() -> tuple[list[ProviderInfo], str | None]:
    """Probe all registered drivers concurrently, refreshing login-shell PATH once if none resolve."""
    if sys.platform not in {"darwin", "linux"}:
        return [], "unsupported_platform"
    reason: str | None = None
    drivers = DRIVERS
    for refresh in (False, True):
        path_env = shell_path.agent_path(refresh=refresh)
        with ThreadPoolExecutor(max_workers=max(1, len(drivers))) as pool:
            results = list(pool.map(_probe_driver, drivers, repeat(path_env)))
        found = [info for info, _ in results if info is not None]
        reasons = [err for _, err in results if err is not None]
        if found:
            return found, None
        reason = next((r for r in reasons if r != "no_host"), reasons[0] if reasons else None)
        if any(r != "no_host" for r in reasons):
            break
    return [], reason


def resolve_driver(selection: RunSelection) -> tuple[AgentDriver, str]:
    """Validate selection against discovered provider capabilities and return (driver, path_env)."""
    driver = next((d for d in DRIVERS if d.id == selection.provider), None)
    if driver is None:
        raise RunError(
            "provider_unavailable",
            f"{selection.provider} is unavailable for page runs",
            503,
        )
    path_env = shell_path.agent_path()
    info = driver.discover(path_env)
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
