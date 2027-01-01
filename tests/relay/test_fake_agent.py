"""The fake ACP v2 agent, driven as the bridge drives a real one."""

import asyncio
import json
import os
import shutil
import sys
import tempfile
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import pytest
import uvicorn
from acp.experimental import v2
from acp.experimental.v2 import schema
from fastmcp import FastMCP

FAKE_AGENT = Path(__file__).parents[1] / "fake_agent.py"


class Recorder:
    """An ACP client that records what the agent sends and answers each permission request."""

    def __init__(self, allow: bool = True) -> None:
        self.allow = allow
        self.updates: list = []
        self.asked: list = []
        self.idle: asyncio.Future = asyncio.get_running_loop().create_future()

    async def session_update(self, session_id, update, **kwargs):
        self.updates.append(update)
        if getattr(update, "state", None) == "idle":
            self.idle.set_result(update)

    async def request_permission(self, session_id, title, options, subject=None, **kwargs):
        assert isinstance(subject, schema.ToolCallPermissionSubjectVariant)
        self.asked.append(subject.tool_call)
        if not self.allow:
            return schema.RequestPermissionResponse(
                outcome=schema.CancelledPermissionOutcome(outcome="cancelled")
            )
        once = next(o for o in options if o.kind == "allow_once")
        return schema.RequestPermissionResponse(
            outcome=schema.SelectedPermissionOutcomeVariant(
                outcome="selected", option_id=once.option_id
            )
        )

    def calls(self) -> list:
        return [u for u in self.updates if u.session_update == "tool_call_update"]

    def summary(self) -> str:
        return "".join(
            u.content.text for u in self.updates if u.session_update == "agent_message_chunk"
        )


@pytest.fixture
async def core():
    """A stand-in Core on a unix socket, and the folder that holds the socket."""
    mcp = FastMCP("core")
    searched: list[str] = []

    @mcp.tool
    async def search(subject: str, query: str) -> list[dict]:
        searched.append(query)
        return [{"subject": subject, "text": query}]

    folder = Path(tempfile.mkdtemp(prefix="groundly-run-"))
    web = uvicorn.Server(
        uvicorn.Config(mcp.http_app(path="/mcp"), uds=str(folder / "mcp.sock"), log_level="warning")
    )
    task = asyncio.create_task(web.serve())
    while not web.started:
        assert not task.done(), "the server did not start"
        await asyncio.sleep(0.01)
    yield folder, searched
    web.should_exit = True
    await task
    shutil.rmtree(folder)


@asynccontextmanager
async def agent(folder: Path, client: Recorder, mode: str | None = "default", **script):
    """Start the fake agent with a session whose only MCP server is the relay."""
    (folder / "script.json").write_text(
        json.dumps(
            {
                "protocol_version": 2,
                "mode_takes": True,
                "ignore_cancel": False,
                "steps": [],
                "stop_reason": "end_turn",
                "summary": "Stored 2 questions.",
                **script,
            }
        )
    )
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(FAKE_AGENT),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        env={
            **os.environ,
            "GROUNDLY_HOME": str(folder),
            "FAKE_AGENT_SCRIPT": str(folder / "script.json"),
            "FAKE_AGENT_RESULTS": str(folder / "results.jsonl"),
            "FAKE_AGENT_SEEN": str(folder / "seen.json"),
        },
    )
    assert process.stdin and process.stdout
    client.process = process
    connection = v2.connect_to_agent(client, process.stdin, process.stdout)
    try:
        await connection.initialize(
            protocol_version=2, info=schema.Implementation(name="test", version="0")
        )
        session = await connection.new_session(
            cwd=str(folder),
            mcp_servers=[
                schema.StdioMcpServer(
                    type="stdio",
                    name="groundly",
                    command=sys.executable,
                    args=["-m", "groundly_mcp"],
                    env=[
                        schema.EnvVariable(
                            name="GROUNDLY_MCP_SOCKET", value=str(folder / "mcp.sock")
                        )
                    ],
                )
            ],
            system_prompt=schema.SystemPrompt(
                mode="append", content=[schema.TextContentBlock(type="text", text="the skill")]
            ),
        )
        if mode is not None:
            answer = await connection.set_config_option(
                config_id="mode", session_id=session.session_id, value=mode, type="id"
            )
            (option,) = answer.config_options
            assert option.current_value == (mode if script.get("mode_takes", True) else "auto")
        yield connection, session.session_id
    finally:
        await connection.close()
        process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), 10)
        finally:
            if process.returncode is None:
                process.kill()


async def turn(connection, session_id: str, client: Recorder, words: str = "do it"):
    await connection.prompt(
        session_id=session_id, prompt=[schema.TextContentBlock(type="text", text=words)]
    )
    return await asyncio.wait_for(asyncio.shield(client.idle), 20)


SEARCH = {"call": "search", "arguments": {"subject": "apd", "query": "q"}}


@pytest.mark.parametrize(
    "mode, takes, asked", [(None, True, 0), ("default", True, 1), ("default", False, 0)]
)
async def test_it_asks_before_a_call_only_in_default_mode(core, mode, takes, asked):
    folder, searched = core
    client = Recorder()
    async with agent(folder, client, mode, mode_takes=takes, steps=[SEARCH]) as (conn, sid):
        await turn(conn, sid, client)
    assert len(client.asked) == asked
    assert searched == ["q"]


async def test_it_calls_the_relayed_tool_when_allowed_and_records_the_result(core):
    folder, searched = core
    client = Recorder()
    async with agent(folder, client, steps=[SEARCH]) as (conn, sid):
        await turn(conn, sid, client)
    first, last = client.calls()
    assert first.name == client.asked[0].name == "mcp__groundly__search"
    assert last.tool_call_id == first.tool_call_id == client.asked[0].tool_call_id
    assert "name" not in last.model_fields_set
    assert last.status == "completed"
    assert searched == ["q"]
    assert json.loads((folder / "results.jsonl").read_text()) == {
        "result": [{"subject": "apd", "text": "q"}]
    }


FROM_PROMPT = {
    "call": "search",
    "arguments": {"subject": "apd", "query": {"from_prompt": "topic id ([^ :]+)"}},
}


async def test_it_fills_an_argument_from_its_prompt(core):
    folder, searched = core
    client = Recorder()
    async with agent(folder, client, steps=[FROM_PROMPT]) as (conn, sid):
        await turn(conn, sid, client, "topic id 3-abcd: go")
    assert searched == ["3-abcd"]
    assert json.loads((folder / "results.jsonl").read_text()) == {
        "result": [{"subject": "apd", "text": "3-abcd"}]
    }


async def test_a_prompt_without_the_argument_ends_the_agent(core):
    folder, searched = core
    client = Recorder()
    async with agent(folder, client, steps=[FROM_PROMPT]) as (conn, sid):
        with suppress(ConnectionError):  # it may be gone before it answers
            await conn.prompt(
                session_id=sid, prompt=[schema.TextContentBlock(type="text", text="do it")]
            )
        assert await asyncio.wait_for(client.process.wait(), 20) == 70
    assert searched == [] and client.calls() == []


async def test_it_does_not_call_a_tool_it_was_refused(core):
    folder, searched = core
    client = Recorder(allow=False)
    async with agent(folder, client, steps=[SEARCH]) as (conn, sid):
        await turn(conn, sid, client)
    assert searched == []
    assert client.calls()[-1].status == "failed"


async def test_it_names_a_foreign_tool_without_calling_anything(core):
    folder, searched = core
    client = Recorder()
    steps = [{"tool_update": "Bash"}, {"permission": "Read"}, {"permission": None}]
    async with agent(folder, client, None, steps=steps) as (conn, sid):
        await turn(conn, sid, client)
    assert [c.name for c in client.calls()] == ["Bash"]
    assert client.asked[0].name == "Read"
    assert "name" not in client.asked[1].model_fields_set
    assert searched == []


async def test_it_ends_the_turn_with_its_stop_reason(core):
    folder, _ = core
    client = Recorder()
    async with agent(folder, client, stop_reason="max_tokens") as (conn, sid):
        idle = await turn(conn, sid, client)
    assert idle.stop_reason == "max_tokens"
    assert client.summary() == "Stored 2 questions."
    seen = json.loads((folder / "seen.json").read_text())
    assert seen.pop("pid") > 0
    seen.pop("switches")  # this process's own environment
    assert seen == {
        "system_prompt": "the skill",
        "cwd": str(folder),
        "mcp_servers": ["groundly"],
        "meta": {},
        "prompts": ["do it"],
        "config": [["mode", "default"]],
        "mode_at_prompt": "default",
    }


@pytest.mark.parametrize("ignore, reason", [(False, "cancelled"), (True, "end_turn")])
async def test_a_cancel_ends_the_turn_cancelled(core, ignore, reason):
    """Unless it ignores the cancel: then it goes on as if nothing came."""
    folder, _ = core
    client = Recorder()
    steps = [{"tool_update": "Bash"}, {"sleep": 2 if ignore else 30}]
    async with agent(folder, client, ignore_cancel=ignore, steps=steps) as (conn, sid):
        running = asyncio.create_task(turn(conn, sid, client))
        while not client.calls():
            await asyncio.sleep(0.01)
        await conn.cancel_session(session_id=sid)
        idle = await running
    assert idle.stop_reason == reason


@asynccontextmanager
async def raw_agent(folder: Path, **script):
    """The fake agent with its stdio read line by line, and a request sent the same way."""
    (folder / "script.json").write_text(json.dumps(script))
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(FAKE_AGENT),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        limit=4 * 1024 * 1024,
        env={**os.environ, "FAKE_AGENT_SCRIPT": str(folder / "script.json")},
    )
    assert process.stdin and process.stdout

    async def request(number: int, method: str, params: dict) -> dict:
        assert process.stdin and process.stdout
        message = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
        process.stdin.write((json.dumps(message) + "\n").encode())
        return json.loads(await asyncio.wait_for(process.stdout.readline(), 10))

    try:
        yield process, request
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()


INITIALIZE = {"protocolVersion": 2, "info": {"name": "test", "version": "0"}}


async def test_it_answers_initialize_with_a_scripted_version(tmp_path):
    async with raw_agent(tmp_path, protocol_version=1) as (process, request):
        answer = await request(7, "initialize", INITIALIZE)
        assert (answer["id"], answer["result"]["protocolVersion"]) == (7, 1)
        assert process.stdin
        process.stdin.close()
        assert await asyncio.wait_for(process.wait(), 10) == 0


async def test_it_prints_a_line_of_any_length_and_exits_with_the_scripted_code(tmp_path):
    line = "x" * (2 * 1024 * 1024)
    steps = [{"print": "not json"}, {"print": line}, {"exit": 3}]
    async with raw_agent(tmp_path, protocol_version=2, steps=steps) as (process, request):
        await request(1, "initialize", INITIALIZE)
        session = await request(2, "session/new", {"cwd": str(tmp_path)})
        params = {
            "sessionId": session["result"]["sessionId"],
            "prompt": [{"type": "text", "text": "do it"}],
        }
        message = {"jsonrpc": "2.0", "id": 3, "method": "session/prompt", "params": params}
        assert process.stdin and process.stdout
        process.stdin.write((json.dumps(message) + "\n").encode())
        # The turn's first line may reach the pipe before the reply to the prompt.
        rest = await asyncio.wait_for(process.stdout.read(), 20)
        assert await asyncio.wait_for(process.wait(), 10) == 3
    printed = [text for text in rest.decode().splitlines() if not text.startswith("{")]
    assert printed == ["not json", line]
