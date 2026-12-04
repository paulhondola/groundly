"""Discover CLIs on the serving machine and validate their launch options."""

import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from groundly.web import codex_app, shell_path
from groundly.web.schemas import ModelInfo, ProviderInfo, RunSelection

_REQUIRED_FLAGS = {
    "--print",
    "--mcp-config",
    "--strict-mcp-config",
    "--setting-sources",
    "--tools",
    "--allowedTools",
    "--permission-mode",
    "--output-format",
    "--verbose",
    "--no-session-persistence",
    "--include-partial-messages",
}
_TESTED_CLAUDE_VERSION = (2, 1, 318)
_TESTED_CODEX_VERSION = (0, 172, 0)
_UNAVAILABLE = {
    "no_host": "No supported agent CLI (Claude Code or Codex) is on PATH",
    "unsupported_platform": "page runs need macOS or Linux",
    "incompatible_host": "this {label} executable does not support isolated page runs",
}


class RunError(Exception):
    """A run that cannot start, with a reason and HTTP status for the page route."""

    def __init__(self, reason: str, detail: str, status: int) -> None:
        super().__init__(detail)
        self.reason, self.detail, self.status = reason, detail, status


@dataclass(frozen=True)
class ResolvedProvider:
    id: str
    executable: str
    selection: RunSelection
    path_env: str


def availability() -> tuple[str | None, str | None]:
    if sys.platform not in {"darwin", "linux"}:
        return None, "unsupported_platform"
    path = shell_path.which("claude")
    return (path, None) if path else (None, "no_host")


@lru_cache(maxsize=16)
def _claude_info(path: str, _identity: tuple[int, int, int, int]) -> ProviderInfo:
    def probe(flag: str) -> str:
        return subprocess.run(
            [path, flag],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            text=True,
            errors="replace",
            timeout=3,
        ).stdout

    version = re.fullmatch(r"(\d+)\.(\d+)\.(\d+) \(Claude Code\)", probe("--version").strip())
    flags = set(
        re.findall(r"^\s*(?:-[a-zA-Z], )?(--[a-zA-Z][\w-]*)", probe("--help"), re.MULTILINE)
    )
    cli_version = tuple(map(int, version.groups())) if version else ()
    if (
        not cli_version
        or not _REQUIRED_FLAGS <= flags
        or ("--append-system-prompt-file" not in flags and cli_version < _TESTED_CLAUDE_VERSION)
    ):
        raise RunError(
            "incompatible_host", _UNAVAILABLE["incompatible_host"].format(label="Claude Code"), 503
        )
    # These aliases and effort levels are supported by the tested Claude Code line.
    efforts = (
        ["low", "medium", "high"]
        if "--effort" in flags and cli_version >= _TESTED_CLAUDE_VERSION
        else []
    )
    models = (
        [
            ModelInfo(id="sonnet", label="Sonnet", efforts=efforts),
            ModelInfo(id="opus", label="Opus", efforts=efforts),
            ModelInfo(id="haiku", label="Haiku", efforts=[]),
        ]
        if "--model" in flags
        else []
    )
    return ProviderInfo(id="claude", label="Claude Code", models=models)


@lru_cache(maxsize=16)  # a raise is never cached: a failed catalog is asked again next time
def _codex_info(path: str, _identity: tuple[int, int, int, int]) -> ProviderInfo:
    """No default launch is verified for Codex, so without its catalog it is not offered."""
    out = subprocess.run(
        [path, "--version"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        text=True,
        errors="replace",
        timeout=3,
    ).stdout
    found = re.search(r"codex-cli (\d+)\.(\d+)\.(\d+)", out)
    if not found or tuple(map(int, found.groups())) < _TESTED_CODEX_VERSION:
        raise RunError("incompatible_host", "this Codex executable is older than 0.172.0", 503)
    try:
        env = {**os.environ, "PATH": shell_path.agent_path()}
        models, default = codex_app.model_catalog(path, env)
    except (codex_app.AppServerError, OSError) as exc:
        raise RunError("incompatible_host", f"Codex did not list its models: {exc}", 503) from exc
    return ProviderInfo(id="codex", label="Codex", models=models, default_model=default)


@dataclass(frozen=True)
class Agent:
    """One supported agent CLI. `info` raises RunError; its identity argument keys the cache."""

    id: Literal["claude", "codex"]
    label: str
    executable: str
    info: Callable[[str, tuple[int, int, int, int]], ProviderInfo]


AGENTS: tuple[Agent, ...] = (
    Agent("claude", "Claude Code", "claude", _claude_info),
    Agent("codex", "Codex", "codex", _codex_info),
)


def _installed(agent: Agent) -> tuple[str, ProviderInfo]:
    if sys.platform not in {"darwin", "linux"}:
        raise RunError("unsupported_platform", _UNAVAILABLE["unsupported_platform"], 503)
    found = shell_path.which(agent.executable)
    if found is None:
        raise RunError("no_host", _UNAVAILABLE["no_host"], 503)
    try:
        path = str(Path(found).absolute())
        stat = Path(path).stat()
        identity = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size)
        return path, agent.info(path, identity)
    except (OSError, subprocess.SubprocessError) as exc:
        detail = _UNAVAILABLE["incompatible_host"].format(label=agent.label)
        raise RunError("incompatible_host", detail, 503) from exc


def discover_providers() -> tuple[list[ProviderInfo], str | None]:
    """Every agent that resolves, in table order. The login-shell PATH is re-read only when
    none does, so a CLI installed since startup is found without a restart."""
    reason = None
    for refresh in (False, True):
        found, reasons = [], []
        if refresh:
            shell_path.agent_path(refresh=True)  # one login-shell read, shared by every agent
        for agent in AGENTS:
            try:
                found.append(_installed(agent)[1])
            except RunError as exc:
                reasons.append(exc.reason)
        if found:
            return found, None
        # A found but unusable agent is named over one that is simply absent.
        reason = next((r for r in reasons if r != "no_host"), reasons[0] if reasons else None)
        if any(r != "no_host" for r in reasons):  # found but unusable: not a PATH problem
            break
    return [], reason


def resolve_provider(selection: RunSelection) -> ResolvedProvider:
    agent = next((a for a in AGENTS if a.id == selection.provider), None)
    if agent is None:
        raise RunError(
            "provider_unavailable", f"{selection.provider} is unavailable for page runs", 503
        )
    executable, info = _installed(agent)
    models = info.models
    if models is None and (selection.model is not None or selection.effort is not None):
        raise RunError("catalog_unavailable", f"{agent.label} model options are unavailable", 503)
    model_id = selection.model if selection.model is not None else info.default_model
    model = next((entry for entry in models or [] if entry.id == model_id), None)
    if selection.model is not None and model is None:
        raise RunError("invalid_selection", f"Choose an available {agent.label} model", 400)
    if selection.effort is not None and (model is None or selection.effort not in model.efforts):
        raise RunError("invalid_selection", "Choose an effort supported by the selected model", 400)
    return ResolvedProvider(agent.id, executable, selection, shell_path.agent_path())
