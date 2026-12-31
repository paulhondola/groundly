"""What is specific to Codex: how the bridge speaks with its adapter, codex-acp."""

import json
import os
import sys
import tomllib
from pathlib import Path
from typing import Any

from groundly_bridge.profiles import (
    CodexSignIn,
    Failure,
    Launch,
    Profile,
    Talk,
    Unavailable,
    _found,
    _is_adapter,
    _linux_node,
    _node,
    _package_root,
    _relay_reads,
)

__all__ = ["CodexSignIn", "codex_profile", "version_cause"]

ADAPTER_VERSION = "2.18.0"
CODEX_VERSION = "0.180.0"
_ADAPTER = "codex-acp"
_PACKAGE = f"@agentclientprotocol/{_ADAPTER}"
_CODEX = Path("node_modules", "@openai", "codex")  # inside the adapter's package
INSTALL = f"npm install -g --before 2026-12-31 {_PACKAGE}@{ADAPTER_VERSION}"
SETTINGS = Path(__file__).with_name("codex.toml")
UNCHECKED = "Codex's sign-in could not be checked — check your connection, then try again"
_HOSTS = ("chatgpt.com",)
_ELSEWHERE = (
    "Codex's sign-in isn't kept in a file — set cli_auth_credentials_store = \"file\" in "
    "Codex's config.toml, then run codex login"
)
DEAD_RENEWAL = "http://127.0.0.1:9/groundly-no-renewal"
# The tools Codex keeps with its settings. A tool's name is the agent's writing: a log takes it
# only if it is one of these.
CODEX_TOOLS = frozenset(
    {
        "apply_patch",
        "exec_command",
        "write_stdin",
        "request_permissions",
        "mcp__codex__list_mcp_resources",
        "mcp__codex__list_mcp_resource_templates",
        "mcp__groundly__read_mcp_resource",
    }
)
SIGNED_OUT = "Codex isn't signed in — run `codex login` in a terminal, then try again"
REFUSED = "Codex's sign-in is no longer accepted — run `codex login` in a terminal, then try again"
ENDED = "Codex's sign-in ended — start again; if that fails too, run `codex login` in a terminal"
LIMIT = "Codex's usage limit is reached — try again later"
OUTAGE = "Codex's service is unavailable — try again in a few minutes"
_AUTH_REQUIRED = -32000
_USAGE_LIMIT = -32003
# The adapter says why a turn failed only to a client that announces it reads this.
_CAPABILITIES: dict[str, object] = {
    "_meta": {"jetbrains": {"air": {"version": 1, "capabilities": ["sessionFailure"]}}}
}


def _call_name(call: Any) -> str | None:
    named = call.name if "name" in call.model_fields_set else None
    if named is None and (call.field_meta or {}).get("is_mcp_tool_call") is True:
        # Only under that mark: without it, `rawInput` may be arguments the model wrote.
        raw = call.raw_input if isinstance(call.raw_input, dict) else {}
        server, tool = raw.get("server"), raw.get("tool")
        if isinstance(server, str) and isinstance(tool, str):
            return f"mcp__{server}__{tool}"
    if named is None and call.kind == "edit":
        return "apply_patch"
    return named


def _category(meta: object) -> str | None:
    for key in ("jetbrains", "air", "sessionFailure", "category"):
        meta = meta.get(key) if isinstance(meta, dict) else None
    return meta if isinstance(meta, str) else None


def _cause(failure: Failure, checked: bool) -> str | None:
    # The dead renewal address in a message: the run's sign-in expired and could not be renewed.
    if failure.code == _AUTH_REQUIRED or DEAD_RENEWAL in failure.message:
        return ENDED if checked else SIGNED_OUT
    category = _category(failure.meta)
    if failure.code == _USAGE_LIMIT or category == "limit":
        return LIMIT
    return OUTAGE if category in ("connection", "service") else None


TALK = Talk(
    "codex-acp",
    "read-only",
    CODEX_TOOLS,
    _call_name,
    _cause,
    capabilities=_CAPABILITIES,
    startup="mcp__groundly__startup",
)


def _version(package: Path) -> str | None:
    try:
        return str(json.loads((package / "package.json").read_bytes())["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def version_cause(package: Path) -> str | None:
    """The cause, when the adapter at `package` or the Codex inside it isn't the tested one."""
    if _version(package) != ADAPTER_VERSION:
        return (
            f"Groundly was tested with {_ADAPTER} {ADAPTER_VERSION}, "
            "and another version is installed"
        )
    if _version(package / _CODEX) != CODEX_VERSION:
        return (
            f"Groundly was tested with Codex {CODEX_VERSION} inside {_ADAPTER}, "
            "and another version is installed"
        )
    return None


def _kept_in_a_file(folder: Path) -> bool:
    try:
        settings = tomllib.loads((folder / "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return True  # Codex's default
    return settings.get("cli_auth_credentials_store", "file") == "file"


def _resolve(
    path_env: str, platform: str, settings: Path, renewal_env: dict[str, str] | None
) -> Launch:
    folder = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    sign_in = os.path.realpath(folder / "auth.json")
    adapter = _found(_ADAPTER, path_env)
    if adapter is None:
        if _found("codex", path_env) is None and not os.path.exists(sign_in):
            raise Unavailable("Codex isn't installed")
        raise Unavailable(f"Codex is installed — it needs the {_ADAPTER} adapter", INSTALL)
    if not _is_adapter(adapter, _ADAPTER, _PACKAGE):
        raise Unavailable(f"the {_ADAPTER} on your PATH isn't the {_PACKAGE} package", INSTALL)
    package = _package_root(adapter)
    if cause := version_cause(package):
        raise Unavailable(cause, INSTALL)
    if not _kept_in_a_file(folder):
        raise Unavailable(_ELSEWHERE)
    node = _node(package, path_env)
    if node is None:
        raise Unavailable(f"{_ADAPTER} needs Node.js, which isn't on your PATH")
    if platform == "linux":
        (node_dir, links), opened, hosts = _linux_node(node, path_env), node, _HOSTS
    else:
        node_dir, links, opened, hosts = str(node.parent), {}, node.parent.parent, ()
    read = dict.fromkeys((str(package), str(opened), *_relay_reads(), sign_in, str(settings)))
    return Launch(
        (str(adapter),),
        {
            # The run's own, empty but for the two links: nothing else of the student's gets in.
            "CODEX_HOME": "{folder}/codex",
            "INITIAL_AGENT_MODE": TALK.mode,
            "NO_BROWSER": "1",
            "CODEX_REFRESH_TOKEN_URL_OVERRIDE": DEAD_RENEWAL,
            "PATH": f"{node_dir}{os.pathsep}{path_env}",
        },
        tuple(read),
        (),
        hosts=hosts,
        sign_in=CodexSignIn(
            (str(node), str(package / _CODEX / "bin" / "codex.js")),
            sign_in,
            str(settings),
            renewal_env or {},
        ),
        links=links | {"codex/auth.json": sign_in, "codex/config.toml": str(settings)},
    )


def codex_profile(
    platform: str = sys.platform,
    settings: Path = SETTINGS,
    renewal_env: dict[str, str] | None = None,
) -> Profile:
    return Profile(
        id="codex",
        label="Codex",
        enforces_isolation=True,
        session_meta={},
        resolve=lambda path_env: _resolve(path_env, platform, settings, renewal_env),
        talk=TALK,
    )
