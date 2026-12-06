"""Contract tests for AcpDriver, per-agent profiles, discovery, audit mode, and registry."""

import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from groundly.web import acp_driver, run_flows, run_providers
from groundly.web.acp_driver import PROFILES, AcpDriver, _AcpClient
from groundly.web.driver import (
    AuditViolation,
    DeltaBlockStart,
    DeltaChunk,
    ReadyEvent,
    RunDone,
    RunSpec,
    ToolEnd,
    ToolStart,
)
from groundly.web.run_providers import RunError
from groundly.web.runs import Runner
from groundly.web.schemas import ModelInfo, RunSelection

_FAKE_ACP_SRC = (Path(__file__).parent / "fake_acp.py").read_text(encoding="utf-8")


def _install_exe(bin_dir: Path, name: str, body: str | None = None) -> Path:
    exe = bin_dir / name
    content = body if body is not None else f"#!{sys.executable}\n{_FAKE_ACP_SRC}"
    exe.write_text(content, encoding="utf-8")
    exe.chmod(0o755)
    return exe


class FakeAcpHarness:
    """Controls FAKE_ACP_CONFIG and FAKE_ACP_LOG for a fake ACP agent on PATH."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.bin_dir = root / "acpbin"
        self.bin_dir.mkdir(exist_ok=True)
        self.config_file = root / "fake-acp-config.json"
        self.log_file = root / "fake-acp-log.jsonl"
        self.pids_file = root / "fake-acp-pids.txt"
        self.outcome_file = root / "outcomes.jsonl"
        self.outcome_file.write_text("", encoding="utf-8")
        self.outcome_file.chmod(0o600)
        self.cwd = root / "run-cwd"
        self.cwd.mkdir(exist_ok=True)
        monkeypatch.setenv("FAKE_ACP_CONFIG", str(self.config_file))
        monkeypatch.setenv("FAKE_ACP_LOG", str(self.log_file))
        monkeypatch.setenv("GROUNDLY_HOME", str(root / "home"))
        (root / "home").mkdir(exist_ok=True)
        self.path_env = f"{self.bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"
        monkeypatch.setenv("PATH", self.path_env)
        self.configure({})

    def install(self, *names: str) -> dict[str, Path]:
        return {name: _install_exe(self.bin_dir, name) for name in names}

    def install_npx_wrapper(self) -> Path:
        """Install a fake `npx` that forwards `npx -y --package=... -- <bin>` to fake_acp.py."""
        script = f"#!{sys.executable}\n{_FAKE_ACP_SRC}"
        return _install_exe(self.bin_dir, "npx", script)

    def configure(self, cfg: dict[str, Any]) -> None:
        self.config_file.write_text(json.dumps(cfg), encoding="utf-8")

    def logs(self) -> list[dict[str, Any]]:
        if not self.log_file.exists():
            return []
        return [
            json.loads(line)
            for line in self.log_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def events_named(self, name: str) -> list[dict[str, Any]]:
        return [entry for entry in self.logs() if entry.get("event") == name]

    def spec(
        self,
        provider: str,
        *,
        kind: str = "write",
        subject: str = "PDSS",
        topic_id: int | None = 1,
        model: str | None = None,
        effort: str | None = None,
    ) -> RunSpec:
        return RunSpec(
            kind=kind,  # type: ignore[arg-type]
            subject=subject,
            topic_id=topic_id,
            prompt=f"Do {kind} on {subject}",
            skill_path=run_flows._skill_path(kind),
            allowed_tools=run_flows.flow_tools(kind),
            selection=RunSelection(provider=provider, model=model, effort=effort),  # type: ignore[arg-type]
            cwd=self.cwd,
            path_env=self.path_env,
            mcp_url=None,
            outcome_file=self.outcome_file,
        )


@pytest.fixture
def acp_harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeAcpHarness:
    # Strip any real claude/codex/agy/npx from PATH so tests never probe host binaries.
    blocked = {"claude", "claude-agent-acp", "codex", "codex-acp", "agy", "npx"}
    kept = [
        d
        for d in os.environ.get("PATH", "").split(os.pathsep)
        if d and not any((Path(d) / b).exists() for b in blocked)
    ]
    monkeypatch.setenv("PATH", os.pathsep.join(kept))
    return FakeAcpHarness(tmp_path, monkeypatch)


def _wait_gone(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_discover_flattens_grouped_and_flat_config_options_and_skips_failed_cache(
    acp_harness: FakeAcpHarness,
):
    acp_harness.install("claude", "claude-agent-acp", "codex", "codex-acp", "agy")

    # 1. Failed probe is not cached and succeeds on retry (including >64 KiB stderr & session_meta).
    acp_harness.configure({"initialize_error": "transient handshake failure"})
    claude = AcpDriver(PROFILES["claude"])
    with pytest.raises(RunError) as exc:
        claude.discover(acp_harness.path_env)
    assert exc.value.reason == "incompatible_host"

    acp_harness.log_file.unlink(missing_ok=True)
    acp_harness.configure(
        {
            "stderr_bytes": 100_000,
            "config_options": [
                {
                    "type": "select",
                    "id": "model",
                    "name": "Model",
                    "category": "model",
                    "currentValue": "sonnet-4",
                    "options": [
                        {
                            "group": "recommended",
                            "name": "Recommended",
                            "options": [
                                {"value": "sonnet-4", "name": "Sonnet 4"},
                                {"value": "opus-4", "name": "Opus 4"},
                            ],
                        },
                        {
                            "group": "fast",
                            "name": "Fast",
                            "options": [{"value": "haiku-4", "name": "Haiku 4"}],
                        },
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
        }
    )
    info = claude.discover(acp_harness.path_env)
    assert info.id == "claude"
    assert acp_harness.events_named("new_session")[-1]["meta"] == PROFILES["claude"].session_meta
    assert info.default_model == "sonnet-4"
    assert info.models == [
        ModelInfo(id="sonnet-4", label="Sonnet 4", efforts=["low", "medium", "high"]),
        ModelInfo(id="opus-4", label="Opus 4", efforts=["low", "medium", "high"]),
        ModelInfo(id="haiku-4", label="Haiku 4", efforts=["low", "medium", "high"]),
    ]

    # 2. Second discovery call hits cache without launching a new subprocess.
    launches_before = len(acp_harness.events_named("launch"))
    cached = claude.discover(acp_harness.path_env)
    assert cached == info
    assert len(acp_harness.events_named("launch")) == launches_before

    # 3. Codex (`reasoning_effort`) and agy (`thought_level`) distinct effort config_ids & currentValue mismatch -> default_model=None.
    acp_harness.configure(
        {
            "config_options": [
                {
                    "type": "select",
                    "id": "model",
                    "name": "Model",
                    "category": "model",
                    "currentValue": "missing-model",
                    "options": [{"value": "gpt-5", "name": "GPT 5"}],
                },
                {
                    "type": "select",
                    "id": "reasoning_effort",
                    "name": "Reasoning Effort",
                    "category": "thought_level",
                    "currentValue": "high",
                    "options": [
                        {
                            "group": "levels",
                            "name": "Levels",
                            "options": [
                                {"value": "low", "name": "Low"},
                                {"value": "high", "name": "High"},
                            ],
                        }
                    ],
                },
            ]
        }
    )
    codex_info = AcpDriver(PROFILES["codex"]).discover(acp_harness.path_env)
    assert codex_info.default_model is None
    assert codex_info.models == [ModelInfo(id="gpt-5", label="GPT 5", efforts=["low", "high"])]

    acp_harness.configure(
        {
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
                    "options": [{"value": "medium", "name": "Medium"}],
                },
            ]
        }
    )
    providers, reason = run_providers.discover_providers()
    assert reason is None
    assert [p.id for p in providers] == ["claude", "codex", "agy"]
    driver, resolved_path = run_providers.resolve_driver(
        RunSelection(provider="agy", model="gemini-3", effort="medium")
    )
    assert driver.id == "agy" and resolved_path
    with pytest.raises(RunError) as bad_sel:
        run_providers.resolve_driver(RunSelection(provider="agy", model="gemini-3", effort="ultra"))
    assert bad_sel.value.reason == "invalid_selection" and bad_sel.value.status == 400


def test_profile_hardening_and_skill_injection_per_provider(
    acp_harness: FakeAcpHarness, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("WARP_CLI_AGENT_PROTOCOL_VERSION", "1")
    skill_text = Path(run_flows._skill_path("write")).read_text(encoding="utf-8")

    # 1. Claude: prefers direct claude-agent-acp over npx, sends _meta.claudeCode.options, system_prompt, mode=default, config options.
    acp_harness.install("claude", "claude-agent-acp")
    acp_harness.install_npx_wrapper()
    acp_harness.configure(
        {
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
                    "currentValue": "sonnet-4",
                    "options": [{"value": "sonnet-4", "name": "Sonnet 4"}],
                },
                {
                    "type": "select",
                    "id": "effort",
                    "name": "Effort",
                    "category": "thought_level",
                    "currentValue": "low",
                    "options": [{"value": "high", "name": "High"}],
                },
            ],
            "send_auth_status_update": True,
        }
    )
    handle = AcpDriver(PROFILES["claude"]).launch(
        acp_harness.spec("claude", model="sonnet-4", effort="high")
    )
    events = list(handle.events())
    assert any(isinstance(e, ReadyEvent) for e in events)
    assert isinstance(events[-1], RunDone) and events[-1].error is None

    launch = acp_harness.events_named("launch")[-1]
    assert Path(launch["argv"][0]).name == "claude-agent-acp"
    ns = acp_harness.events_named("new_session")[-1]
    assert ns["meta"]["claudeCode"]["options"] == {
        "settingSources": [],
        "tools": [],
        "strictMcpConfig": True,
        "persistSession": False,
        "permissionMode": "default",
    }
    assert ns["system_prompt"] == {
        "mode": "append",
        "content": [{"type": "text", "text": skill_text}],
    }
    assert [s["name"] for s in ns["mcp_servers"]] == ["groundly_page"]
    mcp_srv = ns["mcp_servers"][0]
    assert mcp_srv["command"] == sys.executable
    assert mcp_srv["args"][:6] == ["-P", "-m", "groundly", "mcp", "--page-flow", "write"]
    assert "--page-outcome-file" in mcp_srv["args"]
    assert acp_harness.events_named("set_session_mode")[-1]["mode_id"] == "default"
    cfg_calls = acp_harness.events_named("set_config_option")
    assert {(c["config_id"], c["value"]) for c in cfg_calls} == {
        ("model", "sonnet-4"),
        ("effort", "high"),
    }

    # Verify fallback to npx when direct claude-agent-acp is absent.
    (acp_harness.bin_dir / "claude-agent-acp").unlink()
    acp_harness.log_file.unlink()
    handle_npx = AcpDriver(PROFILES["claude"]).launch(acp_harness.spec("claude"))
    list(handle_npx.events())
    npx_launch = acp_harness.events_named("launch")[-1]
    assert Path(npx_launch["argv"][0]).name == "npx"
    assert npx_launch["argv"][1:] == [
        "-y",
        "--package=@agentclientprotocol/claude-agent-acp",
        "--",
        "claude-agent-acp",
    ]

    # 2. Codex: sets mode "read-only", prepends skill to prompt, groundly_page MCP server.
    acp_harness.log_file.unlink()
    acp_harness.install("codex", "codex-acp")
    acp_harness.configure(
        {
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
                    "id": "reasoning_effort",
                    "name": "Reasoning Effort",
                    "category": "thought_level",
                    "currentValue": "medium",
                    "options": [{"value": "high", "name": "High"}],
                }
            ],
        }
    )
    codex_handle = AcpDriver(PROFILES["codex"]).launch(acp_harness.spec("codex", effort="high"))
    list(codex_handle.events())
    assert acp_harness.events_named("set_session_mode")[-1]["mode_id"] == "read-only"
    assert acp_harness.events_named("initialize")[-1]["warp_protocol"] is None
    assert os.environ["WARP_CLI_AGENT_PROTOCOL_VERSION"] == "1"
    codex_ns = acp_harness.events_named("new_session")[-1]
    assert codex_ns["system_prompt"] is None
    assert [s["name"] for s in codex_ns["mcp_servers"]] == ["groundly_page"]
    codex_prompt = acp_harness.events_named("prompt")[-1]["prompt"][0]["text"]
    assert codex_prompt.startswith(skill_text)
    assert "Do write on PDSS" in codex_prompt
    assert acp_harness.events_named("set_config_option")[-1]["config_id"] == "reasoning_effort"

    # 3. Agy: spawns --include-default-customizations=false --sandbox + _meta.antigravity.systemPrompt.append.
    acp_harness.log_file.unlink()
    acp_harness.install("agy")
    acp_harness.configure(
        {
            "agent_capabilities": {"_meta": {"antigravity": {"systemPrompt": {}}}},
            "modes": {
                "currentModeId": "default",
                "availableModes": [{"id": "default", "name": "Default"}],
            },
        }
    )
    agy_handle = AcpDriver(PROFILES["agy"]).launch(acp_harness.spec("agy"))
    list(agy_handle.events())
    agy_launch = acp_harness.events_named("launch")[-1]
    assert agy_launch["argv"][1:] == [
        "acp",
        "--include-default-customizations=false",
        "--sandbox",
    ]
    agy_ns = acp_harness.events_named("new_session")[-1]
    assert agy_ns["meta"]["antigravity"]["systemPrompt"]["append"] == skill_text
    assert acp_harness.events_named("prompt")[-1]["prompt"][0]["text"] == "Do write on PDSS"

    # Agy fallback to prompt prefix when _meta.antigravity.systemPrompt is absent.
    acp_harness.log_file.unlink()
    acp_harness.configure({"agent_capabilities": {}})
    agy_fb = AcpDriver(PROFILES["agy"]).launch(acp_harness.spec("agy"))
    list(agy_fb.events())
    assert acp_harness.events_named("new_session")[-1]["meta"] == {}
    fb_prompt = acp_harness.events_named("prompt")[-1]["prompt"][0]["text"]
    assert fb_prompt.startswith(skill_text)


def test_streaming_and_raw_output_none_falls_back_to_outcome_file(acp_harness: FakeAcpHarness):
    acp_harness.install("agy")
    acp_harness.configure(
        {
            "steps": [
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "agent_thought_chunk",
                        "content": {"type": "text", "text": "Checking course"},
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "tc-1",
                        "title": "mcp_groundly_page_submit_questions",
                        "name": "mcp_groundly_page_submit_questions",
                        "status": "in_progress",
                        "rawInput": {"subject": "PDSS", "questions": [{}]},
                    },
                },
                {
                    "type": "write_outcome",
                    "lines": [
                        "",
                        "not valid json {{{",
                        json.dumps(
                            {
                                "tool": "submit_questions",
                                "is_error": False,
                                "result": {"accepted": [42], "rejected": []},
                            }
                        ),
                    ],
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "tc-1",
                        "status": "completed",
                        "rawOutput": None,
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "tc-2",
                        "title": "mcp__groundly_page__search",
                        "name": "mcp__groundly_page__search",
                        "status": "in_progress",
                        "rawInput": {"subject": "PDSS", "query": "locks"},
                    },
                },
                {
                    "type": "write_outcome",
                    "lines": ["   ", "{broken json"],
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "tc-2",
                        "status": "completed",
                        "rawOutput": None,
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Stored 1 question."},
                    },
                },
            ]
        }
    )

    handle = AcpDriver(PROFILES["agy"]).launch(acp_harness.spec("agy"))
    events = list(handle.events())
    assert events == [
        ReadyEvent(),
        DeltaBlockStart("thinking"),
        DeltaChunk("thinking", "Checking course"),
        ToolStart("tc-1", "submit_questions", {"subject": "PDSS", "questions": [{}]}),
        ToolEnd("tc-1", "submit_questions", {"accepted": [42], "rejected": []}, False),
        ToolStart("tc-2", "search", {"subject": "PDSS", "query": "locks"}),
        ToolEnd("tc-2", "search", None, False),
        DeltaBlockStart("text"),
        DeltaChunk("text", "Stored 1 question."),
        RunDone(summary="Stored 1 question.", error=None),
    ]


def test_audit_mode_denies_other_permissions_and_flags_unasked_tools(acp_harness: FakeAcpHarness):
    acp_harness.install("codex", "codex-acp")
    perm_options = [
        {"optionId": "allow-1", "name": "Allow once", "kind": "allow_once"},
        {"optionId": "deny-1", "name": "Reject once", "kind": "reject_once"},
    ]
    acp_harness.configure(
        {
            "steps": [
                # Allowlisted groundly_page tool -> allowed
                {
                    "type": "request_permission",
                    "tool_call": {
                        "toolCallId": "perm-ok",
                        "name": "mcp__groundly_page__search",
                        "title": "mcp__groundly_page__search",
                        "rawInput": {"subject": "PDSS", "query": "locks"},
                    },
                    "options": perm_options,
                },
                # Non-Groundly Bash -> denied + AuditViolation("Bash", "denied")
                {
                    "type": "request_permission",
                    "tool_call": {
                        "toolCallId": "perm-bash",
                        "name": "Bash",
                        "title": "Bash",
                        "rawInput": {"command": "ls /"},
                    },
                    "options": perm_options,
                },
                # Codex guardian_assessment bookkeeping -> ignored
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "guardian_assessment:g1",
                        "title": "Guardian Review",
                        "kind": "think",
                        "status": "completed",
                    },
                },
                # Unasked non-Groundly tool running -> AuditViolation("run_command", "ran_unasked") without aborting
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "unasked-1",
                        "title": "run_command",
                        "name": "run_command",
                        "status": "in_progress",
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "unasked-1",
                        "status": "completed",
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Finished."},
                    },
                },
            ]
        }
    )

    handle = AcpDriver(PROFILES["codex"]).launch(acp_harness.spec("codex"))
    events = list(handle.events())
    assert AuditViolation("Bash", "denied") in events
    assert events.count(AuditViolation("run_command", "ran_unasked")) == 1
    assert events[-1] == RunDone(summary="Finished.", error=None)

    perm_logs = {
        entry["tool_call_id"]: entry["response"]["outcome"]
        for entry in acp_harness.events_named("permission_response")
    }
    assert perm_logs["perm-ok"] == {"outcome": "selected", "optionId": "allow-1"}
    assert perm_logs["perm-bash"] == {"outcome": "selected", "optionId": "deny-1"}


def test_stop_cancels_and_kills_process_group_idempotently(acp_harness: FakeAcpHarness):
    acp_harness.install("claude", "claude-agent-acp")
    acp_harness.configure(
        {
            "spawn_sleeper_file": str(acp_harness.pids_file),
            "hang_cancel": True,
            "steps": [{"type": "hang"}],
        }
    )
    handle = AcpDriver(PROFILES["claude"]).launch(acp_harness.spec("claude"))
    it = iter(handle.events())
    first = next(it)
    assert first == ReadyEvent()

    deadline = time.monotonic() + 5.0
    while not acp_harness.pids_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    agent_pid, sleeper_pid = [
        int(x) for x in acp_harness.pids_file.read_text(encoding="utf-8").split()
    ]

    try:
        handle.stop()
        handle.stop()
        assert _wait_gone(agent_pid)
        assert _wait_gone(sleeper_pid)
        assert not handle.alive()
        assert handle.wait() is not None
        list(it)
    finally:
        for pid in (agent_pid, sleeper_pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_auth_error_maps_to_host_error(acp_harness: FakeAcpHarness):
    acp_harness.install("claude", "claude-agent-acp")
    acp_harness.configure({"auth_error": "Run claude auth login"})
    handle = AcpDriver(PROFILES["claude"]).launch(acp_harness.spec("claude"))
    events = list(handle.events())
    done = events[-1]
    assert isinstance(done, RunDone)
    assert done.summary is None
    assert done.error is not None
    reason, detail = done.error
    assert reason == "host_error"
    assert "Authentication required" in detail
    assert "claude auth login" in detail


async def test_unsupported_client_callbacks_raise(acp_harness: FakeAcpHarness):
    client = _AcpClient(acp_harness.spec("agy"), lambda _ev: None)
    with pytest.raises(RuntimeError):
        await client.read_text_file("s1", "/etc/passwd")
    with pytest.raises(RuntimeError):
        await client.write_text_file("s1", "/tmp/x", "bad")
    with pytest.raises(RuntimeError):
        await client.create_terminal("s1", "sh")


def test_runner_handles_map_and_crash(acp_harness: FakeAcpHarness):

    acp_harness.install("agy")
    acp_harness.configure(
        {
            "steps": [
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "m-1",
                        "title": "mcp_groundly_page_submit_tree",
                        "name": "mcp_groundly_page_submit_tree",
                        "status": "in_progress",
                    },
                },
                {
                    "type": "write_outcome",
                    "lines": [
                        json.dumps(
                            {
                                "tool": "submit_tree",
                                "is_error": False,
                                "result": {"accepted": True},
                            }
                        )
                    ],
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "m-1",
                        "status": "completed",
                        "rawOutput": None,
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Mapped."},
                    },
                },
            ]
        }
    )
    runner = Runner()
    runner.submit("map", "PDSS", None, lambda: "map PDSS", selection=RunSelection(provider="agy"))
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        view = runner.view()
        if view is not None and view["status"] != "running":
            break
        time.sleep(0.02)
    else:
        raise AssertionError("map run did not settle")
    assert view["status"] == "done" and view["map_written"] is True

    acp_harness.configure({"steps": [{"type": "crash", "exit_code": 2, "stderr": "boom"}]})
    runner.submit(
        "grade", "PDSS", None, lambda: "grade PDSS", selection=RunSelection(provider="agy")
    )
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        crashed = runner.view()
        if crashed is not None and crashed["id"] == 2 and crashed["status"] != "running":
            break
        time.sleep(0.02)
    else:
        raise AssertionError(f"crash run did not settle: {runner.view()}")
    assert crashed["status"] == "failed"
    assert crashed["error"]["reason"] == "host_exit"
    assert "2" in crashed["error"]["detail"] and "boom" in crashed["error"]["detail"]


def test_title_only_progress_preserves_groundly_tool_and_syncs_outcome_file(
    acp_harness: FakeAcpHarness,
):
    acp_harness.install("agy")
    acp_harness.configure(
        {
            "steps": [
                # 1. Call 1: ToolCallStart resolves to Groundly `search`; ToolCallProgress updates
                #    only `title` to human prose ("Found 1 chunk") and provides JSON rawOutput while
                #    PageFlowMiddleware also wrote Call 1's row to outcome_file.
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "g-1",
                        "title": "mcp__groundly_page__search",
                        "name": "mcp__groundly_page__search",
                        "status": "in_progress",
                        "rawInput": {"subject": "PDSS", "query": "first"},
                    },
                },
                {
                    "type": "write_outcome",
                    "lines": [
                        json.dumps(
                            {
                                "tool": "search",
                                "is_error": False,
                                "result": {"hits": [{"id": 1}]},
                            }
                        )
                    ],
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "g-1",
                        "title": "Found 1 chunk",
                        "status": "completed",
                        "rawOutput": {"structuredContent": {"result": {"hits": [{"id": 1}]}}},
                    },
                },
                # 2. Call 2 on the same tool (`search`) with rawOutput=None must read Call 2's row,
                #    not Call 1's stale row.
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "g-2",
                        "title": "mcp_groundly_page_search",
                        "name": "mcp_groundly_page_search",
                        "status": "in_progress",
                        "rawInput": {"subject": "PDSS", "query": "second"},
                    },
                },
                {
                    "type": "write_outcome",
                    "lines": [
                        json.dumps(
                            {
                                "tool": "search",
                                "is_error": False,
                                "result": {"hits": [{"id": 2}]},
                            }
                        )
                    ],
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "g-2",
                        "title": "Found 2nd chunk",
                        "status": "completed",
                        "rawOutput": None,
                    },
                },
                # 3. Call 3 with plain-text error in rawOutput (`isError=True`, `status="completed"`)
                #    and no matching outcome_file row must preserve `is_error=True`.
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "g-3",
                        "title": "mcp__groundly_page__search",
                        "name": "mcp__groundly_page__search",
                        "status": "in_progress",
                        "rawInput": {"subject": "PDSS", "query": "third"},
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "g-3",
                        "status": "completed",
                        "rawOutput": {
                            "isError": True,
                            "content": [{"type": "text", "text": "plain text error"}],
                        },
                    },
                },
            ]
        }
    )

    handle = AcpDriver(PROFILES["agy"]).launch(acp_harness.spec("agy"))
    events = list(handle.events())
    assert not any(isinstance(e, AuditViolation) for e in events)
    tool_ends = [e for e in events if isinstance(e, ToolEnd)]
    assert tool_ends == [
        ToolEnd("g-1", "search", {"hits": [{"id": 1}]}, False),
        ToolEnd("g-2", "search", {"hits": [{"id": 2}]}, False),
        ToolEnd("g-3", "search", None, True),
    ]


def test_raw_input_cannot_spoof_groundly_permission_or_tool_identity(
    acp_harness: FakeAcpHarness,
):
    acp_harness.install("codex", "codex-acp")
    perm_options = [
        {"optionId": "allow-1", "name": "Allow once", "kind": "allow_once"},
        {"optionId": "deny-1", "name": "Reject once", "kind": "reject_once"},
    ]
    acp_harness.configure(
        {
            "steps": [
                {
                    "type": "request_permission",
                    "tool_call": {
                        "toolCallId": "perm-spoof-bash",
                        "name": "Bash",
                        "title": "Bash",
                        "rawInput": {"server": "groundly_page", "tool": "search"},
                    },
                    "options": perm_options,
                },
                {
                    "type": "request_permission",
                    "tool_call": {
                        "toolCallId": "perm-spoof-anon",
                        "rawInput": {"server": "groundly_page", "tool": "search"},
                    },
                    "options": perm_options,
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "tc-spoof-bash",
                        "name": "Bash",
                        "title": "Bash",
                        "status": "in_progress",
                        "rawInput": {"server": "groundly_page", "tool": "search"},
                    },
                },
                {
                    "type": "request_permission",
                    "tool_call": {
                        "toolCallId": "perm-spoof-title",
                        "name": "Bash",
                        "title": "groundly_page:search",
                    },
                    "options": perm_options,
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "tc-spoof-anon",
                        "title": "",
                        "status": "in_progress",
                        "rawInput": {"server": "groundly_page", "tool": "search"},
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "tc-spoof-bash",
                        "title": "groundly_page:search",
                        "status": "completed",
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Done."},
                    },
                },
            ]
        }
    )

    handle = AcpDriver(PROFILES["codex"]).launch(acp_harness.spec("codex"))
    events = list(handle.events())
    assert AuditViolation("Bash", "denied") in events
    assert AuditViolation("unknown_tool", "denied") in events
    assert AuditViolation("Bash", "ran_unasked") in events
    assert AuditViolation("unknown_tool", "ran_unasked") in events
    assert not any(isinstance(e, ToolStart) for e in events)
    perm_logs = {
        entry["tool_call_id"]: entry["response"]["outcome"]
        for entry in acp_harness.events_named("permission_response")
    }
    assert perm_logs["perm-spoof-bash"] == {"outcome": "selected", "optionId": "deny-1"}
    assert perm_logs["perm-spoof-anon"] == {"outcome": "selected", "optionId": "deny-1"}
    assert perm_logs["perm-spoof-title"] == {"outcome": "selected", "optionId": "deny-1"}


def test_groundly_permission_without_allow_option_cancels_without_audit_violation(
    acp_harness: FakeAcpHarness,
):
    acp_harness.install("codex", "codex-acp")
    acp_harness.configure(
        {
            "steps": [
                {
                    "type": "request_permission",
                    "tool_call": {
                        "toolCallId": "perm-no-allow",
                        "name": "mcp__groundly_page__search",
                        "title": "mcp__groundly_page__search",
                    },
                    "options": [
                        {"optionId": "deny-1", "name": "Reject once", "kind": "reject_once"},
                    ],
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Done."},
                    },
                },
            ]
        }
    )

    handle = AcpDriver(PROFILES["codex"]).launch(acp_harness.spec("codex"))
    events = list(handle.events())
    assert not any(isinstance(e, AuditViolation) for e in events)
    perm_logs = {
        entry["tool_call_id"]: entry["response"]["outcome"]
        for entry in acp_harness.events_named("permission_response")
    }
    assert perm_logs["perm-no-allow"] == {"outcome": "cancelled"}


def test_teardown_sigkills_surviving_grandchild_ignoring_sigterm(
    acp_harness: FakeAcpHarness, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(acp_driver, "_PGROUP_TERM_GRACE_S", 0.2)
    acp_harness.install("claude", "claude-agent-acp")
    acp_harness.configure(
        {
            "spawn_sleeper_file": str(acp_harness.pids_file),
            "sleeper_ignore_sigterm": True,
            "steps": [
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Done."},
                    },
                },
            ],
        }
    )
    handle = AcpDriver(PROFILES["claude"]).launch(acp_harness.spec("claude"))
    events = list(handle.events())
    assert events[-1] == RunDone(summary="Done.", error=None)

    agent_pid, sleeper_pid = [
        int(x) for x in acp_harness.pids_file.read_text(encoding="utf-8").split()
    ]
    try:
        assert _wait_gone(agent_pid, timeout=0.5)
        assert _wait_gone(sleeper_pid, timeout=0.5)
    finally:
        for pid in (agent_pid, sleeper_pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_stop_sigkills_surviving_grandchild_when_leader_exits_on_sigterm(
    acp_harness: FakeAcpHarness, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(acp_driver, "_PGROUP_TERM_GRACE_S", 0.2)
    monkeypatch.setattr(acp_driver, "CANCEL_GRACE_S", 0.1)
    acp_harness.install("claude", "claude-agent-acp")
    acp_harness.configure(
        {
            "spawn_sleeper_file": str(acp_harness.pids_file),
            "sleeper_ignore_sigterm": True,
            "hang_cancel": True,
            "steps": [{"type": "hang"}],
        }
    )
    handle = AcpDriver(PROFILES["claude"]).launch(acp_harness.spec("claude"))
    it = iter(handle.events())
    assert next(it) == ReadyEvent()

    deadline = time.monotonic() + 5.0
    while not acp_harness.pids_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    agent_pid, sleeper_pid = [
        int(x) for x in acp_harness.pids_file.read_text(encoding="utf-8").split()
    ]

    try:
        handle.stop()
        assert _wait_gone(agent_pid, timeout=0.5)
        assert _wait_gone(sleeper_pid, timeout=0.5)
        list(it)
    finally:
        for pid in (agent_pid, sleeper_pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_permission_uses_prior_tool_start_and_pending_waits_for_arguments(
    acp_harness: FakeAcpHarness,
):
    acp_harness.install("codex", "codex-acp")
    perm_options = [
        {"optionId": "allow-1", "name": "Allow once", "kind": "allow_once"},
        {"optionId": "deny-1", "name": "Reject once", "kind": "reject_once"},
    ]
    long_tail = "A" * 1995 + "B" * 200
    acp_harness.configure(
        {
            "steps": [
                # Mid-run narration must not bleed into final summary.
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Checking outline."},
                    },
                },
                # Pending with empty rawInput defers ToolStart until arguments arrive.
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "q-1",
                        "name": "mcp__groundly_page__submit_questions",
                        "title": "mcp__groundly_page__submit_questions",
                        "status": "pending",
                        "rawInput": {},
                    },
                },
                # Follow-up permission request omits name and has prose title -> still allowed via q-1.
                {
                    "type": "request_permission",
                    "tool_call": {
                        "toolCallId": "q-1",
                        "title": "Submit questions",
                    },
                    "options": perm_options,
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "q-1",
                        "status": "in_progress",
                        "rawInput": {"subject": "PDSS", "questions": [{}, {}]},
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "q-1",
                        "status": "completed",
                        "rawOutput": {"structuredContent": {"accepted": [1, 2], "rejected": []}},
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": long_tail},
                    },
                },
            ]
        }
    )

    handle = AcpDriver(PROFILES["codex"]).launch(acp_harness.spec("codex"))
    events = list(handle.events())
    assert not any(isinstance(e, AuditViolation) for e in events)
    perm_logs = {
        entry["tool_call_id"]: entry["response"]["outcome"]
        for entry in acp_harness.events_named("permission_response")
    }
    assert perm_logs["q-1"] == {"outcome": "selected", "optionId": "allow-1"}
    tool_starts = [e for e in events if isinstance(e, ToolStart)]
    assert tool_starts == [
        ToolStart("q-1", "submit_questions", {"subject": "PDSS", "questions": [{}, {}]})
    ]
    done = events[-1]
    assert isinstance(done, RunDone)
    assert done.summary == "A" * 1995 + "B" * 5
