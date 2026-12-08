"""Shared fake-ACP fixtures and polling helpers for Groundly web tests."""

import json
import os
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.web import fake_acp as fake_acp_helpers

_TESTS_WEB_DIR = Path(__file__).resolve().parent
_AGENT_BINS = ("claude", "claude-agent-acp", "codex", "codex-acp", "agy", "npx")

_SHIM_TEMPLATE = """#!{python}
import asyncio
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

sys.path.insert(0, {tests_web_dir!r})
import acp  # noqa: E402
from acp import schema  # noqa: E402
import fake_acp  # noqa: E402


def _resolved_cfg() -> dict:
    base = fake_acp._load_config()
    by_provider = base.get("by_provider")
    if not isinstance(by_provider, dict):
        return base
    name = Path(sys.argv[0]).name
    provider = {{
        "claude": "claude",
        "claude-agent-acp": "claude",
        "codex": "codex",
        "codex-acp": "codex",
        "agy": "agy",
    }}.get(name)
    if provider and isinstance(by_provider.get(provider), dict):
        merged = {{**by_provider[provider], **{{k: v for k, v in base.items() if k != "by_provider"}}}}
        return merged
    return base


class ScriptedAcpAgent(fake_acp.FakeAcpAgent):
    def __init__(self, cfg: dict) -> None:
        super().__init__(cfg)
        self.is_run = False

    async def new_session(
        self,
        cwd: str,
        additional_directories=None,
        mcp_servers=None,
        system_prompt=None,
        config_options=None,
        **kwargs,
    ):
        resp = await super().new_session(
            cwd,
            additional_directories=additional_directories,
            mcp_servers=mcp_servers,
            system_prompt=system_prompt,
            config_options=config_options,
            **kwargs,
        )
        if mcp_servers:
            self.is_run = True
            if pid_file := self._cfg.get("sleeper_file"):
                child = subprocess.Popen(
                    [sys.executable, "-c", "import time; time.sleep(60)"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                Path(pid_file).write_text(f"{{os.getpid()}} {{child.pid}}", encoding="utf-8")
            fake_acp._log(
                {{
                    "event": "run_start",
                    "pid": os.getpid(),
                    "argv": sys.argv,
                    "cwd": cwd,
                    "path": os.environ.get("PATH", ""),
                    "mcp_servers": self._mcp_servers,
                    "system_prompt": (
                        system_prompt.model_dump(by_alias=True, exclude_none=True)
                        if system_prompt
                        else None
                    ),
                    "meta": kwargs,
                }}
            )
        return resp

    async def set_session_mode(self, session_id: str, mode_id: str, **kwargs):
        resp = await super().set_session_mode(session_id, mode_id, **kwargs)
        if self.is_run:
            fake_acp._log({{"event": "run_mode", "pid": os.getpid(), "mode_id": mode_id}})
        return resp

    async def set_config_option(self, config_id: str, session_id: str, value, **kwargs):
        resp = await super().set_config_option(config_id, session_id, value, **kwargs)
        if self.is_run:
            fake_acp._log(
                {{"event": "run_config", "pid": os.getpid(), "config_id": config_id, "value": value}}
            )
        return resp

    async def _run_chunk(self, session_id: str, prompt, steps: list, *, first: bool, **kwargs):
        orig_cfg = self._cfg
        orig_log = fake_acp._log
        if not first:
            self._cfg = {{
                k: v
                for k, v in orig_cfg.items()
                if k not in ("auth_error", "send_auth_status_update")
            }}
            fake_acp._log = lambda _entry: None
        self._cfg = {{**self._cfg, "steps": steps}}
        try:
            return await super().prompt(session_id, prompt, **kwargs)
        finally:
            self._cfg = orig_cfg
            fake_acp._log = orig_log

    async def prompt(self, session_id: str, prompt, **kwargs):
        if (
            not self._mcp_servers
            and len(prompt) == 1
            and getattr(prompt[0], "text", "").strip() == "/usage"
            and not self._cfg.get("allow_usage_steps")
        ):
            return await super().prompt(session_id, prompt, **kwargs)
        if self.is_run:
            fake_acp._log(
                {{
                    "event": "run_prompt",
                    "pid": os.getpid(),
                    "prompt": "".join(getattr(b, "text", "") for b in prompt),
                }}
            )
        all_steps = list(self._cfg.get("steps", []))
        intercept_hang = not self._cfg.get("hang_cancel")
        if not any(
            s.get("type") == "wait" or (intercept_hang and s.get("type") == "hang")
            for s in all_steps
        ):
            return await super().prompt(session_id, prompt, **kwargs)

        chunks: list[tuple[list, dict | None]] = []
        buf: list = []
        for step in all_steps:
            kind = step.get("type")
            if kind == "wait" or (intercept_hang and kind == "hang"):
                chunks.append((buf, step))
                buf = []
            else:
                buf.append(step)
        chunks.append((buf, None))

        resp = schema.PromptResponse(stop_reason="end_turn")
        for idx, (chunk, ctrl) in enumerate(chunks):
            resp = await self._run_chunk(session_id, prompt, chunk, first=(idx == 0), **kwargs)
            if self._cancelled.is_set():
                return schema.PromptResponse(stop_reason="cancelled")
            if ctrl is not None and ctrl.get("type") == "wait":
                target = Path(ctrl["path"])
                deadline = time.monotonic() + 10.0
                while not target.exists() and time.monotonic() < deadline:
                    if self._cancelled.is_set():
                        return schema.PromptResponse(stop_reason="cancelled")
                    await asyncio.sleep(0.01)
            elif ctrl is not None and ctrl.get("type") == "hang":
                try:
                    await asyncio.wait_for(self._cancelled.wait(), timeout=60.0)
                except TimeoutError:
                    pass
                return schema.PromptResponse(stop_reason="cancelled")
        return resp


def main() -> None:
    cfg = _resolved_cfg()
    fake_acp._log({{"event": "launch", "argv": sys.argv, "cwd": os.getcwd(), "pid": os.getpid()}})
    if sys.argv[1:] == ["--version"] and cfg.get("version_stdout"):
        print(cfg["version_stdout"])
        sys.exit(0)
    if sys.argv[1:] == ["usage", "--json"]:
        if (usage_json := cfg.get("usage_json")) is not None:
            import json
            print(json.dumps(usage_json))
        sys.exit(0)
    if sys.argv[1:] == ["app-server"]:
        if (rate_limits := cfg.get("rate_limits_json")) is not None:
            import json
            init = json.loads(sys.stdin.readline())
            print(json.dumps({{"id": init["id"], "result": {{}}}}), flush=True)
            sys.stdin.readline()
            req = json.loads(sys.stdin.readline())
            print(json.dumps({{"id": req["id"], "result": rate_limits}}), flush=True)
        sys.exit(0)
    if stderr := cfg.get("stderr"):
        sys.stderr.write(stderr)
        sys.stderr.flush()
    if cfg.get("exit_on_launch") is not None:
        sys.exit(int(cfg["exit_on_launch"]))
    agent = ScriptedAcpAgent(cfg)
    asyncio.run(acp.run_agent(agent, use_unstable_protocol=True))
    if agent.is_run and cfg.get("linger_s") and not agent._cancelled.is_set():
        time.sleep(float(cfg["linger_s"]))


if __name__ == "__main__":
    main()
"""

_DEFAULT_BY_PROVIDER: dict[str, dict[str, Any]] = {
    "claude": {
        "modes": {
            "currentModeId": "ask",
            "availableModes": [
                {"id": "ask", "name": "Ask"},
                {"id": "default", "name": "Default"},
            ],
        },
        "config_options": [
            {
                "type": "select",
                "id": "model",
                "name": "Model",
                "category": "model",
                "currentValue": "sonnet",
                "options": [
                    {"value": "sonnet", "name": "Sonnet"},
                    {"value": "opus", "name": "Opus"},
                ],
            },
            {
                "type": "select",
                "id": "effort",
                "name": "Effort",
                "category": "thought_level",
                "currentValue": "medium",
                "options": [
                    {"value": "low", "name": "Low"},
                    {"value": "medium", "name": "Medium"},
                    {"value": "high", "name": "High"},
                ],
            },
        ],
    },
    "codex": {
        "modes": {
            "currentModeId": "auto",
            "availableModes": [
                {"id": "auto", "name": "Auto"},
                {"id": "read-only", "name": "Read Only"},
            ],
        },
        "config_options": [
            {
                "type": "select",
                "id": "model",
                "name": "Model",
                "category": "model",
                "currentValue": "gpt-5",
                "options": [{"value": "gpt-5", "name": "GPT 5"}],
            },
            {
                "type": "select",
                "id": "reasoning_effort",
                "name": "Reasoning Effort",
                "category": "thought_level",
                "currentValue": "medium",
                "options": [
                    {"value": "low", "name": "Low"},
                    {"value": "medium", "name": "Medium"},
                    {"value": "high", "name": "High"},
                ],
            },
        ],
    },
    "agy": {
        "agent_capabilities": {"_meta": {"antigravity": {"systemPrompt": {}}}},
        "modes": {
            "currentModeId": "default",
            "availableModes": [{"id": "default", "name": "Default"}],
        },
        "config_options": [
            {
                "type": "select",
                "id": "model",
                "name": "Model",
                "category": "model",
                "currentValue": "gemini-3",
                "options": [{"value": "gemini-3", "name": "Gemini 3"}],
            },
            {
                "type": "select",
                "id": "thought_level",
                "name": "Thought Level",
                "category": "thought_level",
                "currentValue": "medium",
                "options": [
                    {"value": "low", "name": "Low"},
                    {"value": "medium", "name": "Medium"},
                    {"value": "high", "name": "High"},
                ],
            },
        ],
    },
}


def thought(text: str) -> dict[str, Any]:
    """Build a scripted ACP agent_thought_chunk update step."""
    return {
        "type": "session_update",
        "update": {
            "sessionUpdate": "agent_thought_chunk",
            "content": {"type": "text", "text": text},
        },
    }


def message(text: str) -> dict[str, Any]:
    """Build a scripted ACP agent_message_chunk update step."""
    return {
        "type": "session_update",
        "update": {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": text},
        },
    }


def tool_call(
    call_id: str,
    name: str,
    raw_input: dict[str, Any] | None = None,
    *,
    status: str = "in_progress",
) -> dict[str, Any]:
    """Build a scripted ACP tool_call update step."""
    return {
        "type": "session_update",
        "update": {
            "sessionUpdate": "tool_call",
            "toolCallId": call_id,
            "title": name,
            "name": name,
            "status": status,
            "rawInput": raw_input or {},
        },
    }


def tool_done(
    call_id: str,
    output: Any = None,
    *,
    is_error: bool = False,
    status: str | None = None,
) -> dict[str, Any]:
    """Build a scripted ACP tool_call_update completion step."""
    raw_output: Any
    if output is None and not is_error:
        raw_output = None
    elif isinstance(output, dict):
        raw_output = {"structuredContent": output, **({"isError": True} if is_error else {})}
    else:
        raw_output = {
            "isError": is_error,
            "content": [{"type": "text", "text": str(output or "")}],
        }
    return {
        "type": "session_update",
        "update": {
            "sessionUpdate": "tool_call_update",
            "toolCallId": call_id,
            "status": status or ("failed" if is_error and output is None else "completed"),
            "rawOutput": raw_output,
        },
    }


def permission(
    call_id: str,
    name: str,
    raw_input: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a scripted ACP request_permission step."""
    return {
        "type": "request_permission",
        "tool_call": {
            "toolCallId": call_id,
            "name": name,
            "title": name,
            "rawInput": raw_input or {},
        },
        "options": [
            {"optionId": "allow-1", "name": "Allow once", "kind": "allow_once"},
            {"optionId": "deny-1", "name": "Reject once", "kind": "reject_once"},
        ],
    }


class FakeAcp:
    """Ergonomic controller for fake ACP binaries installed on PATH."""

    def __init__(self, root: Path, bin_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.bin_dir = bin_dir
        self.config_file = root / "fake-acp-config.json"
        self.log_file = root / "fake-acp-log.jsonl"
        self.pids_file = root / "fake-acp-pids.txt"
        self._monkeypatch = monkeypatch
        self._base_profiles = fake_acp_helpers.baseline_profiles()
        self._installed_meta: dict[str, dict[str, Any]] = {}
        self._sleeper_enabled = False
        self._cfg: dict[str, Any] = {"by_provider": _DEFAULT_BY_PROVIDER, "steps": []}
        monkeypatch.setenv("FAKE_ACP_CONFIG", str(self.config_file))
        monkeypatch.setenv("FAKE_ACP_LOG", str(self.log_file))
        self.script([message("Stored 10 questions.")])

    def _save(self) -> None:
        self.config_file.write_text(json.dumps(self._cfg), encoding="utf-8")

    def install(self, *names: str) -> dict[str, Path]:
        """Install fake ACP shims into realistic npm/bundle layouts and qualify test profiles."""
        body = _SHIM_TEMPLATE.format(
            python=sys.executable,
            tests_web_dir=str(_TESTS_WEB_DIR),
        )
        adapter_pkgs = {
            p.adapter_bin: p.adapter_package
            for p in self._base_profiles
            if p.adapter_bin is not None and p.adapter_package is not None
        }
        installed: dict[str, Path] = {}
        for name in names:
            if name in adapter_pkgs:
                link, _real, meta = fake_acp_helpers.install_npm_binary(
                    self.root,
                    self.bin_dir,
                    package_name=adapter_pkgs[name],
                    bin_name=name,
                    body=body,
                )
            else:
                link, _real, meta = fake_acp_helpers.install_bundle_binary(
                    self.root,
                    self.bin_dir,
                    cli_name=name,
                    bundle_id=f"dev.groundly.test.{name}",
                    body=body,
                )
            self._installed_meta[name] = meta
            installed[name] = link

        updated = []
        for profile in self._base_profiles:
            cli_meta = self._installed_meta.get(profile.cli_name)
            adapter_meta = (
                self._installed_meta.get(profile.adapter_bin)
                if profile.adapter_bin is not None
                else None
            )
            if cli_meta is not None and (profile.adapter_bin is None or adapter_meta is not None):
                updated.append(
                    fake_acp_helpers.qualify_profile(
                        profile, host_cli=cli_meta, adapter=adapter_meta
                    )
                )
            else:
                updated.append(profile)
        fake_acp_helpers.apply_test_profiles(self._monkeypatch, updated)
        return installed

    def configure(self, cfg: dict[str, Any]) -> None:
        """Merge configuration into FAKE_ACP_CONFIG while keeping provider catalogs and sleeper."""
        merged: dict[str, Any] = {"by_provider": _DEFAULT_BY_PROVIDER, **cfg}
        if self._sleeper_enabled:
            merged["sleeper_file"] = str(self.pids_file)
        self._cfg = merged
        self._save()

    def script(
        self,
        steps: list[dict[str, Any] | str],
        *,
        exit_code: int = 0,
        stderr: str = "",
        auth_error: str | None = None,
    ) -> None:
        """Configure prompt steps from dicts, 'SLEEP', 'LINGER', or 'WAIT:<path>' markers."""
        compiled: list[dict[str, Any]] = []
        linger_s: float | None = None
        for item in steps:
            if item == "SLEEP":
                compiled.append({"type": "hang"})
            elif item == "LINGER":
                linger_s = 3.0
            elif isinstance(item, str) and item.startswith("WAIT:"):
                compiled.append({"type": "wait", "path": item.removeprefix("WAIT:")})
            elif isinstance(item, dict):
                compiled.append(item)
            else:
                raise ValueError(f"Unsupported fake ACP step: {item!r}")
        if exit_code != 0:
            compiled.append({"type": "crash", "exit_code": exit_code, "stderr": stderr})
        cfg: dict[str, Any] = {"steps": compiled}
        if linger_s is not None:
            cfg["linger_s"] = linger_s
        if auth_error is not None:
            cfg["auth_error"] = auth_error
        self.configure(cfg)

    def record_pids(self) -> None:
        """Record launched run process PID and spawned sleeper child PID."""
        self._sleeper_enabled = True
        self.pids_file.unlink(missing_ok=True)
        self._cfg["sleeper_file"] = str(self.pids_file)
        self._save()

    def pids(self) -> list[int]:
        """Wait for and return [agent_pid, child_pid] recorded by the launched run."""
        deadline = time.monotonic() + 10.0
        while not self.pids_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        return [int(p) for p in self.pids_file.read_text(encoding="utf-8").split()]

    def logs(self) -> list[dict[str, Any]]:
        """Read all raw JSONL log entries written by fake ACP processes."""
        if not self.log_file.exists():
            return []
        return [
            json.loads(line)
            for line in self.log_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def calls(self) -> list[dict[str, Any]]:
        """Return one summary dict per launched run (excluding capability-discovery probes)."""
        by_pid: dict[int, dict[str, Any]] = {}
        order: list[int] = []
        for entry in self.logs():
            ev = entry.get("event")
            pid = entry.get("pid")
            if not isinstance(pid, int):
                continue
            if ev == "run_start":
                by_pid[pid] = {
                    "pid": pid,
                    "argv": entry["argv"],
                    "cwd": entry["cwd"],
                    "path": entry["path"],
                    "mcp_servers": entry["mcp_servers"],
                    "system_prompt": entry["system_prompt"],
                    "meta": entry["meta"],
                    "mode": None,
                    "config_options": [],
                    "prompt": None,
                }
                order.append(pid)
            elif pid in by_pid:
                if ev == "run_mode":
                    by_pid[pid]["mode"] = entry["mode_id"]
                elif ev == "run_config":
                    by_pid[pid]["config_options"].append((entry["config_id"], entry["value"]))
                elif ev == "run_prompt":
                    by_pid[pid]["prompt"] = entry["prompt"]
        return [by_pid[pid] for pid in order]

    def prompt(self) -> str:
        """Return the prompt text from the most recent launched run."""
        prompt_text = self.calls()[-1]["prompt"]
        assert isinstance(prompt_text, str)
        return prompt_text


@pytest.fixture
def fake_acp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeAcp:
    """Install fake ACP shims for all providers first on PATH with isolated GROUNDLY_HOME."""
    bin_dir = tmp_path / "acpbin"
    bin_dir.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(exist_ok=True)
    harness = FakeAcp(tmp_path, bin_dir, monkeypatch)
    harness.install("claude", "claude-agent-acp", "codex", "codex-acp", "agy")
    return harness


def wait_until_ended(view, timeout: float = 10.0) -> dict[str, Any]:
    """Poll a run view callable until its status leaves `running`."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = view()
        if run and run["status"] != "running":
            return run
        time.sleep(0.05)
    raise AssertionError(f"run still running after {timeout}s: {view()}")


def gone(pid: int, timeout: float = 5.0) -> bool:
    """Return True once the given OS process id no longer exists."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


@pytest.fixture(autouse=True)
def _no_login_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    """No web test starts the student's real login shell."""
    from groundly.web import shell_path

    monkeypatch.setattr(shell_path, "login_shell_path", lambda timeout=3.0: "")
    monkeypatch.setattr(shell_path, "_cache", None)


@pytest.fixture(autouse=True)
def _no_real_agents(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Real agent CLIs never take part in web tests, and discovery/usage caches stay isolated."""
    from groundly.web import acp_driver, provider_usage

    kept = [
        d
        for d in os.environ.get("PATH", "").split(os.pathsep)
        if d and not any((Path(d) / name).exists() for name in _AGENT_BINS)
    ]
    monkeypatch.setenv("PATH", os.pathsep.join(kept))
    with acp_driver._CACHE_LOCK:
        acp_driver._DISCOVERY_CACHE.clear()
    provider_usage.clear_cache()
    yield
    with acp_driver._CACHE_LOCK:
        acp_driver._DISCOVERY_CACHE.clear()
    provider_usage.clear_cache()
