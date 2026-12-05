# AgentDriver Interface & ACP Experimental Branch Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Refactor Groundly's page runner onto a driver-agnostic `AgentDriver` interface with a neutral internal `RunEvent` IR, implement one `AcpDriver` (`agent-client-protocol>=1.1`) across `claude`, `codex`, and `agy` in audit mode, and enforce per-flow tool scoping + outcome capture inside Groundly's stdio MCP server.

**Architecture:** `groundly/web/driver.py` defines the `RunEvent` IR, `RunSpec`, `RunHandle`, and `AgentDriver` protocol consumed by `Runner`, `Steps`, and `StreamTracker` (`groundly/web/runs.py`) without altering the browser SSE contract. `groundly/web/acp_driver.py` implements `AcpDriver` over `asyncio.create_subprocess_exec(..., start_new_session=True)` + `acp.connect_to_agent(..., use_unstable_protocol=True)` with per-agent hardening profiles (`claude`, `codex`, `agy`) and audit-mode permission/tool tracking. `groundly/mcp/page_flow.py` generalizes `page_map.py` to enforce `map`/`write`/`grade` tool allowlists, subject locking, and a `0600` JSONL outcome side-channel for agents (such as `agy`) that emit `raw_output=None`.

**Tech Stack:** Python 3.11+, FastAPI, FastMCP, `agent-client-protocol>=1.1`, Pydantic v2, pytest, ruff, pyrefly, import-linter, Svelte 5, `openapi-typescript`, `vite-plus` (`vp`).

**Spec:** `docs/superpowers/specs/2026-12-05-acp-agent-driver-design.md`

## Global Constraints

- Experimental branch `exp/acp-agent-driver` only; never commit to `main`; do not amend Decisions 55/57 in `docs/groundly-spec.md`.
- Zero API keys and zero LLM clients in Groundly (Decision 37).
- `groundly/web/` pulls in zero ML or retrieval modules (`test_importing_web_app_pulls_in_no_ml_or_retrieval` and `lint-imports` client layer boundary).
- Browser SSE wire contract (`snapshot`, `queue`, `phase`, `delta`, `step`, `done`) stays unchanged; `Steps`, `map_written`, `map_conflict`, and `accepted`/`rejected` derive strictly from Groundly tool outcomes (or `outcome_file`), never model prose.
- Every spawned ACP process uses `start_new_session=True`, `limit=10_000_000`, and `use_unstable_protocol=True`; Stop/timeout/shutdown calls `conn.cancel` (2 s grace) then `os.killpg` (`SIGTERM` → 5 s → `SIGKILL`).
- Audit mode: deny non-Groundly `request_permission` (`[audit] Denied <tool>`), log unasked non-Groundly tool execution (`[audit] Unasked tool: <tool>`), never abort the run on audit violations.

## Review Focus

1. Grouped `SessionConfigSelectGroup` options in ACP `config_options` must flatten cleanly into `ModelInfo` / effort lists without `AttributeError` (Task 3).
2. Malformed, empty, or missing lines in `outcome_file` when an ACP agent emits `raw_output=None` must degrade cleanly (`output=None`) without crashing the run (Task 3).
3. Idempotent double-`stop()` and a hanging `conn.cancel()` must still escalate to `os.killpg` and reap grandchild processes (Task 3).
4. Cross-subject `get_page` URIs and multi-subject `list_subjects` results in `write` flow must be refused/filtered to the locked subject (Task 1).
5. Stale/unknown saved `"agy"` or model/effort choices in browser `localStorage` (Task 5) or `POST /api/subjects/{subject}/runs` (Task 4) must prompt reselection or return `400`/`503`.

## File Structure

- **Create:** `groundly/mcp/page_flow.py`, `groundly/web/driver.py`, `groundly/web/acp_driver.py`, `tests/mcp/test_page_flow.py`, `tests/web/test_driver_runner.py`, `tests/web/fake_acp.py`, `tests/web/test_acp_driver.py`
- **Modify:** `pyproject.toml`, `uv.lock`, `groundly/mcp/page_map.py`, `groundly/cli/mcp.py`, `groundly/web/schemas.py`, `groundly/web/run_flows.py`, `groundly/web/run_providers.py`, `groundly/web/runs.py`, `tests/web/conftest.py`, `tests/web/test_runs.py`, `tests/web/test_app.py`, `web/openapi.json`, `web/src/lib/api/schema.d.ts`, `web/src/lib/run-selection.svelte.ts`, `web/src/lib/components/ProviderMark.svelte`, `web/src/lib/__tests__/run-selection.test.ts`, `groundly/web/static/page.js`, `groundly/web/static/page.css`
- **Remove (ACP-only branch):** `groundly/web/codex_app.py`, `groundly/web/codex_run.py`, `tests/web/fake_codex.py`, `tests/web/test_codex.py`, `tests/web/test_codex_run.py`

---

### Task 1: Flow-Scoped Stdio MCP & Outcome Side-Channel

**Files:**
- Create: `groundly/mcp/page_flow.py`
- Modify: `groundly/mcp/page_map.py:1-43`, `groundly/cli/mcp.py:21-75`
- Test: `tests/mcp/test_page_flow.py`

**Interfaces:**
- Consumes: `groundly.mcp.server` (`mcp`, `SERVER_INSTRUCTIONS`, `parse_citation_uri`, `outline`, `get_page`, `search`, `submit_tree`, `list_subjects`, `progress`, `topic`, `submit_questions`, `review_answers`), `groundly.core.subject.Subject`
- Produces:
  - `FLOW_TOOLS: dict[Literal["map", "write", "grade"], tuple[str, ...]]`
  - `PageFlowMiddleware(flow: Literal["map", "write", "grade"], subject: str, outcome_file: Path | None = None)`
  - `create_page_flow_server(flow: Literal["map", "write", "grade"], subject: str, outcome_file: Path | None = None) -> FastMCP`
  - `groundly mcp` options `--page-flow`, `--page-subject`, `--page-outcome-file` (preserving `--page-map-subject` as an alias for `--page-flow map --page-subject <subject>`)

- [ ] **Step 1: Write failing tests for `PageFlowMiddleware` and CLI flags in `tests/mcp/test_page_flow.py`**

```python
import json
import os
import stat
from pathlib import Path
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from typer.testing import CliRunner

from groundly.cli import app
from groundly.mcp.page_flow import FLOW_TOOLS, create_page_flow_server


def test_flow_tool_surfaces_match_spec(tmp_path):
    assert FLOW_TOOLS == {
        "map": ("outline", "get_page", "search", "submit_tree"),
        "write": ("list_subjects", "progress", "topic", "search", "get_page", "submit_questions"),
        "grade": ("review_answers", "get_page"),
    }


async def test_write_flow_locks_subjects_and_filters_list_subjects(seeded_two_subjects, tmp_path):
    outcome = tmp_path / "outcomes.jsonl"
    srv = create_page_flow_server("write", "os", outcome_file=outcome)
    async with Client(srv) as client:
        tools = {t.name for t in await client.list_tools()}
        assert tools == set(FLOW_TOOLS["write"])
        listed = await client.call_tool("list_subjects", {})
        assert [row["subject"] for row in listed.data] == ["os"]
        with pytest.raises(ToolError, match="selected subject"):
            await client.call_tool("progress", {"subject": "net"})
        with pytest.raises(ToolError, match="selected subject"):
            await client.call_tool("get_page", {"uri": "groundly://net/slides.pdf#page=1"})
    rows = [json.loads(line) for line in outcome.read_text().splitlines()]
    assert rows[0]["tool"] == "list_subjects" and rows[0]["is_error"] is False
    assert (os.stat(outcome).st_mode & 0o777) == 0o600


async def test_map_flow_injects_if_unmapped_and_grade_locks_subject(seeded_two_subjects):
    map_srv = create_page_flow_server("map", "os")
    grade_srv = create_page_flow_server("grade", "os")
    async with Client(map_srv) as mc, Client(grade_srv) as gc:
        assert {t.name for t in await gc.list_tools()} == {"review_answers", "get_page"}
        with pytest.raises(ToolError, match="selected subject"):
            await gc.call_tool("review_answers", {"subject": "net"})
        res = await mc.call_tool("submit_tree", {"subject": "os", "tree": []})
        assert res.data is not None  # if_unmapped=True forwarded to submit_tree


def test_cli_mcp_validates_page_flow_flags(monkeypatch, tmp_path):
    runner = CliRunner()
    bad = runner.invoke(app, ["mcp", "--http", "--page-flow", "write", "--page-subject", "os"])
    assert bad.exit_code == 1 and "stdio" in bad.stderr
    missing_subj = runner.invoke(app, ["mcp", "--page-flow", "write"])
    assert missing_subj.exit_code == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/mcp/test_page_flow.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'groundly.mcp.page_flow'`).

- [ ] **Step 3: Implement `groundly/mcp/page_flow.py`, update `page_map.py` and `cli/mcp.py`**

  - In `groundly/mcp/page_flow.py`: define `FLOW_TOOLS`, `PageFlowMiddleware(flow, subject, outcome_file=None)`, and `create_page_flow_server(flow, subject, outcome_file=None) -> FastMCP`. Subject-check `get_page` via `parse_citation_uri`, subject-check `outline`/`search`/`submit_tree`/`progress`/`topic`/`submit_questions`/`review_answers`, inject `if_unmapped=True` for `map` `submit_tree`, filter `list_subjects` result rows to `entry.get("subject") == self.subject` on `write`, and append `{tool, is_error, result}` JSONL lines (mode `0600`) to `outcome_file` on tool completion (catching `ToolError` to log `is_error: True` before re-raising).
  - In `groundly/mcp/page_map.py`: delegate `create_page_map_server(subject)` to `create_page_flow_server("map", subject)` and alias `PageMapMiddleware` if existing tests import it.
  - In `groundly/cli/mcp.py`: add hidden options `page_flow: str | None = None`, `page_subject: str | None = None`, `page_outcome_file: Path | None = None` alongside `page_map_subject`. Validate `(page_flow is None) == (page_subject is None)` (unless `page_map_subject` is set), refuse `--http`, validate `Subject(target)` + flow in `FLOW_TOOLS`, pass `page_run=True` to `ActivityMiddleware` and `ForwardMiddleware`, and instantiate `create_page_flow_server(flow, target, page_outcome_file)`.

- [ ] **Step 4: Run MCP tests to verify pass**

Run: `uv run pytest tests/mcp/ -v`
Expected: PASS across `test_page_flow.py`, `test_forward.py`, and `test_mcp_server.py`.

- [ ] **Step 5: Commit**

```bash
git add groundly/mcp/page_flow.py groundly/mcp/page_map.py groundly/cli/mcp.py tests/mcp/test_page_flow.py
git commit -m "feat(mcp): add flow-scoped stdio server and outcome side-channel"
```

---

### Task 2: `AgentDriver` Protocol, Neutral `RunEvent` IR & Driver-Agnostic `Runner`

**Files:**
- Create: `groundly/web/driver.py`, `tests/web/test_driver_runner.py`
- Modify: `groundly/web/run_flows.py:1-41`, `groundly/web/runs.py:1-1109`

**Interfaces:**
- Consumes: `groundly.web.schemas` (`ProviderId`, `RunSelection`, `ModelInfo`, `ProviderInfo`), `groundly.web.run_flows._TOOLS`, `_skill_path`
- Produces:
  - `groundly/web/driver.py`: `ReadyEvent`, `DeltaBlockStart`, `DeltaChunk`, `ToolStart`, `ToolEnd`, `AuditViolation`, `RunDone`, `RunEvent`, `RunFault`, `RunSpec`, `RunHandle`, `AgentDriver`
  - `groundly/web/run_flows.py`: `flow_tools(kind: str) -> frozenset[str]` (bare tool names without `mcp__groundly__`)
  - `groundly/web/runs.py`: `Steps.feed(event: RunEvent) -> list[tuple[str, bool]]`, `StreamTracker.feed(event: RunEvent) -> list[PhaseEvent | DeltaEvent]`, `Runner(mcp_url: str | None = None, resolver: Callable[[RunSelection], tuple[AgentDriver, str]] | None = None)`

- [ ] **Step 1: Write failing tests for `RunEvent`, `Steps`, `StreamTracker`, and `Runner` in `tests/web/test_driver_runner.py`**

```python
import asyncio, os, stat, threading
from pathlib import Path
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
from groundly.web.runs import PhaseEvent, Runner, Steps, StreamTracker
from groundly.web.schemas import RunSelection


class StubHandle:
    def __init__(self, events_fn):
        self._events_fn = events_fn
        self.stopped = False
        self.spec: RunSpec | None = None

    def events(self):
        return self._events_fn(self.spec)

    def stop(self):
        self.stopped = True

    def alive(self):
        return False

    def wait(self):
        return 0

    def stderr_tail(self, max_bytes: int = 500):
        return ""


class StubDriver:
    id = "claude"
    label = "Claude Code"

    def __init__(self, events_fn):
        self.handle = StubHandle(events_fn)

    def discover(self, path_env: str): ...
    def launch(self, spec: RunSpec):
        self.handle.spec = spec
        return self.handle


def test_steps_and_tracker_consume_neutral_ir_and_audit_events():
    steps, tracker = Steps(), StreamTracker()
    assert tracker.feed(ReadyEvent()) == [PhaseEvent("thinking", None)]
    evs = tracker.feed(DeltaBlockStart("thinking")) + tracker.feed(
        DeltaChunk("thinking", "pondering")
    )
    assert evs[-1].channel == "thinking" and evs[-1].text == "pondering"
    assert steps.feed(ToolStart("c1", "submit_questions", {"questions": [{}, {}]})) == [
        ("Submitting 2 questions", False)
    ]
    assert steps.feed(
        ToolEnd("c1", "submit_questions", {"accepted": [1], "rejected": [{}]}, False)
    ) == [("1 stored, 1 rejected", True)]
    assert steps.feed(AuditViolation("Bash", "denied")) == [("[audit] Denied Bash", False)]
    assert steps.feed(AuditViolation("run_command", "ran_unasked")) == [
        ("[audit] Unasked tool: run_command", False)
    ]


def test_runner_drives_stub_driver_and_cleans_outcome_file(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    seen_outcome: list[tuple[Path, int]] = []

    def emit(spec: RunSpec):
        seen_outcome.append((spec.outcome_file, os.stat(spec.outcome_file).st_mode & 0o777))
        yield ReadyEvent()
        yield ToolStart("1", "submit_tree", {})
        yield ToolEnd("1", "submit_tree", {"accepted": True}, False)
        yield RunDone(summary="Mapped 2 topics.", error=None)

    driver = StubDriver(emit)
    runner = Runner(resolver=lambda _sel: (driver, os.environ.get("PATH", "")))
    runner.submit("map", "os", None, lambda: "prompt", selection=RunSelection(provider="claude"))
    # Poll runner.view() up to 2s until status != "running"
    settled = runner.view()
    assert settled is not None and settled["status"] == "done"
    assert settled["map_written"] is True and settled["summary"] == "Mapped 2 topics."
    assert seen_outcome[0][1] == 0o600 and not seen_outcome[0][0].exists()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/web/test_driver_runner.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'groundly.web.driver'`).

- [ ] **Step 3: Implement `groundly/web/driver.py`, `flow_tools` in `run_flows.py`, and refactor `groundly/web/runs.py`**

  - Create `groundly/web/driver.py` with `RunEvent` dataclasses, `RunFault`, `RunSpec`, `RunHandle`, and `AgentDriver` (importing `ProviderId` from `groundly.web.schemas` in Task 3, or defining `ProviderId = Literal["claude", "codex", "agy"]` in `schemas.py`).
  - Add `flow_tools(kind: str) -> frozenset[str]` to `groundly/web/run_flows.py` returning bare tool names.
  - Refactor `groundly/web/runs.py`:
    - `Steps.feed(event: RunEvent)` handles `ToolStart`, `ToolEnd`, and `AuditViolation`.
    - `StreamTracker.feed(event: RunEvent)` handles `ReadyEvent`, `DeltaBlockStart`, `DeltaChunk`, `ToolStart`, and `ToolEnd`.
    - `Runner` accepts an optional `resolver` (defaulting to `run_providers.resolve_driver`), creates a `0600` temp `outcome_file` per run (`tempfile.NamedTemporaryFile(prefix="groundly-outcomes-", suffix=".jsonl", delete=False)` + `os.chmod(..., 0o600)`), removes it in `_read`'s `finally`, drives `driver.launch(spec)` / `handle.events()`, and calls `handle.stop()` on `stop()`, 20-minute timeout, or `shutdown()`. Leave a minimal shim in `run_providers.py` if needed only until Task 3 replaces it, or keep `app.py` working without ML imports.

- [ ] **Step 4: Run `test_driver_runner.py` to verify pass**

Run: `uv run pytest tests/web/test_driver_runner.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add groundly/web/driver.py groundly/web/run_flows.py groundly/web/runs.py tests/web/test_driver_runner.py
git commit -m "refactor(web): decouple Runner onto AgentDriver protocol and RunEvent IR"
```

---

### Task 3: `AcpDriver`, Per-Agent Profiles, Discovery, Audit Mode & Provider Registry

**Files:**
- Modify: `pyproject.toml:13-32`, `uv.lock`, `groundly/web/schemas.py:289-309`, `groundly/web/run_providers.py:1-198`
- Create: `groundly/web/acp_driver.py`, `tests/web/fake_acp.py`, `tests/web/test_acp_driver.py`
- Remove: `groundly/web/codex_app.py`, `groundly/web/codex_run.py`, `tests/web/fake_codex.py`, `tests/web/test_codex.py`, `tests/web/test_codex_run.py`

**Interfaces:**
- Consumes: `groundly.web.driver` (`AgentDriver`, `RunHandle`, `RunSpec`, `RunEvent`, `RunFault`, `ProviderId`), `acp` (`connect_to_agent`, `Client`, `PROTOCOL_VERSION`, `schema`)
- Produces:
  - `groundly/web/acp_driver.py`: `AcpProfile`, `PROFILES: dict[ProviderId, AcpProfile]`, `AcpDriver`, `AcpRunHandle`
  - `groundly/web/run_providers.py`: `DRIVERS: tuple[AgentDriver, ...]`, `discover_providers() -> tuple[list[ProviderInfo], str | None]`, `resolve_driver(selection: RunSelection) -> tuple[AgentDriver, str]` (returning `(driver, path_env)` and raising `RunError` on unknown/unavailable provider, model, or effort)

- [ ] **Step 1: Add `"agent-client-protocol>=1.1"` to `pyproject.toml`, sync `uv.lock`, and define `ProviderId = Literal["claude", "codex", "agy"]` on `RunSelection.provider` and `ProviderInfo.id` in `groundly/web/schemas.py`**

Run: `uv add "agent-client-protocol>=1.1"` and verify `uv run python -c "import acp; print(acp.PROTOCOL_VERSION)"` prints `1`.

- [ ] **Step 2: Write failing tests in `tests/web/fake_acp.py` and `tests/web/test_acp_driver.py`**

Build `tests/web/fake_acp.py` (an executable Python `acp.Agent` using `acp.run_agent`, scripted by JSON/env vars, supporting `--version` / scripted error exit / sleeping child PID recording for `os.killpg` tests). Test in `tests/web/test_acp_driver.py`:
  1. `test_discover_flattens_grouped_and_flat_config_options_and_skips_failed_cache` — `SessionConfigOptionSelect` with `SessionConfigSelectGroup` for `model` and `thought_level` (`reasoning_effort` vs `thought_level` vs `effort`); failed probe is not cached and succeeds on retry.
  2. `test_profile_hardening_and_skill_injection_per_provider` — verifies `claude` sends `_meta.claudeCode.options` (`settingSources=[]`, `tools=[]`, `strictMcpConfig=True`, `persistSession=False`, `permissionMode="default"`) + `SystemPrompt`; `codex` sets mode `"read-only"` + `groundly_page` MCP server; `agy` spawns `--include-default-customizations=false --sandbox` + `field_meta.antigravity.systemPrompt.append`.
  3. `test_streaming_and_raw_output_none_falls_back_to_outcome_file` — `AgentThoughtChunk` + `AgentMessageChunk` + `ToolCallStart` + `ToolCallProgress(status="completed", raw_output=None)` reads valid JSONL from `spec.outcome_file`, while malformed/empty lines in `outcome_file` degrade gracefully to `output=None` without raising.
  4. `test_audit_mode_denies_other_permissions_and_flags_unasked_tools` — `request_permission` allows `groundly_page` allowlisted tools, denies `Bash` (`AuditViolation("Bash", "denied")`), ignores `guardian_assessment:*`, and emits `AuditViolation("run_command", "ran_unasked")` without aborting `RunDone`.
  5. `test_stop_cancels_and_kills_process_group_idempotently` — hanging `conn.cancel()` + double `handle.stop()` reaps both agent and spawned grandchild `sleep` PID via `os.killpg`.
  6. `test_auth_error_maps_to_host_error` — `Authentication required` maps to `RunDone(error=("host_error", ...))` naming the cause.

- [ ] **Step 3: Run test to verify it fails**

Run: `uv run pytest tests/web/test_acp_driver.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'groundly.web.acp_driver'`).

- [ ] **Step 4: Implement `groundly/web/acp_driver.py`, update `run_providers.py` + `runs.py`, and remove legacy native drivers**

  - Implement `AcpProfile`, `PROFILES`, `AcpDriver`, and `AcpRunHandle` in `groundly/web/acp_driver.py` matching Spec §2 and §3 (`outcome_file` fallback parser tolerating empty/malformed lines, category-based `config_options` parsing flattening `SessionConfigSelectGroup`, `start_new_session=True`, `limit=10_000_000`, `use_unstable_protocol=True`, direct adapter lookup preferring `claude-agent-acp`/`codex-acp` on `PATH` before `npx -y ...`, idempotent `stop()` with `conn.cancel` 2 s grace + `os.killpg` `SIGTERM`/`SIGKILL`).
  - Replace `AGENTS` in `groundly/web/run_providers.py` with `DRIVERS = (AcpDriver(PROFILES["claude"]), AcpDriver(PROFILES["codex"]), AcpDriver(PROFILES["agy"]))`; run cold `discover()` across drivers concurrently via `ThreadPoolExecutor`; cache per `(driver.id, executable, stat_identity)` on success only.
  - Wire `Runner` to use `run_providers` directly, and remove `groundly/web/codex_app.py`, `groundly/web/codex_run.py`, `tests/web/fake_codex.py`, `tests/web/test_codex.py`, and `tests/web/test_codex_run.py`.

- [ ] **Step 5: Run ACP driver and MCP tests to verify pass**

Run: `uv run pytest tests/web/test_acp_driver.py tests/web/test_driver_runner.py tests/mcp/ -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add -A pyproject.toml uv.lock groundly/web/ tests/web/
git commit -m "feat(web): implement AcpDriver across claude, codex, and agy in audit mode"
```

---

### Task 4: Rewire Existing Web Run & Route Tests to Fake ACP

**Files:**
- Modify: `tests/web/conftest.py:1-270`, `tests/web/test_runs.py`, `tests/web/test_app.py`

**Interfaces:**
- Consumes: `tests/web/fake_acp.py`, `groundly.web.acp_driver.AcpDriver`, `groundly.web.runs.Runner`
- Produces: Fake-ACP-backed fixtures in `tests/web/conftest.py` replacing `FakeClaude` while preserving all REST/SSE route, queue, Stop, timeout, Tailscale-revocation, and isolation-import assertions in `test_runs.py` and `test_app.py`.

- [ ] **Step 1: Update `tests/web/conftest.py` to provide `fake_acp` on `PATH` (shimming `claude`, `claude-agent-acp`, `codex`, `codex-acp`, `agy`)**

Preserve the ergonomic scripting API (`script(...)`, `calls()`, `pids()`, `SLEEP`, `WAIT:<path>`) backed by `tests/web/fake_acp.py` so route/queue tests in `test_app.py` and `test_runs.py` run zero real CLIs.

- [ ] **Step 2: Update `tests/web/test_runs.py` and `tests/web/test_app.py` from legacy `claude -p` / `FakeClaude` assumptions to `AgentDriver` / `AcpDriver` contracts**

Update assertions checking argv/stream-json directly to verify `RunSpec` / `RunEvent` / SSE frames / `audit` steps / `agy` provider discovery and `POST /api/subjects/{subject}/runs` validation (including `400` on invalid `"agy"` model/effort and `503` when `"agy"` is unavailable), keeping `test_importing_web_app_pulls_in_no_ml_or_retrieval` untouched and passing.

- [ ] **Step 3: Run full `tests/web/` suite**

Run: `uv run pytest tests/web/ -v`
Expected: PASS (0 failures, 0 skipped assertions).

- [ ] **Step 4: Commit**

```bash
git add tests/web/conftest.py tests/web/test_runs.py tests/web/test_app.py
git commit -m "test(web): rewire runner and app tests to AgentDriver and fake ACP"
```

---

### Task 5: OpenAPI Schema, Svelte Frontend (`agy`), Bundle Build & Full Verification Gate

**Files:**
- Modify: `web/openapi.json`, `web/src/lib/api/schema.d.ts`, `web/src/lib/run-selection.svelte.ts:1-15`, `web/src/lib/components/ProviderMark.svelte:1-30`, `web/src/lib/__tests__/run-selection.test.ts`, `groundly/web/static/page.js`, `groundly/web/static/page.css`

**Interfaces:**
- Consumes: `groundly.web.schemas.ProviderId` (`"claude" | "codex" | "agy"`) via `groundly.web.openapi`
- Produces: Updated `schema.d.ts`, `"agy"` support in `runSelection` + `ProviderMark.svelte`, rebuilt `page.{js,css}` bundle.

- [ ] **Step 1: Regenerate OpenAPI JSON and TypeScript API types**

Run: `uv run python -m groundly.web.openapi && pnpm --dir web run gen:api`
Verify `tests/web/test_openapi.py` passes: `uv run pytest tests/web/test_openapi.py -v`.

- [ ] **Step 2: Write failing frontend tests for `"agy"` in `web/src/lib/__tests__/run-selection.test.ts`**

Assert `providerLabel("agy") === "Antigravity"`, `selectionLabel({ provider: "agy", model: null, effort: null }) === "Antigravity · Provider default · Default"`, persistence round-trip of `"agy"` in `localStorage`, and `issue(providers)` returning `"provider_unavailable"` / `"invalid_selection"` when a saved `"agy"` choice disappears or its model/effort no longer matches.

- [ ] **Step 3: Run frontend tests to verify failure**

Run: `pnpm --dir web run test`
Expected: FAIL (`providerLabel("agy")` undefined / `isProvider("agy")` false).

- [ ] **Step 4: Update `run-selection.svelte.ts` and `ProviderMark.svelte`, then rebuild static bundle**

  - In `web/src/lib/run-selection.svelte.ts`: add `agy: "Antigravity"` to `PROVIDER_LABELS` and include `id === "agy"` in `isProvider`.
  - In `web/src/lib/components/ProviderMark.svelte`: import `Sparkles` from `@lucide/svelte` and render `<Sparkles {size} class="shrink-0" aria-hidden="true" />` in the fallback branch when `provider === "agy"` (keep `/static/providers/{provider}.svg` with `onerror` fallback).
  - Run `pnpm --dir web run build` to regenerate `groundly/web/static/page.js` and `groundly/web/static/page.css`.

- [ ] **Step 5: Run full automated verification gate**

Run:
```bash
uv run pytest && uv run ruff check && uv run pyrefly check && uv run lint-imports && pnpm --dir web run check && pnpm --dir web run test
```
Expected: Every command exits `0` with zero failures.

- [ ] **Step 6: Commit**

```bash
git add web/openapi.json web/src/ groundly/web/static/page.js groundly/web/static/page.css
git commit -m "feat(web): add agy provider to OpenAPI schema and Svelte UI"
```

- [ ] **Step 7: Manual real-work evaluation (after automated gates pass)**

Start `uv run groundly start` on `exp/acp-agent-driver` with a disposable subject and run `map`, `write`, and `grade` on each of `claude`, `codex`, and `agy` to inspect gate results, `[audit]` steps, and wall time before deciding what to promote to `main`.
