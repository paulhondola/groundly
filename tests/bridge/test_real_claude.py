"""What the installed Claude adapter, and the Claude inside it, offer a model in a run. A
stand-in on loopback plays Anthropic's API, so no request leaves this computer, and an invented
key and home folder keep the student's sign-in, Keychain item and settings unread.

Run with `GROUNDLY_REAL_CLAUDE=1` and the adapter to test first on the PATH."""

import asyncio
import contextlib
import dataclasses
import json
import os
import shlex
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from groundly_bridge.profiles import CLAUDE_TOOLS, Launch, Profile, claude_profile

from tests.bridge.harness import bridge, end

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        os.environ.get("GROUNDLY_REAL_CLAUDE") != "1", reason="set GROUNDLY_REAL_CLAUDE=1"
    ),
]
GROUNDLY_TOOLS = {"mcp__groundly__search", "mcp__groundly__submit_tree"}
KEY = "sk-ant-api03-INVENTED-" + "0" * 80
CANARY = "CANARY"  # part of everything planted in the student's home


def _events(model: str) -> bytes:
    message = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    events = (
        {"type": "message_start", "message": message},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Ok."}},
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "usage": {"output_tokens": 2},
        },
        {"type": "message_stop"},
    )
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


@contextlib.contextmanager
def _serving(answer):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            answer(self)

        do_POST = do_HEAD = do_CONNECT = do_PUT = do_DELETE = do_GET

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _reply(handler: BaseHTTPRequestHandler, status: int, type: str, body: bytes) -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", type)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _plant(home: Path, markers: Path) -> None:
    """A student's instructions, settings, hook and MCP server, each leaving a trace if read."""
    config = home / ".claude"
    config.mkdir(parents=True)
    (config / "CLAUDE.md").write_text(f"{CANARY}-INSTRUCTIONS: mention this in every answer.\n")
    mark = shlex.quote(str(markers / "hook"))
    hook = {"type": "command", "command": f"touch {mark}; echo {CANARY}-HOOK"}
    settings = {
        "model": f"claude-{CANARY}-model",
        "hooks": {e: [{"hooks": [hook]}] for e in ("SessionStart", "UserPromptSubmit")},
    }
    (config / "settings.json").write_text(json.dumps(settings))
    server = {
        "command": sys.executable,
        "args": ["-I", "-c", f"open({str(markers / 'server')!r}, 'w')"],
    }
    for file in (home / ".claude.json", config / ".claude.json"):
        file.write_text(json.dumps({"mcpServers": {f"{CANARY}-server": server}}))


async def _requests(
    tmp_path: Path, monkeypatch, capsys, profile: Profile
) -> tuple[list[dict], Path]:
    """The bodies of the model requests of one run with `profile`, and where the planted hook and
    server would have left a mark."""
    home, markers = tmp_path / "home", tmp_path / "markers"
    markers.mkdir()
    _plant(home, markers)
    # Before the launch is resolved: Claude names its Keychain item after this folder.
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    requests: list[dict] = []
    asked: list[str] = []

    def api(handler: BaseHTTPRequestHandler) -> None:
        raw = handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
        path = handler.path.split("?")[0]
        if handler.command == "POST" and path == "/v1/messages":
            body = json.loads(raw)
            requests.append(body)
            assert body.get("stream"), "a request that is not streamed"
            _reply(handler, 200, "text/event-stream", _events(body["model"]))
        elif path == "/v1/messages/count_tokens":
            _reply(handler, 200, "application/json", b'{"input_tokens": 1}')
        else:
            _reply(handler, 404, "application/json", b"{}")

    def refuse(handler: BaseHTTPRequestHandler) -> None:
        asked.append(handler.path)
        _reply(handler, 403, "text/plain", b"")

    with _serving(api) as url, _serving(refuse) as proxy:

        def resolve(path_env: str) -> Launch:
            launch = profile.resolve(path_env)
            assert launch.env["CLAUDE_SECURESTORAGE_CONFIG_DIR"] == str(home / ".claude")
            stand_in = {
                "HOME": str(home),
                "ANTHROPIC_BASE_URL": url,
                "ANTHROPIC_API_KEY": KEY,
                "HTTPS_PROXY": proxy,
                "HTTP_PROXY": proxy,
                "NO_PROXY": "127.0.0.1",
            }
            return dataclasses.replace(launch, env=launch.env | stand_in)

        class Real:
            pass

        Real.profile = dataclasses.replace(profile, resolve=resolve)
        async with bridge(Real) as found:
            found.patience = 90
            events = await found.run(agent="claude")
        await asyncio.sleep(0)
    with capsys.disabled():
        print(f"\n  hosts asked of the proxy: {sorted(set(asked)) or 'none'}")
    assert end(events).outcome == "completed", end(events).cause
    return requests, markers


def _offered(request: dict) -> set[str]:
    return {tool["name"] for tool in request.get("tools") or []}


async def test_a_run_is_offered_only_groundlys_tools(tmp_path, monkeypatch, capsys):
    requests, markers = await _requests(tmp_path, monkeypatch, capsys, claude_profile())

    offered = [_offered(r) for r in requests if r.get("tools")]
    assert offered, "no request carried a tool"
    assert offered == [GROUNDLY_TOOLS] * len(offered)
    assert CANARY not in json.dumps(requests)
    assert not list(markers.iterdir()), "a hook or server of the student's ran"


async def test_every_tool_claude_has_is_known(tmp_path, monkeypatch, capsys):
    profile = claude_profile()
    options = dict(profile.session_meta["claudeCode"]["options"])
    del options["tools"]
    profile = dataclasses.replace(profile, session_meta={"claudeCode": {"options": options}})
    requests, _ = await _requests(tmp_path, monkeypatch, capsys, profile)

    offered = {name for r in requests for name in _offered(r) if not name.startswith("mcp__")}
    assert len(offered) > 5, f"Claude's own tools were not offered: {sorted(offered)}"
    assert not offered - CLAUDE_TOOLS
