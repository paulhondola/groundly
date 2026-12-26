# ruff: noqa: F401, F811
"""The name an agent gives the relay is the one Core records. The relay runs as a process of its
own, over stdio, as a host starts it."""

import asyncio
import json
import os
import sys

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from groundly_contracts.runtime import write_start
from groundly_telemetry import shutdown_tracing
from mcp.types import Implementation

from tests.integration.test_agent_calls import LEGACY, MODERN, _tool_spans, traces
from tests.integration.test_run_scope import served


@pytest.fixture
def core(served, traces, tmp_path, monkeypatch):
    """Core tracing into a file, announced by start.json. Gives the file."""
    _app, client = served
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    write_start(client.base_url.port)
    return traces


def _env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k != "GROUNDLY_MCP_SOCKET"}


async def _call(mode: str, version: str, name: str) -> None:
    """One `list_subjects` through the relay by an agent called `name`, on `version`."""
    transport = StdioTransport(sys.executable, ["-m", "groundly_mcp"], env=_env(), keep_alive=False)
    agent = Implementation(name=name, version="1")
    async with Client(transport, client_info=agent, mode=mode) as client:
        assert client.protocol_version == version
        await client.call_tool("list_subjects", {})


async def _call_without_client_info() -> None:
    """One raw `tools/call` line on 2026-07-28 that names no agent, which no FastMCP client
    sends."""
    prefix = "io.modelcontextprotocol/"
    meta = {f"{prefix}protocolVersion": MODERN, f"{prefix}clientCapabilities": {}}
    params = {"name": "list_subjects", "arguments": {}, "_meta": meta}
    line = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "groundly_mcp",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        env=_env(),
    )
    try:
        process.stdin.write(json.dumps(line).encode() + b"\n")
        async with asyncio.timeout(30):
            reply: dict = {}
            while reply.get("id") != 1:
                reply = json.loads(await process.stdout.readline())
            await process.communicate()  # closes stdin only once the call has answered
        assert not reply["result"].get("isError"), reply
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


def _only_span(db) -> dict:
    shutdown_tracing()
    ((row, attributes),) = _tool_spans(db)
    assert row["name"] == "tool list_subjects"
    return attributes


MODES = [("legacy", LEGACY), ("auto", MODERN)]


@pytest.mark.parametrize(("mode", "version"), MODES)
async def test_a_relayed_call_has_its_agents_name(core, mode, version):
    await _call(mode, version, "codex-mcp-client")
    assert _only_span(core)["groundly.client"] == "codex-mcp-client"


@pytest.mark.parametrize(("mode", "version"), [*MODES, (None, MODERN)])
async def test_a_relayed_agent_without_a_name_has_none(core, mode, version):
    if mode is None:
        await _call_without_client_info()
    else:
        await _call(mode, version, "")
    assert "groundly.client" not in _only_span(core)
