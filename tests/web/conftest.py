"""A fake `claude` on PATH: replays a scripted stream-json run so no test calls a model."""

import json
import os
import sys
import time
from pathlib import Path

import pytest

_FAKE = """#!{python}
import json, os, subprocess, sys, time
if sys.argv[1:] == ["--version"]:
    print("2.1.318 (Claude Code)")
    sys.exit(0)
if sys.argv[1:] == ["--help"]:
    print("\\n".join(("--model", "--effort", "--print", "--mcp-config", "--strict-mcp-config",
        "--setting-sources", "--tools", "--allowedTools", "--no-session-persistence",
        "--include-partial-messages", "--permission-mode", "--output-format", "--verbose")))
    sys.exit(0)
with open(os.environ["FAKE_CLAUDE_ARGV"], "a") as f:
    f.write(json.dumps({{"argv": sys.argv, "cwd": os.getcwd(), "path": os.environ["PATH"]}}) + "\\n")
if os.environ.get("FAKE_CLAUDE_PIDS"):
    child = subprocess.Popen(["sleep", "60"], stdout=subprocess.DEVNULL)  # own pipe, as claude gives its MCP server
    with open(os.environ["FAKE_CLAUDE_PIDS"], "w") as f:
        f.write(f"{{os.getpid()}} {{child.pid}}")
for line in open(os.environ["FAKE_CLAUDE_SCRIPT"]).read().splitlines():
    if line == "SLEEP":
        time.sleep(30)
        continue
    if line.startswith("WAIT:"):
        target = line.removeprefix("WAIT:")
        deadline = time.monotonic() + 5.0
        while not os.path.exists(target) and time.monotonic() < deadline:
            time.sleep(0.01)
        continue
    print(line, flush=True)
sys.stderr.write(os.environ.get("FAKE_CLAUDE_STDERR", ""))
sys.exit(int(os.environ.get("FAKE_CLAUDE_EXIT", "0")))
"""

INIT = {
    "type": "system",
    "subtype": "init",
    "tools": ["mcp__groundly__search", "mcp__groundly__submit_questions"],
    "mcp_servers": [{"name": "groundly", "status": "connected"}],
}


def success(text="Stored 10 questions."):
    return {"type": "result", "subtype": "success", "is_error": False, "result": text}


def use(tool_id, name, tool_input=None):
    block = {"type": "tool_use", "id": tool_id, "name": name, "input": tool_input or {}}
    return {"type": "assistant", "message": {"content": [block]}}


_DELTA_KEY = {
    "thinking_delta": "thinking",
    "text_delta": "text",
    "input_json_delta": "partial_json",
}


def stream_start(block_type: str, *, name: str | None = None) -> dict:
    block: dict = {"type": block_type}
    if name is not None:
        block["name"] = name
    return {
        "type": "stream_event",
        "event": {"type": "content_block_start", "content_block": block},
    }


def stream_delta(delta_type: str, value: str) -> dict:
    return {
        "type": "stream_event",
        "event": {
            "type": "content_block_delta",
            "delta": {"type": delta_type, _DELTA_KEY[delta_type]: value},
        },
    }


def tool_result(tool_id: str, payload, *, is_error: bool = False) -> dict:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    block = {
        "type": "tool_result",
        "tool_use_id": tool_id,
        "content": [{"type": "text", "text": text}],
        "is_error": is_error,
    }
    return {"type": "user", "message": {"content": [block]}}


class FakeClaude:
    def __init__(self, root: Path, monkeypatch):
        self.root = root
        self.monkeypatch = monkeypatch
        self.calls_file = root / "argv.jsonl"
        self.script_file = root / "script.txt"
        self.pids_file = root / "pids.txt"
        monkeypatch.setenv("FAKE_CLAUDE_ARGV", str(self.calls_file))
        monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(self.script_file))
        self.script([INIT, success()])

    def script(self, lines, *, exit_code=0, stderr=""):
        """Lines are events (dicts), raw strings, "SLEEP" (30 s), or "WAIT:<path>" (up to 5 s)."""
        text = "\n".join(json.dumps(x) if isinstance(x, dict) else x for x in lines)
        self.script_file.write_text(text + "\n")
        self.monkeypatch.setenv("FAKE_CLAUDE_EXIT", str(exit_code))
        self.monkeypatch.setenv("FAKE_CLAUDE_STDERR", stderr)

    def record_pids(self):
        self.monkeypatch.setenv("FAKE_CLAUDE_PIDS", str(self.pids_file))

    def pids(self) -> list[int]:
        deadline = time.monotonic() + 10
        while not self.pids_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        return [int(p) for p in self.pids_file.read_text().split()]

    def calls(self) -> list[dict]:
        if not self.calls_file.exists():
            return []
        return [json.loads(line) for line in self.calls_file.read_text().splitlines()]

    def prompt(self) -> str:
        argv = self.calls()[-1]["argv"]
        return argv[argv.index("-p") + 1]


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    """A `claude` first on PATH, and GROUNDLY_HOME in tmp_path (where the run dir goes)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "claude"
    exe.write_text(_FAKE.format(python=sys.executable))
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(exist_ok=True)
    return FakeClaude(tmp_path, monkeypatch)


class FakeCodex:
    def __init__(self, root: Path, monkeypatch):
        self.config_file = root / "codex-config.json"
        self.calls_file = root / "codex-calls.jsonl"
        monkeypatch.setenv("FAKE_CODEX_CONFIG", str(self.config_file))
        monkeypatch.setenv("FAKE_CODEX_CALLS", str(self.calls_file))
        self._config: dict = {
            "version": "codex-cli 0.172.0",
            "models": [_MODEL],
            "startup": [CODEX_READY],
            "steps": [],
        }
        self._save()

    def _save(self):
        self.config_file.write_text(json.dumps(self._config))

    def _set(self, **values):
        self._config.update(values)
        self._save()

    def script(self, steps):
        """Notifications sent after `turn/start`, or {"request": {...}} entries the fake sends
        and then waits for the answer to."""
        self._set(steps=steps)

    def startup(self, notifications):
        """Notifications sent after `thread/start` (default: `groundly_page` ready)."""
        self._set(startup=notifications)

    def config(self, mcp_servers: dict):
        self._set(mcp_servers=mcp_servers)

    def models(self, models: list):
        self._set(models=models)

    def version(self, text: str):
        self._set(version=text)

    def calls(self) -> list[dict]:
        """Every message the fake received: requests with params, and Groundly's responses."""
        if not self.calls_file.exists():
            return []
        entries = [json.loads(line) for line in self.calls_file.read_text().splitlines()]
        return [e["in"] for e in entries if "in" in e]

    def launches(self) -> list[dict]:
        if not self.calls_file.exists():
            return []
        entries = [json.loads(line) for line in self.calls_file.read_text().splitlines()]
        return [e for e in entries if "launch" in e]


CODEX_READY = {
    "method": "mcpServer/startupStatus/updated",
    "params": {"name": "groundly_page", "status": "ready"},
}

_MODEL = {
    "id": "gpt-6.2-sol",
    "displayName": "GPT 6.2 Sol",
    "hidden": False,
    "isDefault": True,
    "supportedReasoningEfforts": [
        {"reasoningEffort": "low", "description": "fast"},
        {"reasoningEffort": "high", "description": "deep"},
    ],
}


@pytest.fixture
def fake_codex(tmp_path, monkeypatch):
    """A scripted `codex` first on PATH (its app-server replays the configured script)."""
    bin_dir = tmp_path / "codexbin"
    bin_dir.mkdir()
    exe = bin_dir / "codex"
    source = (Path(__file__).parent / "fake_codex.py").read_text()
    exe.write_text(f"#!{sys.executable}\n{source}")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(exist_ok=True)
    return FakeCodex(tmp_path, monkeypatch)


def wait_until_ended(view, timeout=10.0) -> dict:
    """Poll a run view callable until its status leaves `running`."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = view()
        if run and run["status"] != "running":
            return run
        time.sleep(0.05)
    raise AssertionError(f"run still running after {timeout}s: {view()}")


def gone(pid: int, timeout=5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


@pytest.fixture(autouse=True)
def _no_login_shell(monkeypatch):
    """No web test starts the student's real login shell."""
    from groundly.web import shell_path

    monkeypatch.setattr(shell_path, "login_shell_path", lambda timeout=3.0: "")
    monkeypatch.setattr(shell_path, "_cache", None)


@pytest.fixture(autouse=True)
def _no_real_codex(monkeypatch):
    """The machine's own Codex never takes part in a web test; `fake_codex` adds a scripted one."""
    kept = [
        d for d in os.environ.get("PATH", "").split(os.pathsep) if not (Path(d) / "codex").exists()
    ]
    monkeypatch.setenv("PATH", os.pathsep.join(kept))
