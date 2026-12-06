"""Scripted fake ACP agent for offline AcpDriver and Runner contract tests."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import acp
from acp import schema
from pydantic import TypeAdapter


def _load_config() -> dict[str, Any]:
    path = os.environ.get("FAKE_ACP_CONFIG")
    if not path or not Path(path).exists():
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _log(entry: dict[str, Any]) -> None:
    path = os.environ.get("FAKE_ACP_LOG")
    if not path:
        return
    with Path(path).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


_UPDATE_ADAPTER = TypeAdapter(
    schema.AgentThoughtChunk
    | schema.AgentMessageChunk
    | schema.ToolCallStart
    | schema.ToolCallProgress
)

_CONFIG_OPT_ADAPTER = TypeAdapter(
    schema.SessionConfigOptionSelect | schema.SessionConfigOptionBoolean
)


class FakeAcpAgent:
    """In-repo ACP agent driven by FAKE_ACP_CONFIG JSON."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        self._cfg = cfg
        self._conn: acp.Client | None = None
        self._cancelled = asyncio.Event()
        self._mcp_servers: list[dict[str, Any]] = []

    def on_connect(self, conn: acp.Client) -> None:
        self._conn = conn

    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: schema.ClientCapabilities | None = None,
        client_info: schema.Implementation | None = None,
        **kwargs: Any,
    ) -> schema.InitializeResponse:
        _log(
            {
                "event": "initialize",
                "warp_protocol": os.getenv("WARP_CLI_AGENT_PROTOCOL_VERSION"),
                "protocol_version": protocol_version,
                "client_capabilities": (
                    client_capabilities.model_dump(by_alias=True, exclude_none=True)
                    if client_capabilities
                    else None
                ),
                "client_info": (
                    client_info.model_dump(by_alias=True, exclude_none=True)
                    if client_info
                    else None
                ),
            }
        )
        if err := self._cfg.get("initialize_error"):
            raise acp.RequestError.internal_error({"detail": err})
        caps = schema.AgentCapabilities.model_validate(self._cfg.get("agent_capabilities", {}))
        return schema.InitializeResponse(
            protocol_version=acp.PROTOCOL_VERSION,
            agent_capabilities=caps,
        )

    async def new_session(
        self,
        cwd: str,
        additional_directories: list[str] | None = None,
        mcp_servers: list[Any] | None = None,
        system_prompt: schema.SystemPrompt | None = None,
        config_options: list[Any] | None = None,
        **kwargs: Any,
    ) -> schema.NewSessionResponse:
        dumped_servers = [
            s.model_dump(by_alias=True, exclude_none=True) for s in (mcp_servers or [])
        ]
        self._mcp_servers = dumped_servers
        _log(
            {
                "event": "new_session",
                "cwd": cwd,
                "mcp_servers": dumped_servers,
                "system_prompt": (
                    system_prompt.model_dump(by_alias=True, exclude_none=True)
                    if system_prompt
                    else None
                ),
                "meta": kwargs,
            }
        )
        if err := self._cfg.get("new_session_error"):
            raise acp.RequestError.internal_error({"detail": err})
        modes = (
            schema.SessionModeState.model_validate(self._cfg["modes"])
            if self._cfg.get("modes") is not None
            else None
        )
        raw_opts = self._cfg.get("config_options")
        parsed_opts = (
            [_CONFIG_OPT_ADAPTER.validate_python(opt) for opt in raw_opts]
            if raw_opts is not None
            else None
        )
        return schema.NewSessionResponse(
            session_id="sess-fake-1",
            modes=modes,
            config_options=parsed_opts,
        )

    async def set_session_mode(
        self, session_id: str, mode_id: str, **kwargs: Any
    ) -> schema.SetSessionModeResponse:
        _log({"event": "set_session_mode", "session_id": session_id, "mode_id": mode_id})
        return schema.SetSessionModeResponse()

    async def set_config_option(
        self, config_id: str, session_id: str, value: str | bool, **kwargs: Any
    ) -> schema.SetSessionConfigOptionResponse:
        _log(
            {
                "event": "set_config_option",
                "session_id": session_id,
                "config_id": config_id,
                "value": value,
            }
        )
        return schema.SetSessionConfigOptionResponse(config_options=[])

    async def cancel(self, session_id: str, **kwargs: Any) -> None:
        _log({"event": "cancel", "session_id": session_id})
        if self._cfg.get("hang_cancel"):
            await asyncio.sleep(60)
            return
        self._cancelled.set()

    def _outcome_file_path(self) -> Path | None:
        for srv in self._mcp_servers:
            args = srv.get("args") or []
            if "--page-outcome-file" in args:
                idx = args.index("--page-outcome-file")
                if idx + 1 < len(args):
                    return Path(args[idx + 1])
        return None

    async def prompt(
        self,
        session_id: str,
        prompt: list[Any],
        **kwargs: Any,
    ) -> schema.PromptResponse:
        _log(
            {
                "event": "prompt",
                "session_id": session_id,
                "prompt": [b.model_dump(by_alias=True, exclude_none=True) for b in prompt],
            }
        )
        assert self._conn is not None
        if self._cfg.get("send_auth_status_update"):
            await self._conn.auth_status_update(state="authenticated")
        if auth_err := self._cfg.get("auth_error"):
            raise acp.RequestError.auth_required({"hint": auth_err})

        for step in self._cfg.get("steps", []):
            kind = step["type"]
            if kind == "session_update":
                update = _UPDATE_ADAPTER.validate_python(step["update"])
                await self._conn.session_update(session_id=session_id, update=update)
            elif kind == "request_permission":
                tool_call = schema.ToolCallUpdate.model_validate(step["tool_call"])
                options = [schema.PermissionOption.model_validate(o) for o in step["options"]]
                resp = await self._conn.request_permission(
                    session_id=session_id, tool_call=tool_call, options=options
                )
                _log(
                    {
                        "event": "permission_response",
                        "tool_call_id": tool_call.tool_call_id,
                        "response": resp.model_dump(by_alias=True, exclude_none=True),
                    }
                )
            elif kind == "write_outcome":
                target = Path(step["path"]) if "path" in step else self._outcome_file_path()
                assert target is not None
                with target.open("a", encoding="utf-8") as fh:
                    for line in step["lines"]:
                        fh.write(line + "\n")
            elif kind == "hang":
                await asyncio.sleep(60)
            elif kind == "crash":
                if stderr := step.get("stderr"):
                    sys.stderr.write(stderr)
                    sys.stderr.flush()
                os._exit(int(step.get("exit_code", 2)))

        return schema.PromptResponse(
            stop_reason="cancelled" if self._cancelled.is_set() else "end_turn"
        )


def main() -> None:
    cfg = _load_config()
    _log({"event": "launch", "argv": sys.argv, "cwd": os.getcwd(), "pid": os.getpid()})
    if sys.argv[1:] == ["--version"] and cfg.get("version_stdout"):
        print(cfg["version_stdout"])
        sys.exit(0)
    if stderr := cfg.get("stderr"):
        sys.stderr.write(stderr)
        sys.stderr.flush()
    if stderr_bytes := cfg.get("stderr_bytes"):
        sys.stderr.write("x" * int(stderr_bytes) + "\n")
        sys.stderr.flush()
    if cfg.get("exit_on_launch") is not None:
        sys.exit(int(cfg["exit_on_launch"]))
    if pid_file := cfg.get("spawn_sleeper_file"):
        if cfg.get("sleeper_ignore_sigterm"):
            child = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    (
                        "import signal, sys, time; "
                        "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                        "sys.stdout.write('ready\\n'); sys.stdout.flush(); "
                        "time.sleep(60)"
                    ),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            assert child.stdout is not None
            child.stdout.readline()
            child.stdout.close()
        else:
            child = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(60)"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        Path(pid_file).write_text(f"{os.getpid()} {child.pid}", encoding="utf-8")
    asyncio.run(acp.run_agent(FakeAcpAgent(cfg), use_unstable_protocol=True))


if __name__ == "__main__":
    main()
