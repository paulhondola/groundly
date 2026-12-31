"""What is specific to Codex: how the bridge speaks with its adapter, codex-acp."""

from typing import Any

from groundly_bridge.profiles import Failure, Talk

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
