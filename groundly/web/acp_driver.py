"""ACP AgentDriver implementation across Claude Code, Codex, and Antigravity in audit mode."""

import asyncio
import contextlib
import json
import logging
import os
import queue
import shutil
import signal
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Coroutine, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import IO, Any, Literal

import acp
from acp import schema

from groundly.core.paths import groundly_home
from groundly.web.driver import (
    AuditViolation,
    DeltaBlockStart,
    DeltaChunk,
    ReadyEvent,
    RunDone,
    RunError,
    RunEvent,
    RunSpec,
    ToolEnd,
    ToolStart,
)
from groundly.web.schemas import ModelInfo, ProviderId, ProviderInfo

logger = logging.getLogger(__name__)

MAX_SUMMARY_CHARS = 2000
DISCOVER_TIMEOUT_S = 20.0
HANDSHAKE_TIMEOUT_S = 30.0
CANCEL_GRACE_S = 2.0
TERM_GRACE_S = 5.0
_PGROUP_TERM_GRACE_S = 2.0
_SUBPROCESS_LINE_LIMIT = 10_000_000
_PAGE_SERVER_NAME = "groundly_page"
_SERVER_PREFIXES = (
    f"mcp__{_PAGE_SERVER_NAME}__",
    f"mcp_{_PAGE_SERVER_NAME}_",
    f"{_PAGE_SERVER_NAME}__",
    f"{_PAGE_SERVER_NAME}:",
    f"{_PAGE_SERVER_NAME}/",
    f"{_PAGE_SERVER_NAME}.",
)

try:
    _GROUNDLY_VERSION = version("groundly")
except PackageNotFoundError:  # pragma: no cover - editable fallback
    _GROUNDLY_VERSION = "0.0.0"


@dataclass(frozen=True)
class AcpProfile:
    """Provider-specific binary lookup, hardening flags, and skill injection rules."""

    id: ProviderId
    label: str
    cli_name: str
    adapter_bin: str | None
    adapter_package: str | None
    cli_args: tuple[str, ...]
    target_mode: str | None
    skill_delivery: Literal["system_prompt", "prompt_prefix", "antigravity_meta"]
    session_meta: dict[str, Any] = field(default_factory=dict)
    default_model_config_id: str = "model"
    default_effort_config_id: str = "thought_level"


PROFILES: dict[ProviderId, AcpProfile] = {
    "claude": AcpProfile(
        id="claude",
        label="Claude Code",
        cli_name="claude",
        adapter_bin="claude-agent-acp",
        adapter_package="@agentclientprotocol/claude-agent-acp",
        cli_args=(),
        target_mode="default",
        skill_delivery="system_prompt",
        session_meta={
            "claudeCode": {
                "options": {
                    "settingSources": [],
                    "tools": [],
                    "strictMcpConfig": True,
                    "persistSession": False,
                    "permissionMode": "default",
                }
            }
        },
        default_effort_config_id="effort",
    ),
    "codex": AcpProfile(
        id="codex",
        label="Codex",
        cli_name="codex",
        adapter_bin="codex-acp",
        adapter_package="@agentclientprotocol/codex-acp",
        cli_args=(),
        target_mode="read-only",
        skill_delivery="prompt_prefix",
        default_effort_config_id="reasoning_effort",
    ),
    "agy": AcpProfile(
        id="agy",
        label="Antigravity",
        cli_name="agy",
        adapter_bin=None,
        adapter_package=None,
        cli_args=("acp", "--include-default-customizations=false", "--sandbox"),
        target_mode="default",
        skill_delivery="antigravity_meta",
        default_effort_config_id="thought_level",
    ),
}


@dataclass(frozen=True)
class _CachedCatalog:
    info: ProviderInfo
    model_config_id: str | None
    effort_config_id: str | None


_StatIdentity = tuple[int, int, int, int]
_CacheKey = tuple[ProviderId, str, _StatIdentity, str, _StatIdentity]
_CACHE_LOCK = threading.Lock()
_DISCOVERY_CACHE: dict[_CacheKey, _CachedCatalog] = {}


def _stat_identity(path: str) -> _StatIdentity:
    st = Path(path).stat()
    return (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)


def _resolve_launch(profile: AcpProfile, path_env: str) -> tuple[str, list[str], str]:
    if sys.platform not in {"darwin", "linux"}:
        raise RunError("unsupported_platform", "page runs need macOS or Linux", 503)
    cli = shutil.which(profile.cli_name, path=path_env)
    if cli is None:
        raise RunError("no_host", f"{profile.label} CLI ({profile.cli_name}) is not on PATH", 503)
    cli_path = str(Path(cli).absolute())
    if profile.adapter_bin is not None:
        direct = shutil.which(profile.adapter_bin, path=path_env)
        if direct is not None:
            exe = str(Path(direct).absolute())
            return cli_path, [exe, *profile.cli_args], exe
        npx = shutil.which("npx", path=path_env)
        if npx is None or profile.adapter_package is None:
            raise RunError(
                "no_host",
                f"{profile.label} requires {profile.adapter_bin} or npx on PATH",
                503,
            )
        exe = str(Path(npx).absolute())
        argv = [
            exe,
            "-y",
            f"--package={profile.adapter_package}",
            "--",
            profile.adapter_bin,
            *profile.cli_args,
        ]
        return cli_path, argv, exe
    return cli_path, [cli_path, *profile.cli_args], cli_path


def _flatten_select_options(options: Sequence[Any]) -> list[schema.SessionConfigSelectOption]:
    flat: list[schema.SessionConfigSelectOption] = []
    for item in options:
        if isinstance(item, schema.SessionConfigSelectGroup):
            flat.extend(item.options)
        elif isinstance(item, schema.SessionConfigSelectOption):
            flat.append(item)
    return flat


def _extract_config_ids(
    config_options: Sequence[Any] | None,
) -> tuple[str | None, str | None]:
    model_id: str | None = None
    effort_id: str | None = None
    for opt in config_options or ():
        if not isinstance(opt, schema.SessionConfigOptionSelect):
            continue
        if opt.category == "model" and model_id is None:
            model_id = opt.id
        elif opt.category == "thought_level" and effort_id is None:
            effort_id = opt.id
    return model_id, effort_id


def _parse_catalog(
    profile: AcpProfile,
    config_options: Sequence[Any] | None,
) -> _CachedCatalog:
    model_config_id: str | None = None
    effort_config_id: str | None = None
    raw_models: list[schema.SessionConfigSelectOption] = []
    model_current: str | None = None
    efforts: list[str] = []

    for opt in config_options or ():
        if not isinstance(opt, schema.SessionConfigOptionSelect):
            continue
        if opt.category == "model":
            model_config_id = opt.id
            raw_models = _flatten_select_options(opt.options)
            model_current = opt.current_value
        elif opt.category == "thought_level":
            effort_config_id = opt.id
            efforts = [item.value for item in _flatten_select_options(opt.options)]

    models: list[ModelInfo] | None = None
    default_model: str | None = None
    if model_config_id is not None:
        models = [
            ModelInfo(id=item.value, label=item.name, efforts=list(efforts)) for item in raw_models
        ]
        if model_current is not None and any(m.id == model_current for m in models):
            default_model = model_current

    return _CachedCatalog(
        info=ProviderInfo(
            id=profile.id,
            label=profile.label,
            models=models,
            default_model=default_model,
        ),
        model_config_id=model_config_id,
        effort_config_id=effort_config_id,
    )


def _client_capabilities() -> schema.ClientCapabilities:
    return schema.ClientCapabilities(
        fs=schema.FileSystemCapabilities(read_text_file=False, write_text_file=False),
        terminal=False,
    )


def _kill_process_group(pgid: int, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, sig)


def _pgroup_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


async def _wait_pgroup_exit(pgid: int, grace_s: float) -> None:
    deadline = time.monotonic() + max(0.0, grace_s)
    while _pgroup_alive(pgid):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            _kill_process_group(pgid, signal.SIGKILL)
            kill_deadline = time.monotonic() + 1.0
            while _pgroup_alive(pgid) and time.monotonic() < kill_deadline:
                await asyncio.sleep(0.01)
            return
        await asyncio.sleep(min(0.02, remaining))


async def _terminate_proc(
    proc: asyncio.subprocess.Process,
    conn: Any | None,
    *,
    term_grace_s: float = TERM_GRACE_S,
) -> int | None:
    if conn is not None:
        with contextlib.suppress(Exception):
            await conn.close()
    if proc.stdin is not None:
        with contextlib.suppress(Exception):
            proc.stdin.close()
    pgroup_grace = min(term_grace_s, _PGROUP_TERM_GRACE_S)
    if proc.returncode is not None:
        _kill_process_group(proc.pid, signal.SIGTERM)
        await _wait_pgroup_exit(proc.pid, pgroup_grace)
        return proc.returncode
    try:
        code = await asyncio.wait_for(proc.wait(), timeout=1.0)
        _kill_process_group(proc.pid, signal.SIGTERM)
        await _wait_pgroup_exit(proc.pid, pgroup_grace)
        return code
    except TimeoutError:
        pass
    _kill_process_group(proc.pid, signal.SIGTERM)
    sigterm_at = time.monotonic()
    try:
        code = await asyncio.wait_for(proc.wait(), timeout=term_grace_s)
        await _wait_pgroup_exit(proc.pid, pgroup_grace - (time.monotonic() - sigterm_at))
        return code
    except TimeoutError:
        _kill_process_group(proc.pid, signal.SIGKILL)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        await _wait_pgroup_exit(proc.pid, 0.0)
    return proc.returncode


class _ProbeClient:
    """Minimal ACP client used only for capability discovery."""

    def on_connect(self, conn: acp.Agent) -> None:
        return None

    async def request_permission(
        self,
        session_id: str,
        tool_call: schema.ToolCallUpdate,
        options: list[schema.PermissionOption],
        **kwargs: Any,
    ) -> schema.RequestPermissionResponse:
        return schema.RequestPermissionResponse(outcome=schema.DeniedOutcome())

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        return None

    async def auth_status_update(
        self, state: str, accounts: list[Any] | None = None, **kwargs: Any
    ) -> None:
        return None

    async def read_text_file(
        self,
        session_id: str,
        path: str,
        line: int | None = None,
        limit: int | None = None,
        **kwargs: Any,
    ) -> schema.ReadTextFileResponse:
        raise RuntimeError("read_text_file is disabled during discovery")

    async def write_text_file(
        self, session_id: str, path: str, content: str, **kwargs: Any
    ) -> schema.WriteTextFileResponse | None:
        raise RuntimeError("write_text_file is disabled during discovery")

    async def create_terminal(
        self,
        session_id: str,
        command: str,
        args: list[str] | None = None,
        env: list[schema.EnvVariable] | None = None,
        cwd: str | None = None,
        output_byte_limit: int | None = None,
        **kwargs: Any,
    ) -> schema.CreateTerminalResponse:
        raise RuntimeError("create_terminal is disabled during discovery")

    async def terminal_output(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> schema.TerminalOutputResponse:
        raise RuntimeError("terminal_output is disabled during discovery")

    async def release_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> schema.ReleaseTerminalResponse | None:
        raise RuntimeError("release_terminal is disabled during discovery")

    async def wait_for_terminal_exit(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> schema.WaitForTerminalExitResponse:
        raise RuntimeError("wait_for_terminal_exit is disabled during discovery")

    async def kill_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> schema.KillTerminalResponse | None:
        raise RuntimeError("kill_terminal is disabled during discovery")

    async def mcp_message(
        self,
        server_id: str,
        request_id: str,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
        tool_call_id: str | None = None,
        **kwargs: Any,
    ) -> schema.MessageMcpResponse:
        raise RuntimeError("mcp_message is unsupported")

    async def create_elicitation(
        self, message: str, mode: schema.ElicitationMode, **kwargs: Any
    ) -> schema.CreateElicitationResponse:
        raise RuntimeError("create_elicitation is disabled during discovery")

    async def complete_elicitation(self, elicitation_id: str, **kwargs: Any) -> None:
        return None

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        raise acp.RequestError.method_not_found(f"_{method}")

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        return None


async def _probe_catalog(profile: AcpProfile, argv: list[str], path_env: str) -> _CachedCatalog:
    with tempfile.TemporaryDirectory(prefix="groundly-acp-probe-") as tmp_dir:
        proc: asyncio.subprocess.Process | None = None
        conn: Any | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=tmp_dir,
                env={**os.environ, "PATH": path_env},
                start_new_session=True,
                limit=_SUBPROCESS_LINE_LIMIT,
            )
            assert proc.stdin is not None and proc.stdout is not None
            conn = acp.connect_to_agent(
                _ProbeClient(),
                proc.stdin,
                proc.stdout,
                use_unstable_protocol=True,
            )

            async def _handshake() -> schema.NewSessionResponse:
                await conn.initialize(
                    protocol_version=acp.PROTOCOL_VERSION,
                    client_capabilities=_client_capabilities(),
                    client_info=schema.Implementation(name="groundly", version=_GROUNDLY_VERSION),
                )
                return await conn.new_session(cwd=tmp_dir, mcp_servers=[])

            session_resp = await asyncio.wait_for(_handshake(), timeout=DISCOVER_TIMEOUT_S)
            return _parse_catalog(profile, session_resp.config_options)
        finally:
            if proc is not None:
                await _terminate_proc(proc, conn, term_grace_s=1.0)


def _strip_groundly_prefix(candidate: str) -> str | None:
    text = candidate.strip()
    if text.startswith("Tool: "):
        text = text.removeprefix("Tool: ").strip()
    for prefix in _SERVER_PREFIXES:
        if text.startswith(prefix):
            return text.removeprefix(prefix).strip()
    if text.startswith(f"{_PAGE_SERVER_NAME}: "):
        return text.removeprefix(f"{_PAGE_SERVER_NAME}: ").strip()
    return None


def _parse_tool_call(
    tool_call: Any,
    allowed_tools: frozenset[str],
    existing: tuple[str | None, str] | None = None,
    *,
    allow_raw_input: bool = True,
) -> tuple[str | None, str]:
    name = getattr(tool_call, "name", None)
    title = getattr(tool_call, "title", None)
    meta = getattr(tool_call, "field_meta", None)
    raw_input = getattr(tool_call, "raw_input", None)

    candidates: list[str] = []
    for value in (name, title):
        if isinstance(value, str) and value.strip():
            candidates.append(value.strip())
    if isinstance(meta, dict):
        for key in ("toolName", "tool_name", "name"):
            val = meta.get(key)
            if isinstance(val, str) and val.strip():
                candidates.append(val.strip())
        claude_meta = meta.get("claudeCode")
        if (
            isinstance(claude_meta, dict)
            and isinstance(claude_meta.get("toolName"), str)
            and (stripped := claude_meta["toolName"].strip())
        ):
            candidates.append(stripped)
        if meta.get("server") == _PAGE_SERVER_NAME and isinstance(meta.get("tool"), str):
            candidates.append(f"{_PAGE_SERVER_NAME}:{meta['tool'].strip()}")
    if (
        allow_raw_input
        and not candidates
        and isinstance(raw_input, dict)
        and raw_input.get("server") == _PAGE_SERVER_NAME
    ):
        tool_val = raw_input.get("tool") or raw_input.get("name")
        if isinstance(tool_val, str) and tool_val.strip():
            candidates.append(f"{_PAGE_SERVER_NAME}:{tool_val.strip()}")

    for candidate in candidates:
        bare = _strip_groundly_prefix(candidate)
        if bare is not None and bare in allowed_tools:
            return bare, bare

    if existing is not None and (existing[0] is not None or not candidates):
        return existing
    display = candidates[0] if candidates else (existing[1] if existing else "unknown_tool")
    return None, display


def _parse_raw_output(raw_output: Any) -> tuple[dict[str, Any] | None, bool | None]:
    if raw_output is None:
        return None, None
    is_error: bool | None = None
    candidate = raw_output
    if isinstance(candidate, dict):
        if isinstance(candidate.get("isError"), bool):
            is_error = candidate["isError"]
        elif isinstance(candidate.get("is_error"), bool):
            is_error = candidate["is_error"]
        sc = candidate.get("structuredContent")
        if isinstance(sc, dict):
            result = sc.get("result")
            return (result if isinstance(result, dict) else sc), is_error
        if isinstance(candidate.get("content"), list):
            candidate = candidate["content"]
        else:
            return candidate, is_error
    if isinstance(candidate, list):
        texts = [
            item["text"]
            for item in candidate
            if isinstance(item, dict)
            and item.get("type") == "text"
            and isinstance(item.get("text"), str)
        ]
        if not texts:
            return None, is_error
        candidate = "".join(texts)
    if isinstance(candidate, str):
        try:
            parsed = json.loads(candidate)
        except ValueError:
            return None, is_error
        if isinstance(parsed, dict):
            return parsed, is_error
        return {"result": parsed}, is_error
    return None, is_error


def _extract_text(content: Any) -> str:
    if isinstance(content, schema.TextContentBlock):
        return content.text
    return ""


def _is_guardian_bookkeeping(update: Any) -> bool:
    tool_call_id = getattr(update, "tool_call_id", "")
    if isinstance(tool_call_id, str) and tool_call_id.startswith("guardian_assessment:"):
        return True
    return (
        getattr(update, "kind", None) == "think"
        and getattr(update, "title", None) == "Guardian Review"
    )


def _format_request_error(exc: acp.RequestError, stderr_tail: str) -> str:
    parts = [str(exc)]
    if isinstance(exc.data, dict):
        hint = exc.data.get("hint") or exc.data.get("detail") or exc.data.get("message")
        if isinstance(hint, str) and hint.strip():
            parts.append(hint.strip())
    elif isinstance(exc.data, str) and exc.data.strip():
        parts.append(exc.data.strip())
    msg = " — ".join(parts)
    if stderr_tail:
        msg = f"{msg}: {stderr_tail}"
    return msg


def _supports_antigravity_system_prompt(init_resp: schema.InitializeResponse) -> bool:
    caps = init_resp.agent_capabilities
    if caps is None or not isinstance(caps.field_meta, dict):
        return False
    ag = caps.field_meta.get("antigravity")
    return isinstance(ag, dict) and ag.get("systemPrompt") is not None


def _build_mcp_server(spec: RunSpec) -> schema.McpServerStdio:
    env_map = {k: v for k, v in os.environ.items() if k.startswith(("HF_", "GROUNDLY_"))}
    env_map["GROUNDLY_HOME"] = str(groundly_home().resolve())
    return schema.McpServerStdio(
        name=_PAGE_SERVER_NAME,
        command=sys.executable,
        args=[
            "-P",
            "-m",
            "groundly",
            "mcp",
            "--page-flow",
            spec.kind,
            "--page-subject",
            spec.subject,
            "--page-outcome-file",
            str(spec.outcome_file),
        ],
        env=[schema.EnvVariable(name=k, value=v) for k, v in sorted(env_map.items())],
    )


@dataclass
class _CallState:
    groundly_name: str | None
    display_name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    started: bool = False
    ended: bool = False
    unasked_flagged: bool = False


class _AcpClient:
    """ACP Client implementation enforcing audit mode and translating updates into RunEvents."""

    def __init__(self, spec: RunSpec, emit: Callable[[RunEvent], None]) -> None:
        self._spec = spec
        self._emit = emit
        self._channel: Literal["thinking", "text"] | None = None
        self._summary = ""
        self._calls: dict[str, _CallState] = {}
        self._consumed_outcome_lines: set[int] = set()

    def summary(self) -> str | None:
        return self._summary or None

    def on_connect(self, conn: acp.Agent) -> None:
        return None

    def _read_outcome_fallback(
        self, tool_name: str, status: str | None
    ) -> tuple[bool, dict[str, Any] | None, bool]:
        default_err = status == "failed"
        try:
            lines = self._spec.outcome_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            return False, None, default_err
        for idx, raw_line in enumerate(lines):
            if idx in self._consumed_outcome_lines:
                continue
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                row = json.loads(stripped)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("tool") != tool_name:
                continue
            self._consumed_outcome_lines.add(idx)
            is_err = bool(row.get("is_error", default_err))
            result = row.get("result")
            if isinstance(result, dict):
                return True, result, is_err
            if result is not None:
                return True, {"result": result}, is_err
            return True, None, is_err
        return False, None, default_err

    def _resolve_tool_output(
        self, tool_name: str, raw_output: Any, status: str | None
    ) -> tuple[dict[str, Any] | None, bool]:
        parsed, parsed_err = _parse_raw_output(raw_output)
        # Always advance outcome_file cursor in lockstep with completed Groundly calls.
        found, fb_output, fb_err = self._read_outcome_fallback(tool_name, status)
        if parsed is not None:
            is_err = parsed_err if parsed_err is not None else (status == "failed")
            return parsed, is_err
        if found:
            return fb_output, fb_err or bool(parsed_err)
        return None, bool(parsed_err) or (status == "failed")

    async def request_permission(
        self,
        session_id: str,
        tool_call: schema.ToolCallUpdate,
        options: list[schema.PermissionOption],
        **kwargs: Any,
    ) -> schema.RequestPermissionResponse:
        groundly_name, display_name = _parse_tool_call(
            tool_call, self._spec.allowed_tools, allow_raw_input=False
        )
        if groundly_name is not None:
            allow = next((o for o in options if o.kind == "allow_once"), None)
            if allow is not None:
                return schema.RequestPermissionResponse(
                    outcome=schema.AllowedOutcome(option_id=allow.option_id)
                )
            allow_any = next((o for o in options if o.kind == "allow_always"), None)
            if allow_any is not None:
                return schema.RequestPermissionResponse(
                    outcome=schema.AllowedOutcome(option_id=allow_any.option_id)
                )
            logger.warning(
                "ACP agent offered no allow option for Groundly tool %r; cancelling request",
                display_name,
            )
            return schema.RequestPermissionResponse(outcome=schema.DeniedOutcome())

        logger.warning("Audit mode denied permission for non-Groundly tool %r", display_name)
        self._emit(AuditViolation(tool=display_name, action="denied"))
        reject = next(
            (o for o in options if o.kind in ("reject_once", "reject_always")),
            None,
        )
        if reject is not None:
            return schema.RequestPermissionResponse(
                outcome=schema.AllowedOutcome(option_id=reject.option_id)
            )
        return schema.RequestPermissionResponse(outcome=schema.DeniedOutcome())

    def _handle_chunk(self, channel: Literal["thinking", "text"], text: str) -> None:
        if not text:
            return
        if self._channel != channel:
            self._channel = channel
            self._emit(DeltaBlockStart(channel))
        self._emit(DeltaChunk(channel, text))
        if channel == "text":
            self._summary = (self._summary + text)[-MAX_SUMMARY_CHARS:]

    def _handle_tool_update(self, update: schema.ToolCallStart | schema.ToolCallProgress) -> None:
        if _is_guardian_bookkeeping(update):
            return
        call_id = update.tool_call_id
        prev = self._calls.get(call_id)
        existing_names = (prev.groundly_name, prev.display_name) if prev else None
        groundly_name, display_name = _parse_tool_call(
            update, self._spec.allowed_tools, existing=existing_names
        )
        state = prev or _CallState(groundly_name=groundly_name, display_name=display_name)
        state.groundly_name = groundly_name
        state.display_name = display_name
        if isinstance(update.raw_input, dict) and update.raw_input:
            state.arguments = update.raw_input
        self._calls[call_id] = state

        status = update.status or ("pending" if isinstance(update, schema.ToolCallStart) else None)
        if state.groundly_name is not None:
            if not state.started and status in ("pending", "in_progress", "completed", "failed"):
                state.started = True
                self._channel = None
                self._emit(ToolStart(call_id, state.groundly_name, state.arguments))
            if not state.ended and status in ("completed", "failed"):
                state.ended = True
                output, is_err = self._resolve_tool_output(
                    state.groundly_name, update.raw_output, status
                )
                self._emit(ToolEnd(call_id, state.groundly_name, output, is_err))
            return

        if not state.unasked_flagged and status in ("in_progress", "completed"):
            state.unasked_flagged = True
            logger.warning("Audit mode observed unasked non-Groundly tool %r", state.display_name)
            self._emit(AuditViolation(tool=state.display_name, action="ran_unasked"))

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        if isinstance(update, schema.AgentThoughtChunk):
            self._handle_chunk("thinking", _extract_text(update.content))
        elif isinstance(update, schema.AgentMessageChunk):
            self._handle_chunk("text", _extract_text(update.content))
        elif isinstance(update, (schema.ToolCallStart, schema.ToolCallProgress)):
            self._handle_tool_update(update)

    async def auth_status_update(
        self, state: str, accounts: list[Any] | None = None, **kwargs: Any
    ) -> None:
        return None

    async def read_text_file(
        self,
        session_id: str,
        path: str,
        line: int | None = None,
        limit: int | None = None,
        **kwargs: Any,
    ) -> schema.ReadTextFileResponse:
        raise RuntimeError("read_text_file is disabled for Groundly page runs")

    async def write_text_file(
        self, session_id: str, path: str, content: str, **kwargs: Any
    ) -> schema.WriteTextFileResponse | None:
        raise RuntimeError("write_text_file is disabled for Groundly page runs")

    async def create_terminal(
        self,
        session_id: str,
        command: str,
        args: list[str] | None = None,
        env: list[schema.EnvVariable] | None = None,
        cwd: str | None = None,
        output_byte_limit: int | None = None,
        **kwargs: Any,
    ) -> schema.CreateTerminalResponse:
        raise RuntimeError("create_terminal is disabled for Groundly page runs")

    async def terminal_output(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> schema.TerminalOutputResponse:
        raise RuntimeError("terminal_output is disabled for Groundly page runs")

    async def release_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> schema.ReleaseTerminalResponse | None:
        raise RuntimeError("release_terminal is disabled for Groundly page runs")

    async def wait_for_terminal_exit(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> schema.WaitForTerminalExitResponse:
        raise RuntimeError("wait_for_terminal_exit is disabled for Groundly page runs")

    async def kill_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> schema.KillTerminalResponse | None:
        raise RuntimeError("kill_terminal is disabled for Groundly page runs")

    async def mcp_message(
        self,
        server_id: str,
        request_id: str,
        method: str,
        params: dict[str, Any] | None = None,
        session_id: str | None = None,
        tool_call_id: str | None = None,
        **kwargs: Any,
    ) -> schema.MessageMcpResponse:
        raise RuntimeError("mcp_message is unsupported for Groundly page runs")

    async def create_elicitation(
        self, message: str, mode: schema.ElicitationMode, **kwargs: Any
    ) -> schema.CreateElicitationResponse:
        raise RuntimeError("create_elicitation is disabled for Groundly page runs")

    async def complete_elicitation(self, elicitation_id: str, **kwargs: Any) -> None:
        return None

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        raise acp.RequestError.method_not_found(f"_{method}")

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        return None


class AcpRunHandle:
    """Live RunHandle bridging a worker thread + asyncio ACP connection to Runner's iterator."""

    def __init__(
        self,
        profile: AcpProfile,
        spec: RunSpec,
        argv: list[str],
        discovered_ids: tuple[str | None, str | None],
    ) -> None:
        self._profile = profile
        self._spec = spec
        self._argv = argv
        self._discovered_ids = discovered_ids
        self._events: queue.Queue[RunEvent | BaseException | None] = queue.Queue()
        self._lock = threading.Lock()
        self._stop_lock = threading.Lock()
        self._stop_requested = False
        self._teardown_started = False
        self._teardown_done = threading.Event()
        self._proc_exited = threading.Event()
        self._done = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._conn: Any | None = None
        self._session_id: str | None = None
        self._exit_code: int | None = None
        self._stderr_file: IO[bytes] | None = None
        self._stderr_lock = threading.Lock()
        self._stderr_cache = ""
        self._thread = threading.Thread(
            target=self._run_worker,
            name=f"acp-{profile.id}",
            daemon=True,
        )
        self._thread.start()

    def _emit(self, event: RunEvent) -> None:
        self._events.put(event)

    def _read_stderr_file_locked(self) -> str:
        if self._stderr_file is None:
            return self._stderr_cache
        try:
            self._stderr_file.seek(0)
            data = self._stderr_file.read()
            self._stderr_cache = data.decode(errors="replace")
        except (OSError, ValueError):
            pass
        return self._stderr_cache

    def _prepare_session_payload(
        self, init_resp: schema.InitializeResponse, skill_text: str
    ) -> tuple[schema.SystemPrompt | None, dict[str, Any], str]:
        meta = dict(self._profile.session_meta)
        if self._profile.skill_delivery == "system_prompt":
            sys_prompt = schema.SystemPrompt(
                mode="append",
                content=[schema.TextContentBlock(text=skill_text)],
            )
            return sys_prompt, meta, self._spec.prompt
        if (
            self._profile.skill_delivery == "antigravity_meta"
            and _supports_antigravity_system_prompt(init_resp)
        ):
            meta["antigravity"] = {"systemPrompt": {"append": skill_text}}
            return None, meta, self._spec.prompt
        return None, meta, f"{skill_text}\n\n{self._spec.prompt}"

    async def _run_async(self) -> None:
        loop = asyncio.get_running_loop()
        with self._lock:
            self._loop = loop
        with tempfile.TemporaryFile() as stderr_file:
            with self._stderr_lock:
                self._stderr_file = stderr_file

            proc: asyncio.subprocess.Process | None = None
            conn: Any | None = None
            client = _AcpClient(self._spec, self._emit)
            try:
                proc = await asyncio.create_subprocess_exec(
                    *self._argv,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=stderr_file.fileno(),
                    cwd=str(self._spec.cwd),
                    env={**os.environ, "PATH": self._spec.path_env},
                    start_new_session=True,
                    limit=_SUBPROCESS_LINE_LIMIT,
                )
                with self._lock:
                    self._proc = proc
                if self._stop_requested:
                    return
                assert proc.stdin is not None and proc.stdout is not None
                conn = acp.connect_to_agent(
                    client,
                    proc.stdin,
                    proc.stdout,
                    use_unstable_protocol=True,
                )
                with self._lock:
                    self._conn = conn

                init_resp = await asyncio.wait_for(
                    conn.initialize(
                        protocol_version=acp.PROTOCOL_VERSION,
                        client_capabilities=_client_capabilities(),
                        client_info=schema.Implementation(
                            name="groundly", version=_GROUNDLY_VERSION
                        ),
                    ),
                    timeout=HANDSHAKE_TIMEOUT_S,
                )
                skill_text = Path(self._spec.skill_path).read_text(encoding="utf-8")
                system_prompt, session_meta, prompt_text = self._prepare_session_payload(
                    init_resp, skill_text
                )
                session_resp = await asyncio.wait_for(
                    conn.new_session(
                        cwd=str(self._spec.cwd),
                        mcp_servers=[_build_mcp_server(self._spec)],
                        system_prompt=system_prompt,
                        **session_meta,
                    ),
                    timeout=HANDSHAKE_TIMEOUT_S,
                )
                session_id = session_resp.session_id
                with self._lock:
                    self._session_id = session_id

                if self._profile.target_mode and session_resp.modes is not None:
                    available = {m.id for m in session_resp.modes.available_modes}
                    if self._profile.target_mode in available:
                        await asyncio.wait_for(
                            conn.set_session_mode(
                                session_id=session_id,
                                mode_id=self._profile.target_mode,
                            ),
                            timeout=HANDSHAKE_TIMEOUT_S,
                        )

                model_cfg, effort_cfg = _extract_config_ids(session_resp.config_options)
                model_cfg = (
                    model_cfg or self._discovered_ids[0] or self._profile.default_model_config_id
                )
                effort_cfg = (
                    effort_cfg or self._discovered_ids[1] or self._profile.default_effort_config_id
                )
                if self._spec.selection.model is not None and model_cfg:
                    await asyncio.wait_for(
                        conn.set_config_option(
                            config_id=model_cfg,
                            session_id=session_id,
                            value=self._spec.selection.model,
                        ),
                        timeout=HANDSHAKE_TIMEOUT_S,
                    )
                if self._spec.selection.effort is not None and effort_cfg:
                    await asyncio.wait_for(
                        conn.set_config_option(
                            config_id=effort_cfg,
                            session_id=session_id,
                            value=self._spec.selection.effort,
                        ),
                        timeout=HANDSHAKE_TIMEOUT_S,
                    )

                if self._stop_requested:
                    return
                self._emit(ReadyEvent())
                prompt_resp = await conn.prompt(
                    session_id=session_id,
                    prompt=[schema.TextContentBlock(text=prompt_text)],
                )
                if self._stop_requested or prompt_resp.stop_reason == "cancelled":
                    return
                if prompt_resp.stop_reason == "refusal":
                    self._emit(
                        RunDone(
                            summary=None,
                            error=("host_error", f"{self._profile.label} refused the prompt"),
                        )
                    )
                    return
                self._emit(RunDone(summary=client.summary(), error=None))
            except acp.RequestError as exc:
                if not self._stop_requested:
                    detail = _format_request_error(exc, self.stderr_tail())
                    self._emit(RunDone(summary=None, error=("host_error", detail)))
            except TimeoutError:
                if not self._stop_requested:
                    tail = self.stderr_tail()
                    detail = f"{self._profile.label} timed out during ACP handshake"
                    if tail:
                        detail = f"{detail}: {tail}"
                    self._emit(RunDone(summary=None, error=("host_error", detail)))
            except (ConnectionError, EOFError, asyncio.IncompleteReadError):
                # Subprocess closed the pipe (likely crashed): let Runner report host_exit.
                return
            except Exception as exc:  # noqa: BLE001 - forward unexpected driver failures to Runner
                if not self._stop_requested:
                    if proc is not None and proc.returncode is not None:
                        return
                    self._events.put(exc)
            finally:
                if proc is not None:
                    code = await _terminate_proc(proc, conn)
                    self._exit_code = code
                self._proc_exited.set()
                with self._stderr_lock:
                    self._read_stderr_file_locked()
                    self._stderr_file = None
                with self._lock:
                    self._loop = None

    def _run_worker(self) -> None:
        try:
            asyncio.run(self._run_async())
        finally:
            self._proc_exited.set()
            self._done.set()
            self._events.put(None)

    def events(self) -> Iterator[RunEvent]:
        while True:
            item = self._events.get()
            if item is None:
                return
            if isinstance(item, BaseException):
                raise item
            yield item

    def stop(self) -> None:
        with self._stop_lock:
            self._stop_requested = True
            if self._teardown_started:
                already_running = True
            else:
                self._teardown_started = True
                already_running = False
        if already_running:
            self._teardown_done.wait(timeout=CANCEL_GRACE_S + TERM_GRACE_S + 2.0)
            return

        try:
            with self._lock:
                loop, conn, proc, session_id = (
                    self._loop,
                    self._conn,
                    self._proc,
                    self._session_id,
                )
            deadline = time.monotonic() + CANCEL_GRACE_S
            if loop is not None and conn is not None and session_id is not None:
                with contextlib.suppress(RuntimeError):
                    fut = asyncio.run_coroutine_threadsafe(conn.cancel(session_id), loop)
                    with contextlib.suppress(Exception):
                        fut.result(timeout=CANCEL_GRACE_S)
            remaining = max(0.0, deadline - time.monotonic())
            if not self._proc_exited.wait(timeout=remaining) and proc is not None:
                if loop is not None and proc.stdin is not None:
                    with contextlib.suppress(RuntimeError):
                        loop.call_soon_threadsafe(proc.stdin.close)
                _kill_process_group(proc.pid, signal.SIGTERM)
                if not self._proc_exited.wait(timeout=TERM_GRACE_S):
                    _kill_process_group(proc.pid, signal.SIGKILL)
                    self._proc_exited.wait(timeout=1.0)
            self._thread.join(timeout=2.0)
        finally:
            self._teardown_done.set()

    def alive(self) -> bool:
        return self._thread.is_alive() and not self._done.is_set()

    def wait(self) -> int | None:
        self._thread.join()
        return self._exit_code

    def stderr_tail(self, max_bytes: int = 500) -> str:
        with self._stderr_lock:
            text = self._read_stderr_file_locked()
        return text[-max_bytes:].strip()


def _run_coro_sync(coro_fn: Callable[[], Coroutine[Any, Any, _CachedCatalog]]) -> _CachedCatalog:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro_fn())
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(coro_fn())).result()


class AcpDriver:
    """AgentDriver driving an ACP-compatible CLI or adapter using an AcpProfile."""

    def __init__(self, profile: AcpProfile) -> None:
        self.profile = profile
        self.id: ProviderId = profile.id
        self.label: str = profile.label

    def _lookup_cached(self, path_env: str) -> tuple[list[str], _CachedCatalog | None]:
        cli_path, argv, launch_exe = _resolve_launch(self.profile, path_env)
        try:
            key: _CacheKey = (
                self.id,
                cli_path,
                _stat_identity(cli_path),
                launch_exe,
                _stat_identity(launch_exe),
            )
        except OSError as exc:
            raise RunError(
                "incompatible_host",
                f"this {self.label} executable could not be read",
                503,
            ) from exc
        with _CACHE_LOCK:
            return argv, _DISCOVERY_CACHE.get(key)

    def discover(self, path_env: str) -> ProviderInfo:
        cli_path, argv, launch_exe = _resolve_launch(self.profile, path_env)
        try:
            key: _CacheKey = (
                self.id,
                cli_path,
                _stat_identity(cli_path),
                launch_exe,
                _stat_identity(launch_exe),
            )
        except OSError as exc:
            raise RunError(
                "incompatible_host",
                f"this {self.label} executable could not be read",
                503,
            ) from exc
        with _CACHE_LOCK:
            cached = _DISCOVERY_CACHE.get(key)
        if cached is not None:
            return cached.info

        try:
            catalog = _run_coro_sync(lambda: _probe_catalog(self.profile, argv, path_env))
        except Exception as exc:
            raise RunError(
                "incompatible_host",
                f"this {self.label} executable does not support isolated ACP runs: {exc}",
                503,
            ) from exc

        with _CACHE_LOCK:
            _DISCOVERY_CACHE[key] = catalog
        return catalog.info

    def launch(self, spec: RunSpec) -> AcpRunHandle:
        argv, cached = self._lookup_cached(spec.path_env)
        discovered_ids = (
            (cached.model_config_id, cached.effort_config_id)
            if cached is not None
            else (None, None)
        )
        return AcpRunHandle(self.profile, spec, argv, discovered_ids)
