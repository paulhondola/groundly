"""The relay as a sandboxed agent runs it: a process of its own, reaching a unix socket."""

import asyncio
import os
import shutil
import sys
import tempfile
from contextlib import asynccontextmanager

import pytest
import uvicorn
from fastmcp import Client, FastMCP
from fastmcp.client.transports import StdioTransport
from fastmcp.exceptions import ToolError
from groundly_contracts.runtime import VERSION, write_start
from starlette.responses import JSONResponse


def server(tool: str) -> FastMCP:
    """A stand-in Core with one tool, which answers /api/status as this version."""
    mcp = FastMCP("core")

    @mcp.tool(name=tool)
    async def named() -> str:
        return tool

    @mcp.custom_route("/api/status", methods=["GET"])
    async def status(_request):
        return JSONResponse({"version": VERSION})

    return mcp


@asynccontextmanager
async def serving(mcp: FastMCP, **bind):
    web = uvicorn.Server(uvicorn.Config(mcp.http_app(path="/mcp"), log_level="warning", **bind))
    task = asyncio.create_task(web.serve())
    try:
        while not web.started:
            assert not task.done(), "the server did not start"
            await asyncio.sleep(0.01)
        yield web
    finally:
        web.should_exit = True
        await task


@pytest.fixture
def socket_path():
    """A short folder of its own: a unix socket path stays under 100 bytes."""
    folder = tempfile.mkdtemp(prefix="groundly-run-")
    yield os.path.join(folder, "mcp.sock")
    shutil.rmtree(folder)


def relay(**env: str) -> Client:
    inherited = {k: v for k, v in os.environ.items() if k != "GROUNDLY_MCP_SOCKET"}
    return Client(
        StdioTransport(
            sys.executable, ["-m", "groundly_mcp"], env={**inherited, **env}, keep_alive=False
        )
    )


@asynccontextmanager
async def announced(monkeypatch, home, tool: str):
    """A Core on a loopback port that start.json under `home` names."""
    monkeypatch.setenv("GROUNDLY_HOME", str(home))
    async with serving(server(tool), host="127.0.0.1", port=0) as web:
        write_start(web.servers[0].sockets[0].getsockname()[1])
        yield


async def test_the_relay_reaches_a_server_on_a_unix_socket(socket_path, tmp_path, monkeypatch):
    async with (
        announced(monkeypatch, tmp_path, "from_start_json"),
        serving(server("from_socket"), uds=socket_path),
        relay(GROUNDLY_MCP_SOCKET=socket_path) as client,
    ):
        assert [t.name for t in await client.list_tools()] == ["from_socket"]
        result = await client.call_tool("from_socket", {})
    assert result.data == "from_socket"


async def test_without_the_variable_the_relay_reads_start_json(tmp_path, monkeypatch):
    async with announced(monkeypatch, tmp_path, "from_start_json"), relay() as client:
        result = await client.call_tool("from_start_json", {})
    assert result.data == "from_start_json"


async def test_a_missing_socket_names_the_cause(socket_path, tmp_path, monkeypatch):
    """A live Core named by start.json is not used instead: inside a run only the socket is."""
    async with (
        announced(monkeypatch, tmp_path, "from_start_json"),
        relay(GROUNDLY_MCP_SOCKET=socket_path) as client,
    ):
        with pytest.raises(ToolError, match="isn't running"):
            await client.call_tool("search", {"subject": "demo", "query": "q"})
        assert "search" in [t.name for t in await client.list_tools()]


async def test_the_relay_prints_no_banner_and_so_asks_for_no_update(tmp_path):
    """FastMCP's banner looks up its latest release online; a run's relay must not."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "groundly_mcp",
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "GROUNDLY_HOME": str(tmp_path)},
    )
    _, errors = await asyncio.wait_for(process.communicate(), 30)
    assert process.returncode == 0
    assert "gofastmcp.com" not in errors.decode()
