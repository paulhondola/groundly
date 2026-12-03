"""A page run through `codex app-server`: launch options, the approval gate, event translation.

Pure protocol, no process. The thread holds one MCP server Groundly defines (`groundly_page`,
the flow's tools only) and switches off every server the student configured. Groundly answers
every request Codex sends: it accepts only an allowlisted `groundly_page` tool call and refuses
the rest. Codex runs read-only tools without asking, so what *ran* is checked as well: any item
other than an allowlisted `groundly_page` call or plain model output ends the run. Notifications
become the Claude stream-json events the runner already consumes, so the page sees the same
frames whichever agent ran. Every field Codex sends is read defensively; a tool call that cannot
be read is a fault, never a pass.
"""

from pathlib import Path

from groundly.web.run_flows import _TOOLS, _skill_path, mcp_config
from groundly.web.schemas import RunSelection

PAGE_SERVER = "groundly_page"
_PREFIX = "mcp__groundly__"
_REASONING_DELTAS = ("item/reasoning/summaryTextDelta", "item/reasoning/textDelta")
# Items that only carry model output or turn bookkeeping; any other item that completed ran something.
_PASSIVE_ITEMS = (
    "agentMessage",
    "userMessage",
    "reasoning",
    "plan",
    "contextCompaction",
    "enteredReviewMode",
    "exitedReviewMode",
)


class RunFault(Exception):
    """Ends the run with `reason` (a run failure code) and `detail` for the student."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def allowed_tools(kind: str) -> frozenset[str]:
    """The flow's tools as Codex names them: bare, without the `mcp__groundly__` prefix."""
    return frozenset(t.removeprefix(_PREFIX) for t in _TOOLS[kind])


def page_server(kind: str, mcp_url: str | None, map_subject: str | None) -> dict:
    """The server Claude Code runs get, in Codex's config shape, limited to the flow's tools."""
    server = mcp_config(mcp_url, map_subject=map_subject)["mcpServers"]["groundly"]
    if "url" in server:
        out = {"url": server["url"], "http_headers": server["headers"]}
    else:
        out = {"command": server["command"], "args": server["args"]}
    out["enabled_tools"] = sorted(allowed_tools(kind))
    return out


def configured_servers(config_read: dict) -> list[str]:
    """Every MCP server in the student's effective config, so the thread can switch each off.

    A config override merges into an entry of the same name, so a student server already
    called `groundly_page` would mix with Groundly's: the run refuses rather than merge."""
    config = config_read.get("config") if isinstance(config_read, dict) else None
    if not isinstance(config, dict):
        raise RunFault("isolation_failed", "Codex did not report its configuration")
    servers = config.get("mcp_servers") or {}
    if not isinstance(servers, dict):
        raise RunFault("isolation_failed", "Codex reported its MCP servers in an unknown shape")
    if PAGE_SERVER in servers:
        raise RunFault("isolation_failed", f"Codex already has a server named {PAGE_SERVER}")
    return list(servers)


def thread_params(
    kind: str,
    selection: RunSelection,
    mcp_url: str | None,
    map_subject: str | None,
    servers: list[str],
    cwd: Path | str,
) -> dict:
    """`thread/start`: ephemeral, read-only, asks before acting, Groundly's server only."""
    mcp_servers: dict = {name: {"enabled": False} for name in servers}
    mcp_servers[PAGE_SERVER] = page_server(kind, mcp_url, map_subject)
    params = {
        "ephemeral": True,
        "sandbox": "read-only",
        "approvalPolicy": "untrusted",
        "cwd": str(cwd),
        "developerInstructions": Path(_skill_path(kind)).read_text(encoding="utf-8"),
        "config": {"web_search": "disabled", "mcp_servers": mcp_servers},
    }
    if selection.model is not None:
        params["model"] = selection.model
    return params


def turn_params(thread_id: str, prompt: str, selection: RunSelection) -> dict:
    """`turn/start`: the fixed prompt; effort only when the student chose one."""
    params: dict = {"threadId": thread_id, "input": [{"type": "text", "text": prompt}]}
    if selection.effort is not None:
        params["effort"] = selection.effort
    return params


def _stream(event: dict) -> dict:
    return {"type": "stream_event", "event": event}


class CodexTurn:
    """One flow's turn: answers Codex's requests and translates its notifications."""

    def __init__(self, kind: str) -> None:
        self.allowed = allowed_tools(kind)
        self.fault: RunFault | None = None
        self._summary = ""
        self._open_blocks: set[tuple[str, object]] = set()

    def _page_tool(self, server, tool) -> bool:
        return server == PAGE_SERVER and isinstance(tool, str) and tool in self.allowed

    def _fail(self, detail: str) -> RunFault:
        """Records the run's first fault and returns it; later faults never replace it."""
        if self.fault is None:
            self.fault = RunFault("isolation_failed", detail)
        return self.fault

    def answer(self, request: dict) -> dict:
        """The response to a server request: accept an allowlisted page tool, refuse the rest.

        A refusal records the fault that ends the run, and once a run has faulted every request
        is refused. An unknown method raises, so it is answered with a JSON-RPC error rather
        than a result a later Codex could read as approval."""
        method = request.get("method")
        params = _dict(request.get("params"))
        if method == "mcpServer/elicitation/request":
            refusal: dict = {"action": "decline", "content": None}
        elif method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
            refusal = {"decision": "decline"}
        else:
            raise self._fail(f"Codex asked to {method}")
        if self.fault is not None:
            return refusal
        if method == "item/commandExecution/requestApproval":
            self._fail("Codex asked to run a command")
        elif method == "item/fileChange/requestApproval":
            self._fail("Codex asked to change files")
        else:
            meta = _dict(params.get("_meta"))
            server, tool = params.get("serverName"), meta.get("tool_name")
            if meta.get("codex_approval_kind") != "mcp_tool_call":
                self._fail(f"Codex asked for input for {server}")
            elif self._page_tool(server, tool):
                return {"action": "accept", "content": None}
            else:
                self._fail(f"Codex asked to call {server}/{tool}")
        return refusal

    def startup(self, notification: dict) -> bool | None:
        """True once `groundly_page` is ready; raises when it fails or another server starts."""
        if notification.get("method") != "mcpServer/startupStatus/updated":
            return None
        params = _dict(notification.get("params"))
        name, status = params.get("name"), params.get("status")
        if name != PAGE_SERVER:
            raise RunFault("isolation_failed", f"the run started another MCP server: {name}")
        if status == "ready":
            return True
        if status == "failed":
            why = params.get("failureReason") or params.get("error") or "no reason given"
            raise RunFault("groundly_not_connected", f"Groundly's MCP server did not start: {why}")
        return None

    def init_event(self) -> dict:
        """The init event a Claude Code run reports, built from what Groundly configured."""
        return {
            "type": "system",
            "subtype": "init",
            "tools": [_PREFIX + t for t in sorted(self.allowed)],
            "mcp_servers": [{"name": "groundly", "status": "connected"}],
        }

    def _delta(self, params: dict, channel: str) -> list[dict]:
        text = params.get("delta")
        if not isinstance(text, str) or not text:
            return []
        events = []
        key = (channel, params.get("itemId"))
        if key not in self._open_blocks:
            self._open_blocks.add(key)
            events.append(
                _stream({"type": "content_block_start", "content_block": {"type": channel}})
            )
        delta = {"type": f"{channel}_delta", channel: text}
        events.append(_stream({"type": "content_block_delta", "delta": delta}))
        return events

    def _tool_call(self, item: dict, completed: bool) -> list[dict]:
        server, tool, status = item.get("server"), item.get("tool"), item.get("status")
        if status == "declined":
            return []
        if not self._page_tool(server, tool):
            raise self._fail(f"Codex ran {server}/{tool}")
        item_id = str(item.get("id"))
        if not completed:
            arguments = item.get("arguments")
            block = {
                "type": "tool_use",
                "id": item_id,
                "name": _PREFIX + str(tool),
                "input": arguments if isinstance(arguments, dict) else {},
            }
            # The block start moves StreamTracker's phase to the tool, as Claude's stream does.
            start = {"type": "tool_use", "id": item_id, "name": block["name"]}
            return [
                _stream({"type": "content_block_start", "content_block": start}),
                {"type": "assistant", "message": {"content": [block]}},
            ]
        if status not in ("completed", "failed"):
            return []
        content = _dict(item.get("result")).get("content")
        block = {
            "type": "tool_result",
            "tool_use_id": item_id,
            "content": content if isinstance(content, list) else [],
            "is_error": status == "failed",
        }
        return [{"type": "user", "message": {"content": [block]}}]

    def _item(self, item: dict, completed: bool) -> list[dict]:
        itype = item.get("type")
        if itype == "mcpToolCall":
            return self._tool_call(item, completed)
        if itype in _PASSIVE_ITEMS:
            text = item.get("text")
            if completed and itype == "agentMessage" and isinstance(text, str):
                self._summary = text
            return []
        # Any other item runs something: it ends the run as soon as it starts, so a hanging
        # command or search never runs on to the timeout. An absent status counts as ran.
        if item.get("status") != "declined":
            raise self._fail(f"Codex {'ran' if completed else 'started'} a {itype}")
        return []

    def _result(self, params: dict) -> list[dict]:
        turn = _dict(params.get("turn"))
        status = turn.get("status")
        if status == "completed":
            return [
                {"type": "result", "subtype": "success", "is_error": False, "result": self._summary}
            ]
        message = _dict(turn.get("error")).get("message")
        text = (
            message if isinstance(message, str) and message else f"Codex ended the turn: {status}"
        )
        return [{"type": "result", "subtype": "error", "is_error": True, "result": text}]

    def feed(self, notification: dict) -> list[dict]:
        """Claude stream-json events for one notification; raises the run's fault, if any."""
        if self.fault is not None:
            raise self.fault
        method = notification.get("method")
        params = _dict(notification.get("params"))
        if method == "item/agentMessage/delta":
            return self._delta(params, "text")
        if method in _REASONING_DELTAS:
            return self._delta(params, "thinking")
        if method in ("item/started", "item/completed"):
            item = params.get("item")
            return self._item(item, method == "item/completed") if isinstance(item, dict) else []
        if method == "hook/started":
            raise self._fail("Codex ran a hook")
        if method == "turn/completed":
            return self._result(params)
        return []
