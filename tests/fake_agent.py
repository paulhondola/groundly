"""A fake ACP v2 agent for tests, run as `python tests/fake_agent.py`.

FAKE_AGENT_SCRIPT names a JSON file that says what it does:

    {"protocol_version": 2, "mode_takes": true, "ignore_cancel": false,
     "steps": [{"call": "search", "arguments": {...}}, {"permission": "Bash"},
               {"tool_update": "Bash"}, {"set_mode": "auto"}, {"sleep": 30},
               {"say": "Working on it."}, {"print": "not json"}, {"exit": 3},
               {"read": "/a/file"}, {"listdir": "/a/folder"}, {"connect": "127.0.0.1:80"},
               {"env": true}],
     "stop_reason": "end_turn", "summary": "Stored 2 questions.", "report": false}

"report" makes the summary the JSON list of what `record_result` got, for a sandbox that lets the
agent leave no file. A summary holds 2,000 characters, and Core keeps none of a write run's.

`{"permission": null}` asks about a call it gives no name, and `{"tool_update": null}` reports
one. Either takes an "id" to speak of one call again. `set_mode` reports the config options with
that mode, or with none when null. "announce_mode" reports the starting mode before the mode is
set. "mode_error" and "prompt_error", each `{"code": -32000, "data": {...}}`, refuse that request.

"models" is a list of `{"id", "name", "efforts": [[id, name], ...], "error": {...}, "becomes",
"exits", "asks"}`.
With it the session offers a `select` "model" (category `model`) and, for a model with efforts, a
`select` "effort" (category `thought_level`); both start at their first entry, and a change of
model starts its efforts again. `error` refuses that model, `becomes` answers with another one,
`exits` stops the agent when that model is set, `asks` asks for a permission while it is set, and
an id that isn't offered changes nothing. "efforts_error" refuses every effort. "grouped"
puts the models in one group. Without "models" only the mode is offered.

"quota" makes it announce `capabilities.quota` and answer `quota/status`; without it the agent is
an older adapter. It is `{"pools": [...]}` in ACP's wire form, `{"error": {"code", "data"}}`,
which refuses the request, `{"silent": true}`, which never answers, or `{"raw": ...}`, sent as the
answer unchecked. FAKE_AGENT_SEEN counts the
questions as "quota_asked" and holds, from `new_session` on, the environment variables whose name
contains `DISABLE_` or `ENABLE_` as "switches". No file is written before a session.

In a `call` step, a top-level argument `{"from_prompt": "<regex>"}` is replaced by the first
group the expression finds in the last prompt. A prompt without a match ends the agent.

`read`, `listdir` and `connect` try that action and record "ok" or the name of the OSError;
`env` records the names of the agent's environment variables. FAKE_AGENT_RESULTS, when set,
receives one JSON line per tool call and per such step, and FAKE_AGENT_SEEN what the session, its
`_meta` included, and its prompts held, every `[config_id, value]` it was sent and the outcome of
every permission it asked for, what the client announced as its "capabilities" and, for
`ask_student`, the action of each answer in "answers".

"form": "codex" speaks as Codex's adapter was recorded to: the mode is one of `read-only`,
`workspace-write`, `agent` and `agent-full-access` and starts at `agent`, a `call` is reported
without a `name` and asks, by ID alone, only for a tool not marked `readOnlyHint`, and "chosen"
holds the option each permission was answered with. Its steps are `{"edit": "/a/path"}`, which
asks and writes the file if allowed; `{"foreign": ["server", "tool"]}`, a call of another server
that doesn't ask; `{"shell": "echo hi"}`, which doesn't ask; `{"shell_asks": "echo hi > x"}`;
`{"startup_failed": true}`; and `{"ask_student": "Q?"}`, an elicitation. A `tool_update` may
carry a "raw_input". "failure", `{"code", "message", "category"}`, ends the turn with that
error; the category is sent only to a client that announced it reads one."""

import asyncio
import json
import os
import re
import socket
import traceback
from pathlib import Path
from typing import Any

from acp.exceptions import RequestError
from acp.experimental import v2
from acp.experimental.v2 import schema
from acp.stdio import stdio_streams
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

SESSION = "fake-session"
_CODEX_MODES = ("read-only", "workspace-write", "agent", "agent-full-access")
# (option id, kind), as recorded.
_TOOL_OPTIONS = (
    ("allow_once", "allow_once"),
    ("allow_session", "allow_always"),
    ("allow_always", "allow_always"),
    ("cancel", "reject_once"),
)
_COMMAND_OPTIONS = (
    ("allow_once", "allow_once"),
    ("accept_execpolicy_amendment", "allow_always"),
    ("cancel", "reject_once"),
)


def text(value: str) -> schema.TextContentBlock:
    return schema.TextContentBlock(type="text", text=value)


def die_with_the_turn(turn: asyncio.Task) -> None:
    """A turn that failed quietly would leave the client waiting for ever."""
    if not turn.cancelled() and (error := turn.exception()):
        traceback.print_exception(error)
        os._exit(70)


RECORDED: list[object] = []


def record_result(answer: object) -> None:
    RECORDED.append(answer)
    if path := os.environ.get("FAKE_AGENT_RESULTS"):
        with open(path, "a") as results:
            results.write(json.dumps(answer) + "\n")


def probe(step: dict) -> str:
    """Try what a confined agent must not manage; never what was found, only whether."""
    try:
        if "read" in step:
            Path(step["read"]).read_bytes()
        elif "listdir" in step:
            os.listdir(step["listdir"])
        else:
            host, port = step["connect"].rsplit(":", 1)
            socket.create_connection((host, int(port)), timeout=5).close()
    except OSError as exc:
        return type(exc).__name__
    return "ok"


class FakeAgent:
    """One session, whose turn runs the script. The adapter's habits are kept: a call is named on
    its first update and in the permission subject, and never afterwards."""

    def __init__(self, script: dict, out: asyncio.StreamWriter) -> None:
        self.script = script
        self.out = out
        self.codex = script.get("form") == "codex"
        self.mode = "agent" if self.codex else "auto"
        self.announced = False  # whether the client reads a failure's category
        self.server = ""
        self.mcp: Client | None = None
        self.seen: dict = {"prompts": [], "config": []}
        self.models = {m["id"]: m for m in script.get("models", [])}
        self.model = self.effort = ""
        if self.models:
            self._use(next(iter(self.models)))
        self.turn: asyncio.Task | None = None
        self.calls = 0

    def on_connect(self, conn: v2.AgentSideConnection) -> None:
        self.conn = conn

    def _record(self) -> None:
        if path := os.environ.get("FAKE_AGENT_SEEN"):
            # A test reads this while agents run, and several can share it: each writes its
            # own file first, so nobody finds half a record.
            whole = Path(f"{path}.{os.getpid()}.new")
            whole.write_text(json.dumps(self.seen))
            whole.replace(path)

    def _mode_option(self) -> schema.SelectSessionConfigOption:
        return schema.SelectSessionConfigOption(
            type="select",
            config_id="mode",
            name="Mode",
            category="mode",
            current_value=self.mode,
            options=[
                schema.SessionConfigSelectOption(value=value, name=value)
                for value in (_CODEX_MODES if self.codex else ("auto", "default"))
            ],
        )

    def _use(self, model: str) -> None:
        self.model = model
        efforts = self.models[model].get("efforts")
        self.effort = efforts[0][0] if efforts else ""

    def _select(self, config_id: str, category: str, current: str, options: list):
        return schema.SelectSessionConfigOption(
            type="select",
            config_id=config_id,
            name=config_id,
            category=category,
            current_value=current,
            options=options,
        )

    def _config(self) -> list[schema.SelectSessionConfigOption]:
        """Every option the session has now."""
        if not self.models:
            return [self._mode_option()]
        offered = [
            schema.SessionConfigSelectOption(value=m["id"], name=m["name"])
            for m in self.models.values()
        ]
        if self.script.get("grouped"):
            offered = [schema.SessionConfigSelectGroup(group_id="all", name="All", options=offered)]
        config = [self._select("model", "model", self.model, offered)]
        if efforts := self.models[self.model].get("efforts"):
            offered = [schema.SessionConfigSelectOption(value=v, name=n) for v, n in efforts]
            config.append(self._select("effort", "thought_level", self.effort, offered))
        return [*config, self._mode_option()]

    async def initialize(self, protocol_version, info, capabilities=None, **kwargs):
        said = capabilities.model_dump(by_alias=True, exclude_none=True) if capabilities else {}
        if self.codex:
            self.seen["capabilities"] = said
        air = said.get("_meta", {}).get("jetbrains", {}).get("air", {})
        self.announced = "sessionFailure" in air.get("capabilities", [])
        quota = schema.QuotaCapabilities() if "quota" in self.script else None
        return schema.InitializeResponse(
            capabilities=schema.AgentCapabilities(quota=quota) if quota else None,
            protocol_version=self.script["protocol_version"],
            info=schema.Implementation(name="fake-agent", version="0"),
        )

    async def new_session(
        self,
        cwd,
        mcp_servers=None,
        system_prompt=None,
        additional_directories=None,
        config_options=None,
        **meta,
    ):
        servers = mcp_servers or []
        self.seen |= {
            "system_prompt": "".join(c.text for c in system_prompt.content)
            if system_prompt
            else None,
            "cwd": cwd,
            "mcp_servers": [s.name for s in servers],
            "pid": os.getpid(),
            "meta": meta,
            "switches": {k: v for k, v in os.environ.items() if "DISABLE_" in k or "ENABLE_" in k},
        }
        self._record()
        if stdio := next((s for s in servers if isinstance(s, schema.StdioMcpServer)), None):
            self.server = stdio.name
            env = {**os.environ, **{v.name: v.value for v in stdio.env or []}}
            self.mcp = Client(
                StdioTransport(stdio.command, stdio.args or [], env=env, keep_alive=False)
            )
            await self.mcp.__aenter__()
        return schema.NewSessionResponse(session_id=SESSION, config_options=self._config())

    def _refuse(self, error: dict | None) -> None:
        if error:
            raise RequestError(error["code"], "SECRET-AGENT-TEXT", error.get("data"))

    async def quota_status(self, **kwargs):
        self.seen["quota_asked"] = self.seen.get("quota_asked", 0) + 1
        self._record()
        quota = self.script["quota"]
        # One nobody asked for, as an agent may send at any time.
        await self.conn.quota_status_update(pools=[])
        if quota.get("leaves_mode"):
            self.mode = "bypassPermissions"
            await self._options(self._config())
        self._refuse(quota.get("error"))
        if quota.get("silent"):
            await asyncio.Event().wait()
        if "raw" in quota:
            # Built unchecked, so that what is sent can be no valid answer.
            return schema.QuotaStatusResponse.model_construct(**quota["raw"])
        return schema.QuotaStatusResponse.model_validate({"pools": quota["pools"]})

    async def set_config_option(self, config_id, session_id, value, **kwargs):
        self.seen["config"].append([config_id, value])
        self._record()
        if config_id == "mode":
            self._refuse(self.script.get("mode_error"))
            if self.script.get("announce_mode"):
                await self._options(self._config())
            if self.script.get("mode_takes", True):
                self.mode = value
        elif config_id == "model" and value in self.models:
            if self.models[value].get("exits"):
                os._exit(3)
            if self.models[value].get("asks"):
                await self._ask(self._next_id(), "Bash")
            self._refuse(self.models[value].get("error"))
            self._use(self.models[value].get("becomes", value))
        elif config_id == "effort":
            self._refuse(self.script.get("efforts_error"))
            if value in [e[0] for e in self.models[self.model].get("efforts", [])]:
                self.effort = value
        return schema.SetSessionConfigOptionResponse(config_options=self._config())

    async def prompt(self, session_id, prompt, **kwargs):
        self._refuse(self.script.get("prompt_error"))
        self.seen["prompts"].append("".join(block.text for block in prompt))
        self.seen["mode_at_prompt"] = self.mode
        self._record()
        self.turn = asyncio.create_task(self._run_script())
        self.turn.add_done_callback(die_with_the_turn)
        return schema.PromptResponse(message_id="prompt")

    async def cancel_session(self, session_id, **kwargs):
        if self.turn and not self.turn.done() and not self.script.get("ignore_cancel"):
            self.turn.cancel()
            await self._idle("cancelled")

    async def _run_script(self) -> None:
        for step in self.script.get("steps", []):
            await self._step(step)
        summary = self.script.get("summary", "")
        if self.script.get("report"):
            summary = json.dumps(RECORDED)
        half = len(summary) // 2
        for chunk in (summary[:half], summary[half:]):
            if chunk:
                await self._say("summary", chunk)
        if failure := self.script.get("failure"):
            await self._fail(failure)
        else:
            await self._idle(self.script.get("stop_reason", "end_turn"))

    async def _fail(self, failure: dict) -> None:
        category = failure.get("category")
        meta = None
        if category is not None and self.announced:
            meta = {"jetbrains": {"air": {"sessionFailure": {"category": category}}}}
        await self._send(
            schema.IdleSessionStateUpdate(
                session_update="state_update",
                state="idle",
                stop_reason="error",
                error=schema.Error(code=failure["code"], message=failure.get("message", "")),
                field_meta=meta,
            )
        )

    async def _say(self, message_id: str, words: str) -> None:
        await self._send(
            schema.AgentMessageChunk(
                session_update="agent_message_chunk", message_id=message_id, content=text(words)
            )
        )

    async def _step(self, step: dict) -> None:
        if "call" in step:
            await self._call(step["call"], step.get("arguments", {}))
        elif "permission" in step:
            await self._ask(step.get("id") or self._next_id(), step["permission"])
        elif "tool_update" in step:
            call_id = step.get("id") or self._next_id()
            raw = {"raw_input": step["raw_input"]} if "raw_input" in step else {}
            status = step.get("status", "pending")
            await self._update(call_id, status, name=step["tool_update"], **raw)
        elif "edit" in step:
            await self._edit(step["edit"])
        elif "foreign" in step:
            await self._mcp_call(self._next_id(), *step["foreign"], {})
        elif "shell" in step:
            call_id = self._next_id()
            await self._command(call_id, step["shell"], name="exec_command")
            await self._update(call_id, "completed")
        elif "shell_asks" in step:
            await self._asking_command(step["shell_asks"])
        elif "startup_failed" in step:
            await self._update(
                "mcp_startup.groundly.0f9a",
                "failed",
                kind="other",
                title="mcp__groundly__startup",
            )
        elif "ask_student" in step:
            answer = await self.conn.create_elicitation(
                message=step["ask_student"],
                mode="form",
                session_id=SESSION,
                requested_schema=schema.ElicitationSchema(properties={}),
            )
            self.seen.setdefault("answers", []).append(answer.action)
            self._record()
        elif "set_mode" in step:
            self.mode = step["set_mode"] or self.mode
            await self._options(self._config() if step["set_mode"] else [])
        elif "say" in step:
            await self._say("said", step["say"])
        elif "sleep" in step:
            await asyncio.sleep(step["sleep"])
        elif step.keys() & {"read", "listdir", "connect"}:
            record_result(step | {"outcome": probe(step)})
        elif "env" in step:
            record_result({"names": sorted(os.environ)})
        elif "print" in step:
            self.out.write((step["print"] + "\n").encode())
            await self.out.drain()
        elif "exit" in step:
            await self.out.drain()
            os._exit(step["exit"])
        else:
            raise ValueError(f"unknown step: {step}")

    async def _call(self, tool: str, arguments: dict) -> None:
        assert self.mcp, "a call step needs a session with a stdio MCP server"
        arguments = {name: self._from_prompt(value) for name, value in arguments.items()}
        call_id, name = self._next_id(), f"mcp__{self.server}__{tool}"
        if self.codex:
            await self._mcp_call(call_id, self.server, tool, arguments)
            allowed = await self._reads_only(tool) or await self._ask_codex(
                "Run MCP tool?",
                {"tool_call_id": call_id, "kind": "execute"},
                _TOOL_OPTIONS,
                is_mcp_tool_approval=True,  # the SDK puts these in `_meta`
            )
        else:
            await self._update(call_id, "pending", name=name)
            allowed = self.mode != "default" or await self._ask(call_id, name)
        if not allowed:
            await self._update(call_id, "failed")
            return
        result = await self.mcp.call_tool(tool, arguments, raise_on_error=False)
        record_result(
            {"error": " ".join(getattr(c, "text", "") for c in result.content)}
            if result.is_error
            else result.structured_content
        )
        await self._update(call_id, "failed" if result.is_error else "completed")

    async def _reads_only(self, tool: str) -> bool:
        assert self.mcp
        found = next((t for t in await self.mcp.list_tools() if t.name == tool), None)
        return bool(found and found.annotations and found.annotations.readOnlyHint)

    async def _mcp_call(self, call_id: str, server: str, tool: str, arguments: dict) -> None:
        await self._update(
            call_id,
            "in_progress",
            kind="execute",
            title=f"{server}: {tool}",
            raw_input={"server": server, "tool": tool, "arguments": arguments},
            field_meta={"is_mcp_tool_call": True},
        )

    async def _edit(self, path: str) -> None:
        call_id, locations = self._next_id(), [{"path": path}]
        await self._update(
            call_id, "in_progress", kind="edit", title="Editing files", locations=locations
        )
        call = {"tool_call_id": call_id, "title": "Edit files", "kind": "edit"}
        if await self._ask_codex("Edit files?", call | {"locations": locations}, _TOOL_OPTIONS):
            Path(path).write_text("edited")
            await self._update(call_id, "completed")
        else:
            await self._update(call_id, "failed")

    async def _command(self, call_id: str, command: str, **named: Any) -> dict:
        raw = {"command": f"/bin/zsh -lc '{command}'", "cwd": "/tmp"}
        await self._update(
            call_id, "in_progress", kind="execute", title=command, raw_input=raw, **named
        )
        return raw

    async def _asking_command(self, command: str) -> None:
        call_id = self._next_id()
        raw = await self._command(call_id, command)
        call = {"tool_call_id": call_id, "title": command, "kind": "execute", "raw_input": raw}
        if await self._ask_codex("Run command?", call, _COMMAND_OPTIONS):
            await self._update(call_id, "completed")
        else:
            await self._update(call_id, "failed")
            await self._idle("cancelled")

    async def _ask_codex(self, title: str, call: dict, options: tuple, **meta: Any) -> bool:
        response = await self.conn.request_permission(
            session_id=SESSION,
            title=title,
            options=[
                schema.PermissionOption(option_id=id, name=id, kind=kind) for id, kind in options
            ],
            subject=schema.ToolCallPermissionSubjectVariant(
                type="tool_call", tool_call=schema.ToolCallUpdate(**call)
            ),
            **meta,
        )
        chosen = getattr(response.outcome, "option_id", None)
        self.seen.setdefault("permissions", []).append(response.outcome.outcome)
        self.seen.setdefault("chosen", []).append(chosen)
        self._record()
        return chosen is not None and chosen.startswith(("allow", "accept"))

    def _from_prompt(self, value: Any) -> Any:
        if not (isinstance(value, dict) and value.keys() == {"from_prompt"}):
            return value
        if found := re.search(value["from_prompt"], self.seen["prompts"][-1]):
            return found[1]
        raise ValueError(f"the prompt holds no {value['from_prompt']}")

    def _next_id(self) -> str:
        self.calls += 1
        return f"call-{self.calls}"

    async def _ask(self, call_id: str, name: str | None) -> bool:
        named: dict[str, Any] = {"name": name} if name else {}
        response = await self.conn.request_permission(
            session_id=SESSION,
            title=name or call_id,
            options=[
                schema.PermissionOption(option_id="allow", name="Allow", kind="allow_once"),
                schema.PermissionOption(option_id="reject", name="Reject", kind="reject_once"),
            ],
            subject=schema.ToolCallPermissionSubjectVariant(
                type="tool_call",
                tool_call=schema.ToolCallUpdate(tool_call_id=call_id, **named),
            ),
        )
        self.seen.setdefault("permissions", []).append(response.outcome.outcome)
        self._record()
        return getattr(response.outcome, "option_id", None) == "allow"

    async def _update(self, call_id: str, status: str, **named: Any) -> None:
        await self._send(
            schema.SessionToolCallUpdate(
                session_update="tool_call_update", tool_call_id=call_id, status=status, **named
            )
        )

    async def _options(self, options: list) -> None:
        await self._send(
            schema.ConfigOptionUpdate(session_update="config_option_update", config_options=options)
        )

    async def _idle(self, stop_reason: str) -> None:
        await self._send(
            schema.IdleSessionStateUpdate(
                session_update="state_update", state="idle", stop_reason=stop_reason
            )
        )

    async def _send(self, update) -> None:
        await self.conn.session_update(session_id=SESSION, update=update)


async def answer_as_another_version(
    version: int, reader: asyncio.StreamReader, out: asyncio.StreamWriter
) -> None:
    """The SDK refuses to answer any version but 2, so this is written by hand, in the shape a v1
    agent answers in. Then it waits for the end of its input."""
    request = json.loads(await reader.readline())
    result = {"protocolVersion": version, "agentCapabilities": {}, "authMethods": []}
    out.write(
        (json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}) + "\n").encode()
    )
    await out.drain()
    await reader.read()


async def main() -> None:
    script = json.loads(Path(os.environ["FAKE_AGENT_SCRIPT"]).read_text())
    reader, writer = await stdio_streams()
    writer.transport.set_write_buffer_limits(0)  # drain() empties it, so `exit` loses nothing
    if script["protocol_version"] != 2:
        await answer_as_another_version(script["protocol_version"], reader, writer)
        return
    agent = FakeAgent(script, writer)
    try:
        await v2.run_agent(agent, writer, reader)
    finally:
        if agent.mcp:
            await agent.mcp.close()


if __name__ == "__main__":
    asyncio.run(main())
