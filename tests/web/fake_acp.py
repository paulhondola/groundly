"""Scripted fake ACP agent for offline AcpDriver and Runner contract tests."""

import asyncio
import dataclasses
import hashlib
import json
import os
import platform
import plistlib
import subprocess
import sys
from collections.abc import Mapping, Sequence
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
                "custom_secret": os.getenv("CUSTOM_HOST_SECRET"),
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
        if self._cfg.get("malformed_before_init"):
            sys.stdout.write(str(self._cfg["malformed_before_init"]) + "\n")
            sys.stdout.flush()
            await asyncio.sleep(0.05)
        if err := self._cfg.get("initialize_error"):
            raise acp.RequestError.internal_error({"detail": err})
        caps = schema.AgentCapabilities.model_validate(self._cfg.get("agent_capabilities", {}))
        return schema.InitializeResponse(
            protocol_version=int(self._cfg.get("protocol_version", acp.PROTOCOL_VERSION)),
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
        if err := self._cfg.get("set_session_mode_error"):
            raise acp.RequestError.internal_error({"detail": err})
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
        if err := self._cfg.get("set_config_option_error"):
            raise acp.RequestError.internal_error({"detail": err})
        raw_resp = self._cfg.get("set_config_option_response")
        if raw_resp is not None:
            return schema.SetSessionConfigOptionResponse(
                config_options=[_CONFIG_OPT_ADAPTER.validate_python(opt) for opt in raw_resp]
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
        if (
            not self._mcp_servers
            and len(prompt) == 1
            and getattr(prompt[0], "text", "").strip() == "/usage"
            and not self._cfg.get("allow_usage_steps")
        ):
            assert self._conn is not None
            if md := self._cfg.get("usage_markdown"):
                await self._conn.session_update(
                    session_id=session_id,
                    update=schema.AgentMessageChunk(
                        session_update="agent_message_chunk",
                        content=schema.TextContentBlock(type="text", text=str(md)),
                    ),
                )
            return schema.PromptResponse(stop_reason="end_turn")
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
            elif kind == "malformed_stdout":
                sys.stdout.write(str(step["line"]) + "\n")
                sys.stdout.flush()
                await asyncio.sleep(float(step.get("pause_s", 0.05)))
            elif kind == "sleep_briefly":
                await asyncio.sleep(float(step.get("seconds", 0.05)))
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
    if sys.argv[1:] == ["usage", "--json"]:
        if (usage_json := cfg.get("usage_json")) is not None:
            print(json.dumps(usage_json))
        sys.exit(0)
    if sys.argv[1:] == ["app-server"]:
        if (rate_limits := cfg.get("rate_limits_json")) is not None:
            init = json.loads(sys.stdin.readline())
            print(json.dumps({"id": init["id"], "result": {}}), flush=True)
            sys.stdin.readline()
            req = json.loads(sys.stdin.readline())
            print(json.dumps({"id": req["id"], "result": rate_limits}), flush=True)
        sys.exit(0)
    if stderr := cfg.get("stderr"):
        sys.stderr.write(stderr)
        sys.stderr.flush()
    if stderr_bytes := cfg.get("stderr_bytes"):
        sys.stderr.write("x" * int(stderr_bytes) + "\n")
        sys.stderr.flush()
    if cfg.get("exit_on_launch") is not None:
        sys.exit(int(cfg["exit_on_launch"]))
    if raw_stdout := cfg.get("malformed_stdout_on_launch"):
        sys.stdout.write(str(raw_stdout) + "\n")
        sys.stdout.flush()
        sys.exit(int(cfg.get("malformed_exit_code", 0)))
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


def sha256_file(path: Path) -> str:
    """Compute hex SHA-256 of a local executable or metadata file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def install_npm_binary(
    root: Path,
    bin_dir: Path,
    *,
    package_name: str,
    bin_name: str,
    body: str,
    version: str = "1.0.0",
    entrypoint_relpath: str | None = None,
) -> tuple[Path, Path, dict[str, Any]]:
    """Install a realistic local npm package layout and symlink its binary into bin_dir."""
    pkg_root = root / "node_modules" / Path(package_name)
    rel = entrypoint_relpath or f"bin/{bin_name}"
    entrypoint = pkg_root / rel
    entrypoint.parent.mkdir(parents=True, exist_ok=True)
    entrypoint.write_text(body, encoding="utf-8")
    entrypoint.chmod(0o755)
    pkg_json = pkg_root / "package.json"
    pkg_json.write_text(
        json.dumps({"name": package_name, "version": version, "bin": {bin_name: f"./{rel}"}}),
        encoding="utf-8",
    )
    bin_dir.mkdir(parents=True, exist_ok=True)
    link = bin_dir / bin_name
    if link.exists() or link.is_symlink():
        link.unlink()
    link.symlink_to(entrypoint)
    meta = {
        "kind": "npm",
        "version": version,
        "sha256": sha256_file(entrypoint),
        "package_name": package_name,
        "bin_name": bin_name,
        "entrypoint_relpath": rel,
    }
    return link, entrypoint, meta


def install_bundle_binary(
    root: Path,
    bin_dir: Path,
    *,
    cli_name: str,
    bundle_id: str,
    body: str,
    version: str = "1.0.0",
) -> tuple[Path, Path, dict[str, Any]]:
    """Install a realistic local .app bundle layout with Info.plist and symlink into bin_dir."""
    app_root = root / "bundles" / f"{cli_name}.app"
    contents = app_root / "Contents"
    macos = contents / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    (contents / "Info.plist").write_bytes(
        plistlib.dumps(
            {
                "CFBundleIdentifier": bundle_id,
                "CFBundleShortVersionString": version,
                "CFBundleVersion": version,
            }
        )
    )
    exe = macos / cli_name
    exe.write_text(body, encoding="utf-8")
    exe.chmod(0o755)
    bin_dir.mkdir(parents=True, exist_ok=True)
    link = bin_dir / cli_name
    if link.exists() or link.is_symlink():
        link.unlink()
    link.symlink_to(exe)
    meta = {
        "kind": "bundle",
        "version": version,
        "sha256": sha256_file(exe),
        "bundle_id": bundle_id,
        "entrypoint_relpath": f"Contents/MacOS/{cli_name}",
    }
    return link, exe, meta


def _binary_qual(meta: Mapping[str, Any]) -> Any:
    from groundly.web import acp_driver

    cls = getattr(acp_driver, "BinaryQualification", None)
    if cls is None:
        return None
    return cls(**meta)


def build_qualification(
    profile: Any,
    *,
    host_cli: Mapping[str, Any],
    adapter: Mapping[str, Any] | None = None,
    platforms: tuple[str, ...] = ("darwin", "linux"),
    arch: str | None = None,
    fixture: str = "fake_acp",
    result: str = "passed",
    flows: frozenset[str] = frozenset({"map", "write", "grade"}),
) -> tuple[Any, ...]:
    """Construct HostQualification records for test fixtures when supported by acp_driver."""
    from groundly.web import acp_driver

    qual_cls = getattr(acp_driver, "HostQualification", None)
    if qual_cls is None:
        return ()
    cli_qual = _binary_qual(host_cli)
    adapter_qual = _binary_qual(adapter) if adapter is not None else None
    target_arch = arch or platform.machine()
    fingerprint = profile.config_fingerprint() if hasattr(profile, "config_fingerprint") else ""
    return tuple(
        qual_cls(
            profile_id=profile.id,
            platform=plat,
            arch=target_arch,
            host_cli=cli_qual,
            adapter=adapter_qual,
            flows=flows,
            fixture=fixture,
            result=result,
            config_fingerprint=fingerprint,
        )
        for plat in platforms
    )


def qualify_profile(
    profile: Any,
    *,
    host_cli: Mapping[str, Any],
    adapter: Mapping[str, Any] | None = None,
    platforms: tuple[str, ...] = ("darwin", "linux"),
    arch: str | None = None,
    fixture: str = "fake_acp",
    result: str = "passed",
    flows: frozenset[str] = frozenset({"map", "write", "grade"}),
) -> Any:
    """Return a copy of profile carrying explicit test qualification records."""
    records = build_qualification(
        profile,
        host_cli=host_cli,
        adapter=adapter,
        platforms=platforms,
        arch=arch,
        fixture=fixture,
        result=result,
        flows=flows,
    )
    if not records or not dataclasses.is_dataclass(profile):
        return profile
    existing = getattr(profile, "qualifications", ())
    return dataclasses.replace(profile, qualifications=(*existing, *records))


def baseline_profiles() -> tuple[Any, ...]:
    """Return the active ordered ACP profile tuple across pre/post Task 2 layouts."""
    from groundly.web import acp_driver

    profiles = getattr(acp_driver, "ACP_PROFILES", None)
    if profiles is not None:
        return tuple(profiles)
    return tuple(acp_driver.PROFILES.values())


def apply_test_profiles(monkeypatch: Any, profiles: Sequence[Any]) -> None:
    """Update acp_driver registry and run_providers.DRIVERS consistently for a test fixture."""
    from types import MappingProxyType

    from groundly.web import acp_driver, run_providers

    ordered = tuple(profiles)
    if hasattr(acp_driver, "ACP_PROFILES"):
        monkeypatch.setattr(acp_driver, "ACP_PROFILES", ordered)
    index_fn = getattr(acp_driver, "index_profiles", None)
    if index_fn is not None:
        monkeypatch.setattr(acp_driver, "PROFILES", MappingProxyType(index_fn(ordered)))
    else:
        monkeypatch.setattr(acp_driver, "PROFILES", {p.id: p for p in ordered})
    build_fn = getattr(run_providers, "build_drivers", None)
    if build_fn is not None:
        monkeypatch.setattr(run_providers, "DRIVERS", build_fn(ordered))
    else:
        monkeypatch.setattr(
            run_providers, "DRIVERS", tuple(acp_driver.AcpDriver(p) for p in ordered)
        )


if __name__ == "__main__":
    main()
