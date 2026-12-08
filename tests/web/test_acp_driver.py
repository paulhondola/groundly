"""Contract tests for AcpDriver, per-agent profiles, discovery, audit mode, and registry."""

import asyncio
import dataclasses
import json
import os
import platform
import signal
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from groundly.web import acp_driver, run_flows, run_providers
from groundly.web.acp_driver import AcpDriver, _AcpClient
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
from tests.web import fake_acp as fake_acp_helpers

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
        self._monkeypatch = monkeypatch
        self._base_profiles = fake_acp_helpers.baseline_profiles()
        self._installed_meta: dict[str, dict[str, Any]] = {}
        monkeypatch.setenv("FAKE_ACP_CONFIG", str(self.config_file))
        monkeypatch.setenv("FAKE_ACP_LOG", str(self.log_file))
        monkeypatch.setenv("GROUNDLY_HOME", str(root / "home"))
        (root / "home").mkdir(exist_ok=True)
        self.path_env = f"{self.bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"
        monkeypatch.setenv("PATH", self.path_env)
        self.configure({})

    def install(self, *names: str) -> dict[str, Path]:
        body = f"#!{sys.executable}\n{_FAKE_ACP_SRC}"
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
        self._sync_qualifications()
        return installed

    def _sync_qualifications(self) -> None:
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

    def install_sentinel(self, name: str, marker: Path) -> Path:
        """Install an untrusted executable that writes marker if ever started."""
        script = f'#!/bin/sh\nprintf "ran %s\\n" "$0" >> "{marker}"\nexit 0\n'
        return _install_exe(self.bin_dir, name, script)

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
    claude = AcpDriver(acp_driver.PROFILES["claude"])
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
    assert (
        acp_harness.events_named("new_session")[-1]["meta"]
        == acp_driver.PROFILES["claude"].session_meta
    )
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
    codex_info = AcpDriver(acp_driver.PROFILES["codex"]).discover(acp_harness.path_env)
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

    # 1. Claude: uses direct claude-agent-acp (never npx), sends _meta.claudeCode.options, system_prompt, mode=default, config options.
    acp_harness.install("claude", "claude-agent-acp")
    npx_marker = acp_harness.root / "npx-ran.txt"
    acp_harness.install_sentinel("npx", npx_marker)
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
    handle = AcpDriver(acp_driver.PROFILES["claude"]).launch(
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

    # Verify absent claude-agent-acp fails with no_host + setup instructions and never executes npx.
    (acp_harness.bin_dir / "claude-agent-acp").unlink()
    acp_harness.log_file.unlink()
    with pytest.raises(RunError) as missing_adapter_disc:
        AcpDriver(acp_driver.PROFILES["claude"]).discover(acp_harness.path_env)
    assert missing_adapter_disc.value.reason == "no_host"
    assert missing_adapter_disc.value.status == 503
    assert "CLI detected (claude)" in missing_adapter_disc.value.detail
    assert "claude-agent-acp" in missing_adapter_disc.value.detail
    assert (
        missing_adapter_disc.value.install_command
        == "npm install -g @agentclientprotocol/claude-agent-acp"
    )
    with pytest.raises(RunError) as missing_adapter_launch:
        AcpDriver(acp_driver.PROFILES["claude"]).launch(acp_harness.spec("claude"))
    assert missing_adapter_launch.value.reason == "no_host"
    assert not npx_marker.exists()
    assert not acp_harness.log_file.exists()

    # 2. Codex: sets mode "read-only", prepends skill to prompt, groundly_page MCP server.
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
    codex_handle = AcpDriver(acp_driver.PROFILES["codex"]).launch(
        acp_harness.spec("codex", effort="high")
    )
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
    agy_handle = AcpDriver(acp_driver.PROFILES["agy"]).launch(acp_harness.spec("agy"))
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
    agy_fb = AcpDriver(acp_driver.PROFILES["agy"]).launch(acp_harness.spec("agy"))
    list(agy_fb.events())
    assert acp_harness.events_named("new_session")[-1]["meta"] == {}
    fb_prompt = acp_harness.events_named("prompt")[-1]["prompt"][0]["text"]
    assert fb_prompt.startswith(skill_text)


def test_streaming_never_pops_same_name_outcome_row_when_raw_output_missing(
    acp_harness: FakeAcpHarness,
):
    acp_harness.install("agy")
    acp_harness.configure(
        {
            "modes": {
                "currentModeId": "default",
                "availableModes": [{"id": "default", "name": "Default"}],
            },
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
                                "execution_id": "exec-1",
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
            ],
        }
    )

    handle = AcpDriver(acp_driver.PROFILES["agy"]).launch(acp_harness.spec("agy"))
    events = list(handle.events())
    assert events == [
        ReadyEvent(),
        DeltaBlockStart("thinking"),
        DeltaChunk("thinking", "Checking course"),
        ToolStart("tc-1", "submit_questions", {"subject": "PDSS", "questions": [{}]}),
        ToolEnd("tc-1", "submit_questions", None, False),
        ToolStart("tc-2", "search", {"subject": "PDSS", "query": "locks"}),
        ToolEnd("tc-2", "search", None, False),
        DeltaBlockStart("text"),
        DeltaChunk("text", "Stored 1 question."),
        RunDone(summary="Stored 1 question.", error=None),
    ]


def test_denied_permission_and_unasked_tool_abort_immediately(acp_harness: FakeAcpHarness):
    acp_harness.install("codex", "codex-acp")
    codex_modes = {
        "currentModeId": "auto",
        "availableModes": [
            {"id": "auto", "name": "Auto"},
            {"id": "read-only", "name": "Read Only"},
        ],
    }
    perm_options = [
        {"optionId": "allow-1", "name": "Allow once", "kind": "allow_once"},
        {"optionId": "deny-1", "name": "Reject once", "kind": "reject_once"},
    ]

    # 1. Non-Groundly Bash permission -> denied at ACP seam, emits AuditViolation,
    #    aborts immediately before any trailing tool call or completion summary runs.
    acp_harness.configure(
        {
            "modes": codex_modes,
            "steps": [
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
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "never-runs",
                        "title": "mcp__groundly_page__submit_questions",
                        "name": "mcp__groundly_page__submit_questions",
                        "status": "in_progress",
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Finished."},
                    },
                },
            ],
        }
    )

    handle = AcpDriver(acp_driver.PROFILES["codex"]).launch(acp_harness.spec("codex"))
    events = list(handle.events())
    assert AuditViolation("Bash", "denied") in events
    assert not any(isinstance(e, ToolStart) and e.call_id == "never-runs" for e in events)
    done = events[-1]
    assert isinstance(done, RunDone)
    assert done.summary is None
    assert done.error is not None and done.error[0] == "isolation_violation"

    perm_logs = {
        entry["tool_call_id"]: entry["response"]["outcome"]
        for entry in acp_harness.events_named("permission_response")
    }
    assert perm_logs["perm-ok"] == {"outcome": "selected", "optionId": "allow-1"}
    assert perm_logs["perm-bash"] == {"outcome": "selected", "optionId": "deny-1"}

    # 2. Guardian bookkeeping is ignored, then unasked non-Groundly tool triggers immediate abort.
    acp_harness.log_file.unlink(missing_ok=True)
    acp_harness.configure(
        {
            "modes": codex_modes,
            "steps": [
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
                        "sessionUpdate": "tool_call",
                        "toolCallId": "after-unasked",
                        "title": "mcp__groundly_page__submit_questions",
                        "name": "mcp__groundly_page__submit_questions",
                        "status": "in_progress",
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Finished."},
                    },
                },
            ],
        }
    )

    handle_unasked = AcpDriver(acp_driver.PROFILES["codex"]).launch(acp_harness.spec("codex"))
    unasked_events = list(handle_unasked.events())
    assert unasked_events.count(AuditViolation("run_command", "ran_unasked")) == 1
    assert not any(
        isinstance(e, ToolStart) and e.call_id == "after-unasked" for e in unasked_events
    )
    unasked_done = unasked_events[-1]
    assert isinstance(unasked_done, RunDone)
    assert unasked_done.summary is None
    assert unasked_done.error is not None and unasked_done.error[0] == "isolation_violation"


def test_stop_cancels_and_kills_process_group_idempotently(acp_harness: FakeAcpHarness):
    acp_harness.install("claude", "claude-agent-acp")
    acp_harness.configure(
        {
            "spawn_sleeper_file": str(acp_harness.pids_file),
            "hang_cancel": True,
            "steps": [{"type": "hang"}],
        }
    )
    handle = AcpDriver(acp_driver.PROFILES["claude"]).launch(acp_harness.spec("claude"))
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
    handle = AcpDriver(acp_driver.PROFILES["claude"]).launch(acp_harness.spec("claude"))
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

    handle = AcpDriver(acp_driver.PROFILES["agy"]).launch(acp_harness.spec("agy"))
    events = list(handle.events())
    assert not any(isinstance(e, AuditViolation) for e in events)
    tool_ends = [e for e in events if isinstance(e, ToolEnd)]
    assert tool_ends == [
        ToolEnd("g-1", "search", {"hits": [{"id": 1}]}, False),
        ToolEnd("g-2", "search", None, False),
        ToolEnd("g-3", "search", None, True),
    ]


@pytest.mark.parametrize(
    ("step", "expected_violation", "denied_call_id"),
    [
        (
            {
                "type": "request_permission",
                "tool_call": {
                    "toolCallId": "perm-spoof-bash",
                    "name": "Bash",
                    "title": "Bash",
                    "rawInput": {"server": "groundly_page", "tool": "search"},
                },
                "options": [
                    {"optionId": "allow-1", "name": "Allow once", "kind": "allow_once"},
                    {"optionId": "deny-1", "name": "Reject once", "kind": "reject_once"},
                ],
            },
            AuditViolation("Bash", "denied"),
            "perm-spoof-bash",
        ),
        (
            {
                "type": "request_permission",
                "tool_call": {
                    "toolCallId": "perm-spoof-anon",
                    "rawInput": {"server": "groundly_page", "tool": "search"},
                },
                "options": [
                    {"optionId": "allow-1", "name": "Allow once", "kind": "allow_once"},
                    {"optionId": "deny-1", "name": "Reject once", "kind": "reject_once"},
                ],
            },
            AuditViolation("unknown_tool", "denied"),
            "perm-spoof-anon",
        ),
        (
            {
                "type": "request_permission",
                "tool_call": {
                    "toolCallId": "perm-spoof-title",
                    "name": "Bash",
                    "title": "groundly_page:search",
                },
                "options": [
                    {"optionId": "allow-1", "name": "Allow once", "kind": "allow_once"},
                    {"optionId": "deny-1", "name": "Reject once", "kind": "reject_once"},
                ],
            },
            AuditViolation("Bash", "denied"),
            "perm-spoof-title",
        ),
        (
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
            AuditViolation("Bash", "ran_unasked"),
            None,
        ),
        (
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
            AuditViolation("unknown_tool", "ran_unasked"),
            None,
        ),
    ],
)
def test_raw_input_cannot_spoof_groundly_permission_or_tool_identity(
    acp_harness: FakeAcpHarness,
    step: dict[str, Any],
    expected_violation: AuditViolation,
    denied_call_id: str | None,
):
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
            "steps": [
                step,
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "after-spoof",
                        "name": "mcp__groundly_page__submit_questions",
                        "title": "mcp__groundly_page__submit_questions",
                        "status": "in_progress",
                    },
                },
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

    handle = AcpDriver(acp_driver.PROFILES["codex"]).launch(acp_harness.spec("codex"))
    events = list(handle.events())
    assert expected_violation in events
    assert not any(isinstance(e, ToolStart) for e in events)
    done = events[-1]
    assert isinstance(done, RunDone)
    assert done.summary is None
    assert done.error is not None and done.error[0] == "isolation_violation"
    if denied_call_id is not None:
        perm_logs = {
            entry["tool_call_id"]: entry["response"]["outcome"]
            for entry in acp_harness.events_named("permission_response")
        }
        assert perm_logs[denied_call_id] == {"outcome": "selected", "optionId": "deny-1"}


def test_groundly_permission_without_allow_option_cancels_without_audit_violation(
    acp_harness: FakeAcpHarness,
):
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
            ],
        }
    )

    handle = AcpDriver(acp_driver.PROFILES["codex"]).launch(acp_harness.spec("codex"))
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
    handle = AcpDriver(acp_driver.PROFILES["claude"]).launch(acp_harness.spec("claude"))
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
    handle = AcpDriver(acp_driver.PROFILES["claude"]).launch(acp_harness.spec("claude"))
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
            "modes": {
                "currentModeId": "auto",
                "availableModes": [
                    {"id": "auto", "name": "Auto"},
                    {"id": "read-only", "name": "Read Only"},
                ],
            },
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
            ],
        }
    )

    handle = AcpDriver(acp_driver.PROFILES["codex"]).launch(acp_harness.spec("codex"))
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


def test_registry_rejects_duplicate_ids_malformed_ids_and_profile_key_mismatch(
    acp_harness: FakeAcpHarness,
):
    assert [p.id for p in acp_driver.ACP_PROFILES] == ["claude", "codex", "agy"]
    assert list(acp_driver.PROFILES) == [p.id for p in acp_driver.ACP_PROFILES]
    assert [d.id for d in run_providers.DRIVERS] == [p.id for p in acp_driver.ACP_PROFILES]

    p1 = acp_driver.PROFILES["agy"]
    with pytest.raises(ValueError, match="duplicate"):
        acp_driver.index_profiles((p1, p1))
    with pytest.raises(ValueError, match="duplicate"):
        run_providers.build_drivers((p1, p1))

    marker = acp_harness.root / "dup-sentinel.txt"
    acp_harness.install_sentinel("agy", marker)
    d1, d2 = AcpDriver(p1), AcpDriver(p1)
    with pytest.raises(ValueError, match="duplicate"):
        run_providers.discover_providers(drivers=(d1, d2))
    with pytest.raises(ValueError, match="duplicate"):
        run_providers.resolve_driver(RunSelection(provider="agy"), drivers=(d1, d2))
    assert not marker.exists()

    with pytest.raises(ValueError, match="mismatch"):
        acp_driver.index_profiles({"claude": acp_driver.PROFILES["codex"]})
    with pytest.raises(ValueError, match="mismatch"):
        run_providers.build_drivers({"claude": acp_driver.PROFILES["codex"]})

    mismatched_driver = AcpDriver(acp_driver.PROFILES["codex"])
    mismatched_driver.id = "claude"
    with pytest.raises(ValueError, match="mismatch"):
        run_providers.driver_lookup((mismatched_driver,))
    with pytest.raises(RunError) as mismatched_launch:
        mismatched_driver.launch(acp_harness.spec("claude"))
    assert mismatched_launch.value.reason == "provider_unavailable"

    acp_harness.install("claude", "claude-agent-acp")
    with pytest.raises(RunError) as sel_mismatch:
        AcpDriver(acp_driver.PROFILES["claude"]).launch(acp_harness.spec("codex"))
    assert sel_mismatch.value.reason == "provider_unavailable"

    for bad_id in ("BadId", "", "-bad", "_bad", "has space", "a" * 33):
        bad_profile = dataclasses.replace(p1, id=bad_id)
        with pytest.raises(ValueError):
            acp_driver.index_profiles((bad_profile,))
        with pytest.raises(ValueError):
            run_providers.build_drivers((bad_profile,))


def test_unqualified_profiles_and_sentinel_never_start_even_for_catalog_probe(
    acp_harness: FakeAcpHarness, monkeypatch: pytest.MonkeyPatch
):
    marker = acp_harness.root / "sentinel-ran.txt"
    sentinel_body = (
        "#!/bin/sh\n"
        f'printf "ran:%s:%s\\n" "$0" "$*" >> "{marker}"\n'
        'if [ "$1" = "--version" ]; then echo "9.9.9"; fi\n'
        "exit 0\n"
    )
    for name in ("agy", "claude", "claude-agent-acp"):
        exe = acp_harness.bin_dir / name
        exe.write_text(sentinel_body, encoding="utf-8")
        exe.chmod(0o755)

    with pytest.raises(RunError) as claude_disc:
        AcpDriver(acp_driver.PROFILES["claude"]).discover(acp_harness.path_env)
    assert (claude_disc.value.reason, claude_disc.value.status) == ("incompatible_host", 503)

    unqualified_profiles = [
        dataclasses.replace(profile, qualifications=()) for profile in acp_driver.ACP_PROFILES
    ]
    fake_acp_helpers.apply_test_profiles(monkeypatch, unqualified_profiles)

    with pytest.raises(RunError) as agy_disc:
        AcpDriver(acp_driver.PROFILES["agy"]).discover(acp_harness.path_env)
    assert (agy_disc.value.reason, agy_disc.value.status) == ("incompatible_host", 503)

    with pytest.raises(RunError) as agy_launch:
        AcpDriver(acp_driver.PROFILES["agy"]).launch(acp_harness.spec("agy"))
    assert (agy_launch.value.reason, agy_launch.value.status) == ("incompatible_host", 503)

    all_providers, all_reason = run_providers.discover_providers()
    assert all_reason == "incompatible_host"
    assert [p.id for p in all_providers] == ["claude", "codex", "agy"]
    assert all(not p.available for p in all_providers)
    with pytest.raises(RunError) as agy_res:
        run_providers.resolve_driver(RunSelection(provider="agy"))
    assert (agy_res.value.reason, agy_res.value.status) == ("incompatible_host", 503)
    assert not marker.exists()

    # Even with valid bundle/npm layout on disk, missing/non-passing/mismatched qualification fails closed.
    _link_cli, real_cli, cli_meta = fake_acp_helpers.install_bundle_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        cli_name="claude",
        bundle_id="dev.groundly.test.claude",
        body=sentinel_body,
    )
    _link_adp, real_adp, adp_meta = fake_acp_helpers.install_npm_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        package_name="@agentclientprotocol/claude-agent-acp",
        bin_name="claude-agent-acp",
        body=sentinel_body,
    )
    base_claude = acp_driver.PROFILES["claude"]
    other_platform = "linux" if sys.platform == "darwin" else "darwin"
    bad_profiles = [
        fake_acp_helpers.qualify_profile(
            base_claude, host_cli=cli_meta, adapter=adp_meta, result="unverified"
        ),
        fake_acp_helpers.qualify_profile(
            base_claude, host_cli=cli_meta, adapter=adp_meta, result="failed"
        ),
        fake_acp_helpers.qualify_profile(
            base_claude,
            host_cli=cli_meta,
            adapter=adp_meta,
            platforms=(other_platform,),
        ),
        fake_acp_helpers.qualify_profile(
            base_claude,
            host_cli=cli_meta,
            adapter=adp_meta,
            arch="sparc64",
        ),
        dataclasses.replace(
            fake_acp_helpers.qualify_profile(base_claude, host_cli=cli_meta, adapter=adp_meta),
            cli_args=("--tampered",),
        ),
        dataclasses.replace(
            fake_acp_helpers.qualify_profile(base_claude, host_cli=cli_meta, adapter=adp_meta),
            session_meta={},
        ),
        dataclasses.replace(
            base_claude,
            qualifications=(
                acp_driver.HostQualification(
                    profile_id=base_claude.id,
                    platform=sys.platform,  # type: ignore[arg-type]
                    arch=platform.machine(),
                    host_cli=acp_driver.BinaryQualification(**cli_meta),
                    adapter=acp_driver.BinaryQualification(**adp_meta),
                    result="passed",
                ),
            ),
        ),
        dataclasses.replace(
            base_claude,
            qualifications=(
                dataclasses.replace(
                    fake_acp_helpers.build_qualification(
                        base_claude, host_cli=cli_meta, adapter=adp_meta
                    )[0],
                    config_fingerprint="",
                ),
            ),
        ),
        dataclasses.replace(
            base_claude,
            qualifications=(
                dataclasses.replace(
                    fake_acp_helpers.build_qualification(
                        base_claude, host_cli=cli_meta, adapter=adp_meta
                    )[0],
                    config_fingerprint=None,  # type: ignore[arg-type]
                ),
            ),
        ),
        dataclasses.replace(
            base_claude,
            qualifications=(
                dataclasses.replace(
                    fake_acp_helpers.build_qualification(
                        base_claude, host_cli=cli_meta, adapter=adp_meta
                    )[0],
                    config_fingerprint="0" * 64,
                ),
            ),
        ),
        dataclasses.replace(
            base_claude,
            qualifications=(
                dataclasses.replace(
                    fake_acp_helpers.build_qualification(
                        base_claude, host_cli=cli_meta, adapter=adp_meta
                    )[0],
                    profile_id="codex",
                ),
            ),
        ),
    ]
    for bad_prof in bad_profiles:
        with pytest.raises(RunError) as exc:
            AcpDriver(bad_prof).discover(acp_harness.path_env)
        assert exc.value.reason == "incompatible_host"
        assert not marker.exists()

    # Flow mismatch at launch: write-only qualification cannot launch map.
    map_only_prof = fake_acp_helpers.qualify_profile(
        base_claude,
        host_cli=cli_meta,
        adapter=adp_meta,
        flows=frozenset({"write"}),
    )
    with pytest.raises(RunError) as flow_exc:
        AcpDriver(map_only_prof).launch(acp_harness.spec("claude", kind="map", topic_id=None))
    assert flow_exc.value.reason == "incompatible_host"
    assert not marker.exists()

    # Tampered package.json metadata, bin escape, or world-writable permissions fail before launch.
    qualified = fake_acp_helpers.qualify_profile(base_claude, host_cli=cli_meta, adapter=adp_meta)
    pkg_json = real_adp.parents[1] / "package.json"
    orig_pkg = pkg_json.read_text(encoding="utf-8")
    for bad_pkg in (
        {
            "name": "@evil/other",
            "version": "1.0.0",
            "bin": {"claude-agent-acp": "./bin/claude-agent-acp"},
        },
        {
            "name": "@agentclientprotocol/claude-agent-acp",
            "version": "9.9.9",
            "bin": {"claude-agent-acp": "./bin/claude-agent-acp"},
        },
        {
            "name": "@agentclientprotocol/claude-agent-acp",
            "version": "1.0.0",
            "bin": {"claude-agent-acp": "../../acpbin/claude"},
        },
    ):
        pkg_json.write_text(json.dumps(bad_pkg), encoding="utf-8")
        with pytest.raises(RunError) as meta_exc:
            AcpDriver(qualified).discover(acp_harness.path_env)
        assert meta_exc.value.reason == "incompatible_host"
        assert not marker.exists()
    pkg_json.write_text(orig_pkg, encoding="utf-8")

    real_cli.chmod(0o777)
    try:
        with pytest.raises(RunError) as perm_exc:
            AcpDriver(qualified).discover(acp_harness.path_env)
        assert perm_exc.value.reason == "incompatible_host"
        assert not marker.exists()
    finally:
        real_cli.chmod(0o755)

    assert "did not pass static verification" in perm_exc.value.detail
    assert str(acp_harness.root) not in perm_exc.value.detail


def test_missing_adapter_never_falls_back_to_npx_during_discovery(acp_harness: FakeAcpHarness):
    acp_harness.install("claude")
    npx_marker = acp_harness.root / "npx-discovery.txt"
    acp_harness.install_sentinel("npx", npx_marker)

    providers, reason = run_providers.discover_providers()
    assert [p.id for p in providers] == ["claude", "codex", "agy"]
    assert all(not p.available and p.reason == "no_host" for p in providers)
    assert providers[0].detail is not None
    assert "CLI detected (claude)" in providers[0].detail
    assert "claude-agent-acp" in providers[0].detail
    assert providers[0].install_command == "npm install -g @agentclientprotocol/claude-agent-acp"
    assert providers[1].install_command is None
    assert "`" not in providers[0].detail
    assert reason == "no_host"
    assert not npx_marker.exists()

    with pytest.raises(RunError) as disc_exc:
        AcpDriver(acp_driver.PROFILES["claude"]).discover(acp_harness.path_env)
    assert (disc_exc.value.reason, disc_exc.value.status) == ("no_host", 503)
    assert "CLI detected (claude)" in disc_exc.value.detail
    assert "claude-agent-acp" in disc_exc.value.detail
    assert disc_exc.value.install_command == "npm install -g @agentclientprotocol/claude-agent-acp"
    assert not npx_marker.exists()


def test_changing_adapter_behind_stable_launcher_invalidates_qualification_and_cache(
    acp_harness: FakeAcpHarness,
):
    body = f"#!{sys.executable}\n{_FAKE_ACP_SRC}"
    _cli_link, _cli_real, cli_meta = fake_acp_helpers.install_bundle_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        cli_name="claude",
        bundle_id="dev.groundly.test.claude",
        body=body,
    )
    _adp_link, adp_real, adp_meta_v1 = fake_acp_helpers.install_npm_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        package_name="@agentclientprotocol/claude-agent-acp",
        bin_name="claude-agent-acp",
        body=body,
        version="1.0.0",
        entrypoint_relpath="dist/index.js",
    )
    base_claude = acp_driver.PROFILES["claude"]
    profile_v1 = fake_acp_helpers.qualify_profile(
        base_claude, host_cli=cli_meta, adapter=adp_meta_v1
    )
    driver_v1 = AcpDriver(profile_v1)

    acp_harness.configure(
        {
            "config_options": [
                {
                    "type": "select",
                    "id": "model",
                    "name": "Model",
                    "category": "model",
                    "currentValue": "sonnet-4",
                    "options": [{"value": "sonnet-4", "name": "Sonnet 4"}],
                }
            ]
        }
    )
    info_v1 = driver_v1.discover(acp_harness.path_env)
    assert [m.id for m in info_v1.models or []] == ["sonnet-4"]

    # Overwrite the adapter behind the untouched `claude` launcher (preserve mtime & size where possible).
    orig_stat = adp_real.stat()
    sentinel_marker = acp_harness.root / "tampered-adapter.txt"
    tampered_body = f'#!/bin/sh\necho tampered > "{sentinel_marker}"\n'
    adp_real.write_text(tampered_body, encoding="utf-8")
    os.utime(adp_real, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))

    with pytest.raises(RunError) as stale_disc:
        driver_v1.discover(acp_harness.path_env)
    assert stale_disc.value.reason == "incompatible_host"
    with pytest.raises(RunError) as stale_launch:
        driver_v1.launch(acp_harness.spec("claude"))
    assert stale_launch.value.reason == "incompatible_host"
    assert not sentinel_marker.exists()

    # Now install a newly qualified v2.0.0 adapter behind the SAME untouched `claude` launcher.
    _adp_link2, _adp_real2, adp_meta_v2 = fake_acp_helpers.install_npm_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        package_name="@agentclientprotocol/claude-agent-acp",
        bin_name="claude-agent-acp",
        body=body,
        version="2.0.0",
        entrypoint_relpath="dist/index.js",
    )
    quals = (
        *fake_acp_helpers.build_qualification(base_claude, host_cli=cli_meta, adapter=adp_meta_v1),
        *fake_acp_helpers.build_qualification(base_claude, host_cli=cli_meta, adapter=adp_meta_v2),
    )
    driver_upgraded = AcpDriver(dataclasses.replace(base_claude, qualifications=quals))
    acp_harness.configure(
        {
            "config_options": [
                {
                    "type": "select",
                    "id": "model",
                    "name": "Model",
                    "category": "model",
                    "currentValue": "opus-4",
                    "options": [{"value": "opus-4", "name": "Opus 4"}],
                }
            ]
        }
    )
    info_v2 = driver_upgraded.discover(acp_harness.path_env)
    assert [m.id for m in info_v2.models or []] == ["opus-4"]


def test_fake_adapter_behind_existing_id_and_fourth_fixture_in_registry(
    acp_harness: FakeAcpHarness, monkeypatch: pytest.MonkeyPatch
):
    body = f"#!{sys.executable}\n{_FAKE_ACP_SRC}"
    _cli_link, _cli_real, cli_meta = fake_acp_helpers.install_bundle_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        cli_name="fake-host-cli",
        bundle_id="dev.groundly.test.fake-host",
        body=body,
    )
    _adp_link, _adp_real, adp_meta = fake_acp_helpers.install_npm_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        package_name="@example/fake-host-acp",
        bin_name="fake-host-acp",
        body=body,
        version="0.4.0",
    )
    fake_profile = acp_driver.AcpProfile(
        id="codex",
        label="Fake Adapter Host",
        cli_name="fake-host-cli",
        adapter_bin="fake-host-acp",
        adapter_package="@example/fake-host-acp",
        cli_args=("--custom-acp", "--isolated"),
        target_mode="strict-ro",
        skill_delivery="system_prompt",
        session_meta={"fakeHost": {"tools": []}},
        default_model_config_id="llm_model",
        default_effort_config_id="thinking_budget",
        unset_env=("CUSTOM_HOST_SECRET",),
        setup_hint="Install @example/fake-host-acp locally.",
    )
    qualified_fake = fake_acp_helpers.qualify_profile(
        fake_profile, host_cli=cli_meta, adapter=adp_meta
    )
    drivers = run_providers.build_drivers((qualified_fake,))
    assert len(drivers) == 1 and drivers[0].id == "codex"

    acp_harness.configure(
        {
            "modes": {
                "currentModeId": "default",
                "availableModes": [
                    {"id": "default", "name": "Default"},
                    {"id": "strict-ro", "name": "Strict Read Only"},
                ],
            },
            "config_options": [
                {
                    "type": "select",
                    "id": "llm_model",
                    "name": "Model",
                    "category": "model",
                    "currentValue": "m1",
                    "options": [{"value": "m1", "name": "Model 1"}],
                },
                {
                    "type": "select",
                    "id": "thinking_budget",
                    "name": "Thinking Budget",
                    "category": "thought_level",
                    "currentValue": "low",
                    "options": [
                        {"value": "low", "name": "Low"},
                        {"value": "deep", "name": "Deep"},
                    ],
                },
            ],
        }
    )
    monkeypatch.setenv("CUSTOM_HOST_SECRET", "must-not-leak")

    discovered, reason = run_providers.discover_providers(drivers=drivers)
    assert reason is None
    assert [p.id for p in discovered] == ["codex"]
    assert discovered[0].label == "Fake Adapter Host"

    resolved_drv, resolved_path = run_providers.resolve_driver(
        RunSelection(provider="codex", model="m1", effort="deep"),
        drivers=drivers,
    )
    assert resolved_drv is drivers[0] and resolved_path

    handle = resolved_drv.launch(acp_harness.spec("codex", model="m1", effort="deep"))
    events = list(handle.events())
    assert isinstance(events[-1], RunDone) and events[-1].error is None

    launch = acp_harness.events_named("launch")[-1]
    assert Path(launch["argv"][0]).name == "fake-host-acp"
    assert launch["argv"][1:] == ["--custom-acp", "--isolated"]
    ns = acp_harness.events_named("new_session")[-1]
    assert ns["meta"] == {"fakeHost": {"tools": []}}
    assert ns["system_prompt"] is not None
    assert acp_harness.events_named("initialize")[-1]["custom_secret"] is None
    assert os.environ["CUSTOM_HOST_SECRET"] == "must-not-leak"
    assert acp_harness.events_named("set_session_mode")[-1]["mode_id"] == "strict-ro"
    assert {
        (c["config_id"], c["value"]) for c in acp_harness.events_named("set_config_option")
    } == {
        ("llm_model", "m1"),
        ("thinking_budget", "deep"),
    }

    # Fourth fixture profile works in the ordered registry + driver derivation without modifying run_providers.py.
    fourth = acp_driver.AcpProfile(
        id="fourth-fixture",
        label="Fourth Fixture",
        cli_name="fourth-cli",
        adapter_bin=None,
        adapter_package=None,
        cli_args=("acp",),
        target_mode="default",
        skill_delivery="prompt_prefix",
    )
    acp_harness.install("claude", "claude-agent-acp", "codex", "codex-acp", "agy")
    profiles_with_fourth = (*acp_driver.ACP_PROFILES, fourth)
    lookup = acp_driver.index_profiles(profiles_with_fourth)
    assert list(lookup) == ["claude", "codex", "agy", "fourth-fixture"]
    drivers_with_fourth = run_providers.build_drivers(profiles_with_fourth)
    assert [d.id for d in drivers_with_fourth] == ["claude", "codex", "agy", "fourth-fixture"]

    found_with_fourth, found_reason = run_providers.discover_providers(drivers=drivers_with_fourth)
    assert found_reason is None
    assert [p.id for p in found_with_fourth] == ["claude", "codex", "agy", "fourth-fixture"]
    assert [p.available for p in found_with_fourth] == [True, True, True, False]
    assert found_with_fourth[3].reason == "no_host"


def test_profile_lacking_isolation_enforcement_is_rejected(acp_harness: FakeAcpHarness):
    installed = acp_harness.install("claude", "claude-agent-acp", "agy")
    assert installed
    base_claude = acp_driver.PROFILES["claude"]
    base_agy = acp_driver.PROFILES["agy"]
    marker = acp_harness.root / "unsafe-profile-ran.txt"
    sentinel_body = f'#!/bin/sh\necho ran > "{marker}"\nexit 0\n'
    _link, _real, cli_meta = fake_acp_helpers.install_bundle_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        cli_name="agy",
        bundle_id="dev.groundly.test.agy",
        body=sentinel_body,
    )

    unsafe_no_mode = dataclasses.replace(base_agy, target_mode=None)
    unsafe_flag = dataclasses.replace(base_agy, enforces_isolation=False)
    unsafe_claude_meta = dataclasses.replace(
        base_claude,
        session_meta={
            "claudeCode": {
                "options": {
                    "settingSources": [],
                    "tools": ["Bash"],
                    "strictMcpConfig": False,
                    "persistSession": False,
                    "permissionMode": "bypassPermissions",
                }
            }
        },
    )
    for bad_prof in (unsafe_no_mode, unsafe_flag, unsafe_claude_meta):
        qualified_bad = fake_acp_helpers.qualify_profile(bad_prof, host_cli=cli_meta)
        with pytest.raises(ValueError, match="isolation"):
            acp_driver.index_profiles((qualified_bad,))
        with pytest.raises(ValueError, match="isolation"):
            run_providers.build_drivers((qualified_bad,))
        with pytest.raises(RunError) as disc_exc:
            AcpDriver(qualified_bad).discover(acp_harness.path_env)
        assert disc_exc.value.reason == "incompatible_host"
        with pytest.raises(RunError) as launch_exc:
            AcpDriver(qualified_bad).launch(acp_harness.spec(bad_prof.id))
        assert launch_exc.value.reason == "incompatible_host"

    # Qualification record claiming enforces_isolation=False also fails closed before spawning.
    unqualified_record_prof = dataclasses.replace(
        base_agy,
        qualifications=(
            dataclasses.replace(
                fake_acp_helpers.build_qualification(base_agy, host_cli=cli_meta)[0],
                enforces_isolation=False,
            ),
        ),
    )
    with pytest.raises(RunError) as qual_exc:
        AcpDriver(unqualified_record_prof).discover(acp_harness.path_env)
    assert qual_exc.value.reason == "incompatible_host"
    assert not marker.exists()


def test_unsupported_protocol_version_and_binary_version_fail_before_prompt(
    acp_harness: FakeAcpHarness,
):
    body = f"#!{sys.executable}\n{_FAKE_ACP_SRC}"
    _cli_link, _cli_real, cli_meta = fake_acp_helpers.install_bundle_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        cli_name="claude",
        bundle_id="dev.groundly.test.claude",
        body=body,
        version="2.0.0",
    )
    _adp_link, _adp_real, adp_meta = fake_acp_helpers.install_npm_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        package_name="@agentclientprotocol/claude-agent-acp",
        bin_name="claude-agent-acp",
        body=body,
        version="2.0.0",
    )
    base_claude = acp_driver.PROFILES["claude"]
    # Qualification expects 1.0.0 while on-disk metadata is 2.0.0 -> rejected before spawn.
    wrong_ver_meta = {**adp_meta, "version": "1.0.0"}
    wrong_ver_prof = fake_acp_helpers.qualify_profile(
        base_claude, host_cli=cli_meta, adapter=wrong_ver_meta
    )
    with pytest.raises(RunError) as ver_exc:
        AcpDriver(wrong_ver_prof).discover(acp_harness.path_env)
    assert ver_exc.value.reason == "incompatible_host"
    assert acp_harness.logs() == []

    # Matching 2.0.0 binary returning unsupported ACP protocol version -> stops before prompt.
    qualified = fake_acp_helpers.qualify_profile(base_claude, host_cli=cli_meta, adapter=adp_meta)
    acp_harness.configure({"protocol_version": 99})
    with pytest.raises(RunError) as proto_disc:
        AcpDriver(qualified).discover(acp_harness.path_env)
    assert proto_disc.value.reason == "incompatible_host"

    handle = AcpDriver(qualified).launch(acp_harness.spec("claude"))
    events = list(handle.events())
    assert not any(isinstance(e, ReadyEvent) for e in events)
    done = events[-1]
    assert isinstance(done, RunDone) and done.error is not None
    assert done.error[0] == "incompatible_host"
    assert acp_harness.events_named("prompt") == []


def test_changed_catalog_and_missing_requested_setting_stop_before_prompting(
    acp_harness: FakeAcpHarness,
):
    acp_harness.install("claude", "claude-agent-acp", "codex", "codex-acp")
    claude_drv = AcpDriver(acp_driver.PROFILES["claude"])
    codex_drv = AcpDriver(acp_driver.PROFILES["codex"])

    # Populate discovery cache with sonnet-4 + high effort.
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
        }
    )
    info = claude_drv.discover(acp_harness.path_env)
    assert info.default_model == "sonnet-4"

    # 1. Runtime catalog changed before launch (sonnet-4 removed) -> stops before prompt & clears cache.
    acp_harness.log_file.unlink(missing_ok=True)
    acp_harness.configure(
        {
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
                    "currentValue": "opus-4",
                    "options": [{"value": "opus-4", "name": "Opus 4"}],
                },
            ],
        }
    )
    events_missing_model = list(
        claude_drv.launch(acp_harness.spec("claude", model="sonnet-4", effort="high")).events()
    )
    assert not any(isinstance(e, ReadyEvent) for e in events_missing_model)
    assert acp_harness.events_named("prompt") == []
    done = events_missing_model[-1]
    assert isinstance(done, RunDone) and done.error is not None
    assert done.error[0] == "invalid_selection"
    # Discovery cache was invalidated so next discover() sees the new catalog.
    assert [m.id for m in claude_drv.discover(acp_harness.path_env).models or []] == ["opus-4"]

    # 2. set_config_option leaves requested setting unapplied -> stops before prompt.
    acp_harness.log_file.unlink(missing_ok=True)
    acp_harness.configure(
        {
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
                    "currentValue": "opus-4",
                    "options": [{"value": "opus-4", "name": "Opus 4"}],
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
            "set_config_option_response": [
                {
                    "type": "select",
                    "id": "effort",
                    "name": "Effort",
                    "category": "thought_level",
                    "currentValue": "low",
                    "options": [{"value": "low", "name": "Low"}, {"value": "high", "name": "High"}],
                }
            ],
        }
    )
    events_unapplied = list(
        claude_drv.launch(acp_harness.spec("claude", model="opus-4", effort="high")).events()
    )
    assert not any(isinstance(e, ReadyEvent) for e in events_unapplied)
    assert acp_harness.events_named("prompt") == []
    assert isinstance(events_unapplied[-1], RunDone) and events_unapplied[-1].error is not None

    # 3. Missing required target_mode (`read-only`) or missing modes on Codex -> stops before prompt.
    for bad_modes in (
        None,
        {"currentModeId": "auto", "availableModes": [{"id": "auto", "name": "Auto"}]},
    ):
        acp_harness.log_file.unlink(missing_ok=True)
        acp_harness.configure({"modes": bad_modes})
        mode_events = list(codex_drv.launch(acp_harness.spec("codex")).events())
        assert not any(isinstance(e, ReadyEvent) for e in mode_events)
        assert acp_harness.events_named("prompt") == []
        mode_done = mode_events[-1]
        assert isinstance(mode_done, RunDone) and mode_done.error is not None
        assert mode_done.error[0] == "incompatible_host"


def test_malformed_stream_and_failed_handshake_stop_before_prompting(acp_harness: FakeAcpHarness):
    acp_harness.install("agy")
    agy_drv = AcpDriver(acp_driver.PROFILES["agy"])

    # 1. Malformed stdout during launch / handshake fails closed without prompting.
    acp_harness.configure({"malformed_before_init": "not-json {{{"})
    with pytest.raises(RunError) as disc_exc:
        agy_drv.discover(acp_harness.path_env)
    assert disc_exc.value.reason == "incompatible_host"

    handshake_events = list(agy_drv.launch(acp_harness.spec("agy")).events())
    assert not any(isinstance(e, ReadyEvent) for e in handshake_events)
    assert acp_harness.events_named("prompt") == []
    h_done = handshake_events[-1]
    assert isinstance(h_done, RunDone) and h_done.error is not None
    assert h_done.error[0] == "host_error"

    # 2. Malformed stdout mid-run fails closed with host_error instead of ignoring garbage lines.
    acp_harness.log_file.unlink(missing_ok=True)
    acp_harness.configure(
        {
            "modes": {
                "currentModeId": "default",
                "availableModes": [{"id": "default", "name": "Default"}],
            },
            "steps": [
                {"type": "malformed_stdout", "line": "{broken-json-line"},
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "Should not succeed."},
                    },
                },
            ],
        }
    )
    mid_events = list(agy_drv.launch(acp_harness.spec("agy")).events())
    mid_done = mid_events[-1]
    assert isinstance(mid_done, RunDone) and mid_done.summary is None
    assert mid_done.error is not None and mid_done.error[0] == "host_error"


def test_missing_terminal_event_with_zero_exit_fails_runner(acp_harness: FakeAcpHarness):
    acp_harness.install("agy")
    acp_harness.configure(
        {
            "modes": {
                "currentModeId": "default",
                "availableModes": [{"id": "default", "name": "Default"}],
            },
            "steps": [
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "agent_thought_chunk",
                        "content": {"type": "text", "text": "Halfway..."},
                    },
                },
                {"type": "crash", "exit_code": 0},
            ],
        }
    )
    runner = Runner()
    runner.submit("write", "PDSS", 1, lambda: "write PDSS", selection=RunSelection(provider="agy"))
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        view = runner.view()
        if view is not None and view["status"] != "running":
            break
        time.sleep(0.02)
    else:
        raise AssertionError("run did not settle")
    assert view["status"] == "failed"
    assert view["error"]["reason"] == "host_exit"
    assert view["host_outcome"]["reason"] == "host_exit"


def test_reversed_same_name_completions_with_missing_raw_output_keep_pairing_unknown(
    acp_harness: FakeAcpHarness,
):
    acp_harness.install("agy")
    acp_harness.configure(
        {
            "modes": {
                "currentModeId": "default",
                "availableModes": [{"id": "default", "name": "Default"}],
            },
            "steps": [
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "tc-1",
                        "title": "mcp__groundly_page__submit_questions",
                        "name": "mcp__groundly_page__submit_questions",
                        "status": "in_progress",
                    },
                },
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "tc-2",
                        "title": "mcp__groundly_page__submit_questions",
                        "name": "mcp__groundly_page__submit_questions",
                        "status": "in_progress",
                    },
                },
                {
                    "type": "write_outcome",
                    "lines": [
                        json.dumps(
                            {
                                "execution_id": "exec-first",
                                "tool": "submit_questions",
                                "is_error": False,
                                "result": {"accepted": [{"index": 0, "id": 101}], "rejected": []},
                            }
                        ),
                        json.dumps(
                            {
                                "execution_id": "exec-second",
                                "tool": "submit_questions",
                                "is_error": False,
                                "result": {
                                    "accepted": [],
                                    "rejected": [{"index": 0, "reason": "bad", "detail": "nope"}],
                                },
                            }
                        ),
                    ],
                },
                # Complete tc-2 BEFORE tc-1, both with rawOutput=None.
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
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "tc-1",
                        "status": "completed",
                        "rawOutput": None,
                    },
                },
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

    # 1. Direct AcpDriver never pops same-name rows from outcome_file to fabricate per-call outputs.
    handle = AcpDriver(acp_driver.PROFILES["agy"]).launch(acp_harness.spec("agy"))
    events = list(handle.events())
    tool_ends = [e for e in events if isinstance(e, ToolEnd)]
    assert tool_ends == [
        ToolEnd("tc-2", "submit_questions", None, False),
        ToolEnd("tc-1", "submit_questions", None, False),
    ]

    # 2. Runner records the one authoritative gate write from outcome_file with unknown call pairing.
    runner = Runner()
    runner.submit("write", "PDSS", 1, lambda: "write PDSS", selection=RunSelection(provider="agy"))
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        view = runner.view()
        if view is not None and view["status"] != "running":
            break
        time.sleep(0.02)
    else:
        raise AssertionError("run did not settle")
    assert view["status"] == "done"
    assert len(view["gate_writes"]) == 1
    assert view["gate_writes"][0]["execution_id"] == "exec-first"
    assert view["gate_writes"][0]["call_id"] is None
    assert view["gate_writes"][0]["accepted_count"] == 1
    assert view["steps"].count("1 stored, 0 rejected") == 1


def test_cross_protocol_execution_id_pairs_only_exact_match(acp_harness: FakeAcpHarness):
    acp_harness.install("agy")
    acp_harness.configure(
        {
            "modes": {
                "currentModeId": "default",
                "availableModes": [{"id": "default", "name": "Default"}],
            },
            "steps": [
                {
                    "type": "session_update",
                    "update": {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "tc-1",
                        "title": "mcp__groundly_page__submit_questions",
                        "name": "mcp__groundly_page__submit_questions",
                        "status": "in_progress",
                    },
                },
                {
                    "type": "write_outcome",
                    "lines": [
                        json.dumps(
                            {
                                "execution_id": "exec-other",
                                "tool": "submit_questions",
                                "is_error": False,
                                "result": {"accepted": [99], "rejected": []},
                            }
                        ),
                        json.dumps(
                            {
                                "execution_id": "exec-match",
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
                        "_meta": {"execution_id": "exec-match"},
                    },
                },
            ],
        }
    )

    handle = AcpDriver(acp_driver.PROFILES["agy"]).launch(acp_harness.spec("agy"))
    events = list(handle.events())
    tool_ends = [e for e in events if isinstance(e, ToolEnd)]
    assert tool_ends == [
        ToolEnd("tc-1", "submit_questions", {"accepted": [42], "rejected": []}, False)
    ]


def test_id_fallback_discovered_ids_and_updated_config_options_on_model_set(
    acp_harness: FakeAcpHarness,
):
    acp_harness.install("codex", "codex-acp")
    codex_drv = AcpDriver(acp_driver.PROFILES["codex"])

    # 1. Host config options without `category` still resolve by profile default IDs
    #    (`model` / `reasoning_effort`) during both discover() and launch().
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
                    "id": "model",
                    "name": "Model",
                    "currentValue": "gpt-5",
                    "options": [
                        {"value": "gpt-5", "name": "GPT 5"},
                        {"value": "gpt-5-mini", "name": "GPT 5 Mini"},
                    ],
                },
                {
                    "type": "select",
                    "id": "reasoning_effort",
                    "name": "Reasoning Effort",
                    "currentValue": "medium",
                    "options": [
                        {"value": "low", "name": "Low"},
                        {"value": "high", "name": "High"},
                    ],
                },
            ],
        }
    )
    info = codex_drv.discover(acp_harness.path_env)
    assert info.default_model == "gpt-5"
    assert info.models == [
        ModelInfo(id="gpt-5", label="GPT 5", efforts=["low", "high"]),
        ModelInfo(id="gpt-5-mini", label="GPT 5 Mini", efforts=["low", "high"]),
    ]

    acp_harness.log_file.unlink(missing_ok=True)
    ok_events = list(
        codex_drv.launch(acp_harness.spec("codex", model="gpt-5", effort="high")).events()
    )
    assert isinstance(ok_events[-1], RunDone) and ok_events[-1].error is None
    assert [
        (c["config_id"], c["value"]) for c in acp_harness.events_named("set_config_option")
    ] == [
        ("model", "gpt-5"),
        ("reasoning_effort", "high"),
    ]

    # 2. _discovered_ids resolves an option that had `category` during discover() even if
    #    launch() omits `category` and uses a non-default ID.
    acp_harness.log_file.unlink(missing_ok=True)
    base_codex = acp_driver.PROFILES["codex"]
    custom_base = dataclasses.replace(
        base_codex,
        default_effort_config_id="unused_fallback_effort",
        qualifications=(),
    )
    custom_fp = custom_base.config_fingerprint()
    custom_profile = dataclasses.replace(
        custom_base,
        qualifications=tuple(
            dataclasses.replace(q, config_fingerprint=custom_fp) for q in base_codex.qualifications
        ),
    )
    custom_drv = AcpDriver(custom_profile)
    acp_harness.configure(
        {
            "modes": {
                "currentModeId": "read-only",
                "availableModes": [{"id": "read-only", "name": "Read Only"}],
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
                    "id": "discovered_effort",
                    "name": "Discovered Effort",
                    "category": "thought_level",
                    "currentValue": "low",
                    "options": [{"value": "high", "name": "High"}],
                },
            ],
        }
    )
    custom_drv.discover(acp_harness.path_env)
    acp_harness.configure(
        {
            "modes": {
                "currentModeId": "read-only",
                "availableModes": [{"id": "read-only", "name": "Read Only"}],
            },
            "config_options": [
                {
                    "type": "select",
                    "id": "model",
                    "name": "Model",
                    "currentValue": "gpt-5",
                    "options": [{"value": "gpt-5", "name": "GPT 5"}],
                },
                {
                    "type": "select",
                    "id": "discovered_effort",
                    "name": "Discovered Effort",
                    "currentValue": "low",
                    "options": [{"value": "high", "name": "High"}],
                },
            ],
        }
    )
    discovered_events = list(
        custom_drv.launch(acp_harness.spec("codex", model="gpt-5", effort="high")).events()
    )
    assert isinstance(discovered_events[-1], RunDone) and discovered_events[-1].error is None
    assert [(c["config_id"], c["value"]) for c in acp_harness.events_named("set_config_option")][
        -1
    ] == ("discovered_effort", "high")

    # 3. Updated config_options returned by set_config_option(model=...) constrain subsequent effort.
    acp_harness.log_file.unlink(missing_ok=True)
    acp_harness.configure(
        {
            "modes": {
                "currentModeId": "read-only",
                "availableModes": [{"id": "read-only", "name": "Read Only"}],
            },
            "config_options": [
                {
                    "type": "select",
                    "id": "model",
                    "name": "Model",
                    "category": "model",
                    "currentValue": "gpt-5",
                    "options": [
                        {"value": "gpt-5", "name": "GPT 5"},
                        {"value": "gpt-5-mini", "name": "GPT 5 Mini"},
                    ],
                },
                {
                    "type": "select",
                    "id": "reasoning_effort",
                    "name": "Reasoning Effort",
                    "currentValue": "low",
                    "options": [
                        {"value": "low", "name": "Low"},
                        {"value": "high", "name": "High"},
                    ],
                },
            ],
            "set_config_option_response": [
                {
                    "type": "select",
                    "id": "model",
                    "name": "Model",
                    "category": "model",
                    "currentValue": "gpt-5-mini",
                    "options": [
                        {"value": "gpt-5", "name": "GPT 5"},
                        {"value": "gpt-5-mini", "name": "GPT 5 Mini"},
                    ],
                },
                {
                    "type": "select",
                    "id": "reasoning_effort",
                    "name": "Reasoning Effort",
                    "currentValue": "low",
                    "options": [{"value": "low", "name": "Low"}],
                },
            ],
        }
    )
    constrained_events = list(
        codex_drv.launch(acp_harness.spec("codex", model="gpt-5-mini", effort="high")).events()
    )
    assert not any(isinstance(e, ReadyEvent) for e in constrained_events)
    assert acp_harness.events_named("prompt") == []
    assert [
        (c["config_id"], c["value"]) for c in acp_harness.events_named("set_config_option")
    ] == [("model", "gpt-5-mini")]
    done = constrained_events[-1]
    assert isinstance(done, RunDone) and done.error is not None
    assert done.error[0] == "invalid_selection"


async def test_acp_client_defers_permission_violation_until_after_return(
    acp_harness: FakeAcpHarness,
):
    from acp import schema

    emitted: list[Any] = []
    client = _AcpClient(acp_harness.spec("codex"), emitted.append)
    resp = await client.request_permission(
        "sess-1",
        schema.ToolCallUpdate(tool_call_id="perm-1", title="Bash"),
        [schema.PermissionOption(option_id="deny-1", name="Deny", kind="reject_once")],
    )
    assert resp == schema.RequestPermissionResponse(
        outcome=schema.AllowedOutcome(option_id="deny-1")
    )
    assert emitted == []
    await asyncio.sleep(0)
    assert emitted == [AuditViolation("Bash", "denied")]


def test_permission_denial_flushes_response_before_audit_violation_and_runner_teardown(
    acp_harness: FakeAcpHarness, monkeypatch: pytest.MonkeyPatch
):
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
            "steps": [
                {
                    "type": "request_permission",
                    "tool_call": {
                        "toolCallId": "perm-bash",
                        "name": "Bash",
                        "title": "Bash",
                        "rawInput": {"command": "id"},
                    },
                    "options": [
                        {"optionId": "allow-1", "name": "Allow once", "kind": "allow_once"},
                        {"optionId": "deny-1", "name": "Reject once", "kind": "reject_once"},
                    ],
                },
                {"type": "hang"},
            ],
        }
    )

    timeline: list[str] = []
    orig_send = acp_driver._StrictStdioTransport.send

    async def slow_response_send(self: Any, message: dict[str, Any]) -> None:
        is_perm_resp = (
            "id" in message
            and "method" not in message
            and isinstance(message.get("result"), dict)
            and "outcome" in message["result"]
        )
        if is_perm_resp:
            assert "violation_emitted" not in timeline
            assert "stop_called" not in timeline
            await asyncio.sleep(0.05)
            assert "violation_emitted" not in timeline
            assert "stop_called" not in timeline
        await orig_send(self, message)
        if is_perm_resp:
            timeline.append("send_flushed")

    monkeypatch.setattr(acp_driver._StrictStdioTransport, "send", slow_response_send)

    orig_launch = AcpDriver.launch

    def traced_launch(self: AcpDriver, spec: RunSpec):
        handle = orig_launch(self, spec)
        orig_events = handle.events
        orig_stop = handle.stop

        def traced_events():
            for ev in orig_events():
                if isinstance(ev, AuditViolation):
                    timeline.append("violation_emitted")
                yield ev

        def traced_stop():
            timeline.append("stop_called")
            return orig_stop()

        monkeypatch.setattr(handle, "events", traced_events)
        monkeypatch.setattr(handle, "stop", traced_stop)
        return handle

    monkeypatch.setattr(AcpDriver, "launch", traced_launch)

    runner = Runner()
    runner.submit(
        "write", "PDSS", 1, lambda: "write PDSS", selection=RunSelection(provider="codex")
    )
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        view = runner.view()
        if view is not None and view["status"] != "running":
            break
        time.sleep(0.02)
    else:
        raise AssertionError("run did not settle")

    assert view["status"] == "failed"
    assert view["error"]["reason"] == "isolation_violation"
    assert view["isolation_result"] == {"status": "violated", "denied": ["Bash"], "unasked": []}
    assert timeline.index("send_flushed") < timeline.index("violation_emitted")
    assert timeline.index("violation_emitted") < timeline.index("stop_called")
    perm_logs = {
        entry["tool_call_id"]: entry["response"]["outcome"]
        for entry in acp_harness.events_named("permission_response")
    }
    assert perm_logs["perm-bash"] == {"outcome": "selected", "optionId": "deny-1"}


def test_handshake_option_errors_and_malformed_stdout_on_launch_stop_before_prompt(
    acp_harness: FakeAcpHarness,
):
    acp_harness.install("codex", "codex-acp", "agy")
    codex_drv = AcpDriver(acp_driver.PROFILES["codex"])
    agy_drv = AcpDriver(acp_driver.PROFILES["agy"])

    # 1. set_session_mode fails with RequestError -> host_error before prompt.
    acp_harness.configure(
        {
            "modes": {
                "currentModeId": "auto",
                "availableModes": [
                    {"id": "auto", "name": "Auto"},
                    {"id": "read-only", "name": "Read Only"},
                ],
            },
            "set_session_mode_error": "mode switch refused",
        }
    )
    mode_err_events = list(codex_drv.launch(acp_harness.spec("codex")).events())
    assert not any(isinstance(e, ReadyEvent) for e in mode_err_events)
    assert acp_harness.events_named("prompt") == []
    mode_done = mode_err_events[-1]
    assert isinstance(mode_done, RunDone) and mode_done.error is not None
    assert mode_done.error[0] == "host_error"
    assert "mode switch refused" in mode_done.error[1]

    # 2. set_config_option fails with RequestError -> host_error before prompt.
    acp_harness.log_file.unlink(missing_ok=True)
    acp_harness.configure(
        {
            "modes": {
                "currentModeId": "read-only",
                "availableModes": [{"id": "read-only", "name": "Read Only"}],
            },
            "config_options": [
                {
                    "type": "select",
                    "id": "model",
                    "name": "Model",
                    "category": "model",
                    "currentValue": "gpt-5",
                    "options": [{"value": "gpt-5", "name": "GPT 5"}],
                }
            ],
            "set_config_option_error": "model locked",
        }
    )
    cfg_err_events = list(codex_drv.launch(acp_harness.spec("codex", model="gpt-5")).events())
    assert not any(isinstance(e, ReadyEvent) for e in cfg_err_events)
    assert acp_harness.events_named("prompt") == []
    cfg_done = cfg_err_events[-1]
    assert isinstance(cfg_done, RunDone) and cfg_done.error is not None
    assert cfg_done.error[0] == "host_error"
    assert "model locked" in cfg_done.error[1]

    # 3. malformed_stdout_on_launch fails cleanly before prompt for both discover() and launch().
    acp_harness.log_file.unlink(missing_ok=True)
    acp_harness.configure({"malformed_stdout_on_launch": "not-json-banner {{{"})
    with pytest.raises(RunError) as disc_exc:
        agy_drv.discover(acp_harness.path_env)
    assert disc_exc.value.reason == "incompatible_host"

    launch_err_events = list(agy_drv.launch(acp_harness.spec("agy")).events())
    assert not any(isinstance(e, ReadyEvent) for e in launch_err_events)
    assert acp_harness.events_named("prompt") == []
    launch_done = launch_err_events[-1]
    assert isinstance(launch_done, RunDone) and launch_done.error is not None
    assert launch_done.error[0] == "host_error"
    assert "malformed ACP output" in launch_done.error[1]


def test_fourth_fixture_discovery_launch_queue_and_default_model_capability(
    acp_harness: FakeAcpHarness, monkeypatch: pytest.MonkeyPatch
):
    body = f"#!{sys.executable}\n{_FAKE_ACP_SRC}"
    _link, _real, cli_meta = fake_acp_helpers.install_bundle_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        cli_name="fourth-cli",
        bundle_id="dev.groundly.test.fourth",
        body=body,
    )
    base_fourth = acp_driver.AcpProfile(
        id="fourth-fixture",
        label="Fourth Fixture",
        cli_name="fourth-cli",
        adapter_bin=None,
        adapter_package=None,
        cli_args=(),
        target_mode="default",
        skill_delivery="prompt_prefix",
        supports_default_model=True,
    )
    qualified_fourth = fake_acp_helpers.qualify_profile(base_fourth, host_cli=cli_meta)
    acp_harness.install("claude", "claude-agent-acp")
    claude_qualified = next(p for p in fake_acp_helpers.baseline_profiles() if p.id == "claude")
    # Build qualified registry with fourth-fixture FIRST, then claude, then unqualified codex.
    claude_meta = acp_harness._installed_meta["claude"]
    claude_adp_meta = acp_harness._installed_meta["claude-agent-acp"]
    claude_qualified = fake_acp_helpers.qualify_profile(
        claude_qualified, host_cli=claude_meta, adapter=claude_adp_meta
    )
    codex_unqualified = acp_driver.PROFILES["codex"]
    fake_acp_helpers.apply_test_profiles(
        monkeypatch, (qualified_fourth, claude_qualified, codex_unqualified)
    )

    acp_harness.configure(
        {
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
                    "currentValue": "unconfirmed-default",
                    "options": [{"value": "f-1", "name": "Fourth 1"}],
                },
                {
                    "type": "select",
                    "id": "thought_level",
                    "name": "Thought Level",
                    "category": "thought_level",
                    "currentValue": "low",
                    "options": [{"value": "low", "name": "Low"}],
                },
            ],
        }
    )

    providers, reason = run_providers.discover_providers()
    assert reason is None
    assert [p.id for p in providers] == ["fourth-fixture", "claude", "codex"]
    assert [p.available for p in providers] == [True, True, False]
    assert providers[0].supports_default_model is True
    assert providers[0].default_model is None
    assert providers[2].reason == "no_host"

    # Unknown default_model rejects explicit effort when model=None, but allows omitted model+effort.
    with pytest.raises(RunError) as bad_effort:
        run_providers.resolve_driver(
            RunSelection(provider="fourth-fixture", model=None, effort="low")
        )
    assert (bad_effort.value.reason, bad_effort.value.status) == ("invalid_selection", 400)

    # Queue + launch with omitted selection uses first registered profile (fourth-fixture), then explicit fourth-fixture.
    runner = Runner()
    first = runner.submit("write", "PDSS", 1, lambda: "write first")
    second = runner.submit(
        "grade",
        "PDSS",
        None,
        lambda: "grade second",
        selection=RunSelection(provider="fourth-fixture", model="f-1", effort="low"),
    )
    assert first["selection"]["provider"] == "fourth-fixture"
    assert second["selection"]["provider"] == "fourth-fixture"
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        view = runner.view()
        if view is not None and view["id"] == second["id"] and view["status"] != "running":
            break
        time.sleep(0.02)
    else:
        raise AssertionError("fourth fixture queue did not settle")
    assert runner.view()["status"] == "done"

    # Explicit supports_default_model=False is preserved even if host confirms currentValue.
    strict_base = dataclasses.replace(base_fourth, qualifications=(), supports_default_model=False)
    strict_fourth = fake_acp_helpers.qualify_profile(strict_base, host_cli=cli_meta)
    fake_acp_helpers.apply_test_profiles(monkeypatch, (strict_fourth,))
    with acp_driver._CACHE_LOCK:
        acp_driver._DISCOVERY_CACHE.clear()
    acp_harness.configure(
        {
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
                    "currentValue": "f-1",
                    "options": [{"value": "f-1", "name": "Fourth 1"}],
                }
            ],
        }
    )
    strict_providers, strict_reason = run_providers.discover_providers()
    assert strict_reason is None
    assert strict_providers[0].default_model == "f-1"
    assert strict_providers[0].supports_default_model is False

    with pytest.raises(RunError) as omitted_model_err:
        run_providers.resolve_driver(RunSelection(provider="fourth-fixture", model=None))
    assert (omitted_model_err.value.reason, omitted_model_err.value.status) == (
        "invalid_selection",
        400,
    )
    with pytest.raises(RunError) as direct_launch_err:
        AcpDriver(strict_fourth).launch(acp_harness.spec("fourth-fixture", model=None))
    assert (direct_launch_err.value.reason, direct_launch_err.value.status) == (
        "invalid_selection",
        400,
    )
    resolved_drv, _ = run_providers.resolve_driver(
        RunSelection(provider="fourth-fixture", model="f-1")
    )
    assert resolved_drv.id == "fourth-fixture"

    with pytest.raises(ValueError):
        acp_driver.validate_profile_id("claude\n")


def test_corrupt_xml_info_plist_fails_closed_as_incompatible_host(acp_harness: FakeAcpHarness):
    body = f"#!{sys.executable}\n{_FAKE_ACP_SRC}"
    _link, real_cli, cli_meta = fake_acp_helpers.install_bundle_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        cli_name="agy",
        bundle_id="dev.groundly.test.agy",
        body=body,
    )
    qualified = fake_acp_helpers.qualify_profile(acp_driver.PROFILES["agy"], host_cli=cli_meta)
    plist_path = real_cli.parents[1] / "Info.plist"
    for bad_plist in (
        b"<?xml version='1.0'?><plist><dict><key>CFBundleIdentifier</key>",
        b"not valid plist at all",
    ):
        plist_path.write_bytes(bad_plist)
        with pytest.raises(RunError) as disc_exc:
            AcpDriver(qualified).discover(acp_harness.path_env)
        assert (disc_exc.value.reason, disc_exc.value.status) == ("incompatible_host", 503)
        with pytest.raises(RunError) as launch_exc:
            AcpDriver(qualified).launch(acp_harness.spec("agy"))
        assert (launch_exc.value.reason, launch_exc.value.status) == ("incompatible_host", 503)


def test_verify_npm_package_skips_esm_dist_package_json_without_name(
    acp_harness: FakeAcpHarness,
):
    body = f"#!{sys.executable}\n{_FAKE_ACP_SRC}"
    _cli_link, _cli_real, cli_meta = fake_acp_helpers.install_bundle_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        cli_name="claude",
        bundle_id="dev.groundly.test.claude",
        body=body,
    )
    _adp_link, real_adp, adp_meta = fake_acp_helpers.install_npm_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        package_name="@agentclientprotocol/claude-agent-acp",
        bin_name="claude-agent-acp",
        body=body,
        version="1.2.3",
        entrypoint_relpath="dist/index.js",
    )
    dist_pkg_json = real_adp.parent / "package.json"
    dist_pkg_json.write_text(json.dumps({"type": "module"}), encoding="utf-8")

    qualified = fake_acp_helpers.qualify_profile(
        acp_driver.PROFILES["claude"], host_cli=cli_meta, adapter=adp_meta
    )
    acp_harness.configure(
        {
            "config_options": [
                {
                    "type": "select",
                    "id": "model",
                    "name": "Model",
                    "category": "model",
                    "currentValue": "sonnet-4",
                    "options": [{"value": "sonnet-4", "name": "Sonnet 4"}],
                }
            ]
        }
    )
    info = AcpDriver(qualified).discover(acp_harness.path_env)
    assert info.available is True
    assert [m.id for m in info.models or []] == ["sonnet-4"]

    # Root package.json verification still enforces version, bin target equality, and entrypoint_relpath.
    root_pkg_json = real_adp.parents[1] / "package.json"
    orig_root_pkg = root_pkg_json.read_text(encoding="utf-8")
    decoy_bin = real_adp.parent / "other.js"
    decoy_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    try:
        for bad_root in (
            {
                "name": "@agentclientprotocol/claude-agent-acp",
                "version": "9.9.9",
                "bin": {"claude-agent-acp": "./dist/index.js"},
            },
            {
                "name": "@agentclientprotocol/claude-agent-acp",
                "version": "1.2.3",
                "bin": {"claude-agent-acp": "./dist/other.js"},
            },
            {
                "name": "@other/pkg",
                "version": "1.2.3",
                "bin": {"claude-agent-acp": "./dist/index.js"},
            },
        ):
            root_pkg_json.write_text(json.dumps(bad_root), encoding="utf-8")
            with pytest.raises(RunError) as bad_meta:
                AcpDriver(qualified).discover(acp_harness.path_env)
            assert bad_meta.value.reason == "incompatible_host"
    finally:
        root_pkg_json.write_text(orig_root_pkg, encoding="utf-8")

    # A symlinked dist/package.json must also fail closed rather than being skipped or followed.
    dist_pkg_json.unlink()
    dist_pkg_json.symlink_to(root_pkg_json)
    with pytest.raises(RunError) as sym_exc:
        AcpDriver(qualified).discover(acp_harness.path_env)
    assert sym_exc.value.reason == "incompatible_host"


def test_production_qualification_records_match_profile_fingerprints():
    for profile in acp_driver.ACP_PROFILES:
        expected_fp = profile.config_fingerprint()
        platforms = {record.platform for record in profile.qualifications}
        assert platforms == {"darwin", "linux"}
        for record in profile.qualifications:
            assert record.profile_id == profile.id
            assert record.result == "passed"
            assert record.enforces_isolation is True
            assert record.config_fingerprint == expected_fp
            if record.host_cli.sha256 is not None:
                assert acp_driver._SHA256_RE.fullmatch(record.host_cli.sha256)
            assert (record.adapter is not None) == (profile.adapter_bin is not None)
            if record.adapter is not None and record.adapter.sha256 is not None:
                assert acp_driver._SHA256_RE.fullmatch(record.adapter.sha256)


def test_path_based_qualification_survives_cli_and_adapter_updates_while_rejecting_spoofs(
    acp_harness: FakeAcpHarness,
):
    body = f"#!{sys.executable}\n{_FAKE_ACP_SRC}"
    _cli_link, cli_real, _cli_meta = fake_acp_helpers.install_bundle_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        cli_name="claude",
        bundle_id="dev.groundly.test.claude",
        body=body,
        version="2.1.339",
    )
    _adp_link, adp_real, _adp_meta = fake_acp_helpers.install_npm_binary(
        acp_harness.root,
        acp_harness.bin_dir,
        package_name="@agentclientprotocol/claude-agent-acp",
        bin_name="claude-agent-acp",
        body=body,
        version="0.115.1",
    )
    prod_claude = acp_driver.PROFILES["claude"]
    first = AcpDriver(prod_claude).discover(acp_harness.path_env)
    assert first.available is True

    # Simulate an upstream auto-update changing both the CLI binary hash and npm adapter version.
    cli_real.write_text(body + "\n# auto-updated cli 2.1.340\n", encoding="utf-8")
    cli_real.chmod(0o755)
    pkg_json = adp_real.parents[1] / "package.json"
    orig_pkg = pkg_json.read_text(encoding="utf-8")
    pkg_json.write_text(
        json.dumps(
            {
                "name": "@agentclientprotocol/claude-agent-acp",
                "version": "0.116.0",
                "bin": {"claude-agent-acp": "./bin/claude-agent-acp"},
            }
        ),
        encoding="utf-8",
    )
    updated = AcpDriver(prod_claude).discover(acp_harness.path_env)
    assert updated.available is True

    # Still rejects wrong npm package name and world-writable executable permissions.
    pkg_json.write_text(
        json.dumps(
            {
                "name": "@evil/fake-adapter",
                "version": "0.116.0",
                "bin": {"claude-agent-acp": "./bin/claude-agent-acp"},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(RunError) as bad_name:
        AcpDriver(prod_claude).discover(acp_harness.path_env)
    assert bad_name.value.reason == "incompatible_host"
    pkg_json.write_text(orig_pkg, encoding="utf-8")

    cli_real.chmod(0o777)
    try:
        with pytest.raises(RunError) as world_writable:
            AcpDriver(prod_claude).discover(acp_harness.path_env)
        assert world_writable.value.reason == "incompatible_host"
    finally:
        cli_real.chmod(0o755)


def test_codex_subprocess_env_disables_user_configured_mcp_servers_without_leaking_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    (codex_home / "config.toml").write_text(
        """
[mcp_servers.groundly]
command = "groundly"
args = ["mcp"]
env = { TOKEN = "super-secret" }

[mcp_servers.railway]
url = "https://example.invalid/mcp"

[mcp_servers.groundly_page]
command = "python"
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.delenv("CODEX_CONFIG", raising=False)

    env = acp_driver.build_subprocess_env(acp_driver.PROFILES["codex"], "/usr/bin")
    raw = env.get("CODEX_CONFIG")
    assert isinstance(raw, str)
    assert "super-secret" not in raw
    parsed = json.loads(raw)
    assert parsed == {
        "mcp_servers": {
            "groundly": {"enabled": False},
            "railway": {"enabled": False},
        }
    }
