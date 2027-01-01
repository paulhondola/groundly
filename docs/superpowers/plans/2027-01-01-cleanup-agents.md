# `cleanup-agents` — Clean up the bridge, the sandbox, the relay, telemetry and their tests: Implementation Plan

> **For agentic workers:** run this plan with `/servo-deliver`. Steps use checkbox (`- [ ]`) syntax for tracking. Do one task at a time. Read **Global Constraints** before any of them.

**Goal:** The bridge and the sandbox start through one shared function, and their tests no longer repeat each other or test the fake agent itself. Behavior stays the same.

**Architecture:** `groundly_telemetry/service.py` gets a context manager that does everything a private service does before and after it serves. Each service keeps its token, its `uvicorn.Config` and its server class, so telemetry needs no uvicorn. Shared test helpers move to `tests/bridge/harness.py`, `tests/serving.py` and `tests/sandbox/service.py`.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, uvicorn, OpenTelemetry, pytest. No dependency is added.

**Spec:** [Code cleanup](../specs/2027-01-01-code-cleanup-design.md), Must items 4 to 6 and A to D · [Findings](../specs/2027-01-01-code-cleanup-findings-agents.md), AG-1 to AG-17

**Card:** cleanup-agents, #249

**Rule files changed:** none

**Shared code:** `feat/backup-restore` (#122, PR 244): the `workspace` and `macos` rows of `JOBS` in `tooling/ci_jobs.py`; keep both sides' entries. `fix/cancel-frozen-rag` (#182): `FixedWorker` in `tests/worker.py`, where it has added `stops`, `stopped` and `stop_now`, and `tooling/ci_jobs.py` if its table test asks for it. `feat/engine-choice` (#112, only a plan so far): `tooling/ci_jobs.py`, if its table test asks for it. PRs 203 and 225, `fix/run-error-kind`, `feat/material-reader` and `feat/semantic-chunking` share nothing.

**Lands after:** none

**Approved runs:** none. No task starts a real agent or uses a real sign-in.

**Removed guards and accepted limits:**

- Guard: the upgrade of a `traces.db` without the column `links`, in `_ensure_schema` of `packages/telemetry/src/groundly_telemetry/sqlite.py`, Task 3. Today: the first write of spans adds the column. After this change: a development file last written before 14 December 2026 stores no more spans, without a message, until it is deleted. With such a file Settings also lists no new agent calls, and new calls and jobs show no times, because `TraceReader.activity`, `call_times` and `job_times` read the same file. No study data is in traces. Spec: orders the removal, in finding AG-4, which names that spans are no longer stored; it doesn't name this effect on the page.
- Limit: nothing tests the fake agent by itself any more, Task 4. Today: `tests/relay/test_fake_agent.py` fails when the fake asks outside its default mode, makes a call it was refused, doesn't report that call as `failed`, doesn't exit with 70 when a prompt lacks an argument, stops ignoring a cancel when told to ignore it, names a call again on a later update, puts a name on a permission request that is meant to have none, or cuts a long printed line. After this change: such a fault shows only if a bridge or run test depends on it, and is harder to place. Some faults would stay hidden, because the test that uses the fake would still pass. For example: if the fake stopped ignoring a cancel, `test_a_stop_kills_an_agent_that_ignores_cancel` and `test_leaving_the_app_ends_every_run` would still pass without testing the kill. If it named a call again, `test_a_call_keeps_its_name_when_later_updates_leave_it_out` would still pass without testing that the bridge remembers the name. If it put a foreign name on a permission request that is meant to have none, `test_a_permission_request_for_a_call_with_no_name_is_foreign` would still pass without testing a request with no name. If it cut a long printed line to under 1 MB, the `two-megabytes` case in `tests/bridge/test_session.py` would still pass without testing the size limit. Spec: orders the deletion, in finding AG-3, which names the first four losses; it counts the other four, the ones in these examples, as covered.

**Paul's part:** none.

## Findings checked again

All 17 findings were compared with `7c52b903`, which holds #117, and still hold. Line numbers below are from that commit. Three are done slightly differently, and the PR says so:

- **AG-3** also takes `tests/fake_agent.py` out of the `py (mcp)` row of `tooling/ci_jobs.py`, because nothing there uses it afterwards.
- **AG-6** turns `checked`, `renewing` and `signed_in` into one function, because all three replace fields of a fake's launch.
- **AG-10** puts the shared builder and fixture in `tests/bridge/test_profiles.py`. `test_codex.py` imports from there already, so no new file or table entry is needed.

One finding is new, in code that #117 added:

- **AG-18 merge:** `test_a_usage_reading_gets_no_token_no_tool_and_no_prompt` (`tests/bridge/test_usage.py:246-262`) repeats `test_a_reading_gets_no_token_no_tool_and_no_prompt` (`tests/bridge/test_options.py:117-133`) for the other reading. One test with two cases.

## Global Constraints

- Work from the repository root on `feat/cleanup-agents`. Read `AGENTS.md`, its three rule files, and the spec's "How a card works" and "What holds for every card" first.
- Nothing in `services/sandbox/src/groundly_sandbox/` changes except `__main__.py`. In `services/bridge/src/groundly_bridge/` only `__main__.py`, `session.py`, `options.py`, `codex.py` and `profiles.py` change. No check in the sandbox policy, the launch or the bridge goes.
- Leave RAG's `__main__.py` and `tests/rag/test_presets.py` alone: `cleanup-rag` moves RAG. `write_port` and `exit_at_eof` therefore stay public in `groundly_telemetry.service`.
- Change no `pyproject.toml`, `uv.lock`, OpenAPI file, page file, MCP tool or description, rule file or spec.
- One commit per finding. Never put a deletion and a merge in one commit. Put "AG-n" in the subject. Add no co-author line.
- **Prove before deleting or merging.** Where a task has a *Break* line: make that one-line change in the source, run the named test, see it fail for that reason, and undo the change with `git diff` showing it is gone. If the test still passes, keep the old test or move its assertion first. Write into the commit message: `Covered by <test>, which failed when <what was broken>.` The PR lists these.
- A merged test keeps every input and every assertion of its parts.
- Comments state intent, never history. No line is longer than 100 characters.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`. Never run the full suite. Where a step names two or more `pytest` commands, run them at the same time.
- Never open, read or write `~/.groundly`, and never stop a process you didn't start.
- The **checks** of a task are:
  ```sh
  uv run --locked --all-packages ruff check src apps packages services tests
  uv run --locked ruff format --check .
  uv run --locked --all-packages pyrefly check
  uv run --locked --all-packages lint-imports --no-cache
  ```

---

### Task 1: One start-up for the bridge and the sandbox (AG-1)

**Files:**
- Modify: `packages/telemetry/src/groundly_telemetry/service.py`
- Modify: `services/bridge/src/groundly_bridge/__main__.py`
- Modify: `services/sandbox/src/groundly_sandbox/__main__.py`
- Test: `tests/integration/test_rag_orphan.py`, `tests/telemetry/test_service.py`

**Interfaces:**
- Produces: `private_port(service: str, traces_db: Path) -> Iterator[socket.socket]`, a `@contextmanager` in `groundly_telemetry.service`.

- [x] **Step 1: Pin today's behavior.** In `tests/integration/test_rag_orphan.py`:
  - Let `PARENT` start the module named in `sys.argv[1]`, with `GROUNDLY_RAG_TOKEN`, `GROUNDLY_BRIDGE_TOKEN` and `GROUNDLY_SANDBOX_TOKEN` all set to `t`. Rename the test to `test_a_service_exits_when_core_dies_uncleanly` and parametrize it over `groundly_rag`, `groundly_bridge` and `groundly_sandbox`. Its steps and limits stay.
  - Add `test_a_service_takes_its_token_first_and_reports_its_port_before_its_app_is_built`, parametrized over `("groundly_bridge", "GROUNDLY_BRIDGE_TOKEN")` and `("groundly_sandbox", "GROUNDLY_SANDBOX_TOKEN")`. It starts a script with `GROUNDLY_HOME` in `tmp_path` that imports `<module>.__main__`, replaces its `create_app` with a function that prints the `token` it was given and `os.environ.get(<token variable>)` and then raises `SystemExit(0)`, and calls `main()`. Use `Popen` with three pipes and keep stdin open until the process has ended: `communicate` closes it first, which would stop the service. Assertions:
    - With the variable set to `t`: the exit code is 0, stdout is exactly one line of digits, and stderr holds `t None`. So the port was written although the app was never built, and the token was gone from the environment.
    - Without the variable: the exit code isn't 0 and stdout is empty. So the token is taken before anything is reported.

  Run `uv run --locked pytest tests/integration/test_rag_orphan.py -q`. Expected: all pass on today's code. Commit.
- [x] **Step 2: Write the failing test** `test_a_private_port_is_reported_first_and_closed_last` in `tests/telemetry/test_service.py`. Run it in a subprocess, never in pytest's own process: `exit_at_eof` would see the end of pytest's stdin and stop pytest. The script wraps `service.shutdown_tracing` so that, after the real one, it prints `socket open` or `socket closed` by `sock.fileno()`. Then, inside `with service.private_port("probe", Path(sys.argv[1])) as sock:`, it prints `stray`, records a span with `traced("op")`, prints `recorded` with `flush=True` and sleeps for 60 s. The test reads the port from the first line of stdout and connects to it. Then it reads stderr until the line `recorded`, for at most 15 s, and keeps what it read. Only then does it close stdin, and it waits up to 15 s for the end. The port is reported before the body of the `with` runs, so closing stdin at the port would stop the script too early. `recorded` arrives on stderr, because descriptor 1 points there by then. Assertions: exit code 0; nothing more on stdout; `stray` and `socket open` on stderr; the database holds the span `op` of the service `probe`. Run it. Expected: FAIL, no `private_port`.
- [x] **Step 3: Write `private_port`.** Move `_on_signal` with its docstring into `service.py`. The order is fixed:
  ```python
  @contextmanager
  def private_port(service: str, traces_db: Path) -> Iterator[socket.socket]:
      """..."""
      out = os.dup(1)
      os.dup2(2, 1)
      sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
      sock.bind(("127.0.0.1", 0))
      sock.listen()
      try:
          write_port(out, sock.getsockname()[1])
          setup_logging()
          setup_tracing(service, traces_db)
          try:
              signal.signal(signal.SIGTERM, _on_signal)
              exit_at_eof(sys.stdin.buffer)
              yield sock
          finally:
              shutdown_tracing()
      finally:
          with contextlib.suppress(OSError):
              sock.close()
  ```
  The docstring says: a private service's loopback socket, with its port reported to Core, logging and tracing set up, and its end tied to Core's; take the token before, and build the app inside. Import the three set-up functions from `groundly_telemetry`. The module's docstring names the start-up too. Import no web framework or uvicorn.
- [x] **Step 4: Use it.** In both `__main__.py`, `main` takes the token with `os.environ.pop` first, then opens `with private_port("groundly-bridge", home() / "traces.db") as sock:` (the sandbox: `"groundly-sandbox"`, with `root = home()` before it), and inside builds its `uvicorn.Config` and serves with `sockets=[sock]`. Unchanged: every `Config` argument with its comment, `timeout_graceful_shutdown=1`, the bridge's `_Server` with `handle_exit`, the sandbox's `closed=[root]`. `create_app` stays a global name of each module, because `tests/linux_bridge.py` and `_SERVICE` in `tests/bridge/test_signin.py` replace it there. Remove what is unused.
- [x] **Step 5: Run** at the same time:
  ```sh
  uv run --locked pytest tests/telemetry/test_service.py tests/rag/test_lifeline.py tests/rag/test_presets.py tests/sandbox/test_app.py -q
  uv run --locked pytest tests/integration/test_rag_orphan.py "tests/integration/test_core_process.py::test_stopping_core_leaves_no_service" -q
  uv run --locked pytest tests/bridge/test_signin.py tests/bridge/test_codex_signin.py -q
  uv run --locked pytest tests/security/test_module_path.py -q
  ```
  *Break* each of these in turn and see the named test fail: close the socket before `shutdown_tracing()` (`test_a_private_port_is_reported_first_and_closed_last`); in the bridge, build the app before the `with` and, as a separate try, take the token inside the `with` (the `groundly_bridge` case of `test_a_service_takes_its_token_first_and_reports_its_port_before_its_app_is_built`, both times); leave out `exit_at_eof` (`test_a_service_exits_when_core_dies_uncleanly[groundly_bridge]` and `[groundly_sandbox]`).
- [x] **Step 6: Run the checks and commit** as `refactor(services): start the bridge and the sandbox through one function (AG-1)`.

### Task 2: One wait, one version and one offline relay (AG-2 and the small items)

**Files:**
- Modify: `services/bridge/src/groundly_bridge/session.py`, `services/bridge/src/groundly_bridge/options.py`
- Modify: `services/bridge/src/groundly_bridge/profiles.py`, `services/bridge/src/groundly_bridge/codex.py`
- Modify: `apps/mcp/src/groundly_mcp/__init__.py`, `packages/telemetry/src/groundly_telemetry/__init__.py`
- Test: existing ones

- [x] **Step 1: AG-2.** In `session.py` add a module function:
  ```python
  async def settled(work: Coroutine[Any, Any, _T], event: asyncio.Event) -> asyncio.Task[_T]:
      """`work`'s finished task. It was cancelled if `event` came first."""
      task = asyncio.create_task(work)
      waiting = asyncio.create_task(event.wait())
      try:
          await asyncio.wait([task, waiting], return_when=asyncio.FIRST_COMPLETED)
      finally:
          task.cancel()  # nothing, when it has finished
          waiting.cancel()
          await asyncio.gather(task, waiting, return_exceptions=True)
      return task
  ```
  `Run._check` awaits it with `self.checks.check(sign_in)` and `self._decided`, and raises the task's exception only if the task wasn't cancelled. `Reading._while_wanted` awaits it with `work` and `self._given_up`, raises `Unread(502, _GAVE_UP)` if the task was cancelled, else returns `task.result()`. Both keep their docstrings. Don't return `None` for "the event came first": a passed check returns `None` too. Name no agent in `session.py` or `options.py`; a test scans their source.
- [x] **Step 2: Run** at the same time:
  ```sh
  uv run --locked pytest tests/bridge/test_signin.py tests/bridge/test_codex_signin.py -q
  uv run --locked pytest tests/bridge/test_options.py tests/bridge/test_session.py tests/bridge/test_usage.py -q
  ```
  *Break:* leave out `task.cancel()`. `test_a_waiting_check_of_a_stopped_run_never_starts` or `test_a_stop_during_the_check` must fail. Commit.
- [x] **Step 3: The package's version.** Move `_version(package: Path) -> str | None` from `codex.py` to `profiles.py`, above `installed`, and import it in `codex.py`. `installed` becomes: `_version(_package_root(Path(launch.argv[0])))` inside a `try`, `None` on `OSError`, and the returned pair is `(launch.argv[0], version or "")`. The `OSError` stays caught, because `_package_root` reads files as well. Run `uv run --locked pytest tests/bridge/test_codex.py tests/bridge/test_profiles.py tests/bridge/test_app.py tests/bridge/test_options.py -q`. Commit as a small item of the findings list.
- [x] **Step 4: The relay and the docstring.** `_NotRunning.__init__` takes the offline server as `offline: FastMCP`, and `build_relay` passes the one it built. The first line of `groundly_telemetry/__init__.py` says `Local tracing for Core and its private services.` and the rest of that docstring stays. Run `uv run --locked pytest tests/relay/test_relay.py tests/relay/test_relay_names.py tests/relay/test_relay_socket.py -q`. Run the checks. Commit each file by itself.

### Task 3: No upgrade of an old `traces.db` (AG-4)

**Files:**
- Modify: `packages/telemetry/src/groundly_telemetry/sqlite.py` (`_ensure_schema`)
- Test: `tests/telemetry/test_tracing.py`

- [ ] **Step 1:** Replace `test_a_traces_db_from_phase_3_gains_the_links_column` with `test_spans_are_indexed_by_their_start(tmp_path)`: store one span as the other tests do, then assert that some index of `spans` covers `start_ns`, with the `pragma index_list` and `pragma index_info` lookup of the old test.
- [ ] **Step 2:** In `_ensure_schema` delete the `pragma table_info` line and the `alter table` branch. The table, its `links` column and the index stay.
- [ ] **Step 3:** Run `uv run --locked pytest tests/telemetry -q`. *Break:* leave out `create index`; the new test must fail. `test_links_are_stored` still covers the column. Run the checks. Commit as `refactor(telemetry): drop the upgrade of a traces.db without links (AG-4)`, and name the cost from the header in the message.

### Task 4: Delete the tests that others cover (AG-3, AG-12, AG-13)

**Files:**
- Delete: `tests/relay/test_fake_agent.py`
- Modify: `tests/bridge/test_session.py`, `tests/bridge/test_profiles.py`, `tests/relay/test_relay.py`, `tooling/ci_jobs.py`

- [ ] **Step 1: AG-3, first the assertion.** At the end of `test_a_run_calls_an_allowed_tool_through_the_socket_with_the_token` in `test_session.py` add `assert fake.seen()["permissions"] == ["selected"]`. *Break:* in `tests/fake_agent.py`, let `_call` set `allowed = True` for the form that isn't Codex; this test must fail. Commit.
- [ ] **Step 2: AG-3, then the file.** Delete `tests/relay/test_fake_agent.py`. In `tooling/ci_jobs.py` take `tests/fake_agent.py` out of the row `py (mcp)`. Leave the long line 42 of that file to `cleanup-tooling`. The spec asks for no proof here, because the file tests only the fake. The commit message names what is no longer tested, as the header's second bullet does, with the faults it names as hidden. Commit.
- [ ] **Step 3: AG-12.** Delete `test_a_profile_lacking_isolation_enforcement_is_rejected` and the comment above it, and the imports it leaves unused. *Break:* in `provider`, replace `if not profile.enforces_isolation:` with `if False:`; `tests/bridge/test_app.py::test_providers_lists_each_agent_with_its_cause` must fail. `docs/v2/parity.md` names only the v1 test, so it doesn't change. Commit.
- [ ] **Step 4: AG-13.** Delete `test_offline_search_has_the_servers_parameters`. *Break:* in `_offline`, rename the parameter `k` of `search` to `n`; `test_the_relay_lists_the_servers_tools` must fail. Commit.
- [ ] **Step 5: Run** at the same time, then the checks:
  ```sh
  uv run --locked pytest tests/bridge/test_session.py tests/bridge/test_profiles.py tests/bridge/test_app.py tests/relay -q
  uv run --locked pytest tests/architecture/test_ci_jobs.py tests/architecture/test_ci_table.py tests/architecture/test_parity_matrix.py -q
  ```

### Task 5: Merge the cases that run twice (AG-8, AG-9, AG-14, AG-15, AG-16, AG-18)

**Files:**
- Modify: `tests/bridge/test_session.py`, `tests/bridge/test_signin.py`, `tests/bridge/test_app.py`, `tests/bridge/test_options.py`, `tests/bridge/test_usage.py`, `tests/bridge/harness.py`
- Modify: `tests/sandbox/test_policy.py`

**Interfaces:**
- Produces: `failed_turn(code: int, data: object = None) -> dict` in `tests/bridge/harness.py`.

- [ ] **Step 1: AG-8.** `test_a_choice_refused_for_the_sign_in_says_so` becomes two rows of `test_a_choice_the_agent_does_not_take_sends_no_prompt`, with the model `OPUS`, no effort and `["model"]` asked: the error `{"code": -32000}` with `_SIGNED_OUT`, and `{"code": -32603, "data": {"errorKind": "rate_limit"}}` with `_LIMIT`. Ids: `signed out`, `at the limit`. A comment beside them says that a cause the bridge knows is kept, whatever its code. Remove the unused import `SIGNED_OUT`. *Break:* in `Run._set`, raise `_Fault(refused)`; both rows must fail. Commit.
- [ ] **Step 2: AG-9.** Move `_failed_turn` from `test_session.py` to `harness.py` as `failed_turn`, and use it in both files; the copy in `test_signin.py` goes. In `test_a_refused_sign_in_after_a_check` drop the parameter `with_check` with its unchecked cases: every fake is launched after a check, and the cause is `REFUSED`. *Break:* let Claude's `cause` in `profiles.py` answer the "refused" sentence without a check too; the `-32000` rows of `test_a_failed_turn_is_named_from_its_code_and_kind` (turn) and `test_a_refused_request_is_named_from_its_code_and_kind` (mode and prompt) must fail. Commit.
- [ ] **Step 3: AG-14.** Delete `test_a_second_start_of_one_run_is_refused`. At the end of `test_two_requests_for_one_run_start_it_once`, inside the `async with`, assert that a third `b.start()` answers 409. *Break:* let `refuse_taken` look only at `starting`; the new assertion must fail. Commit.
- [ ] **Step 4: AG-15.** Delete `test_another_protocol_version_fails_with_the_cause`. In `test_an_agent_that_answered_another_version_is_listed_unavailable`, keep the events of `b.run()` and assert that their types are `["ended"]`, that the outcome is `failed` and that the cause is the sentence the test already names. *Break:* let `cause_of` skip its version branch; the test must fail. Commit.
- [ ] **Step 5: AG-16.** Delete `test_denials_come_after_every_allowance`. `test_closed_folders_are_written_with_the_last_denials` launches with `read=["/opt/a"]`, `write=["/opt/b"]` and `deny=["/opt/course", "/opt/a/c"]`, and asserts that the closing request denies both and then the Groundly home, that `/opt/a/c` and the Groundly home are in the line that names `/opt/course`, and that this line comes after the last allowance. *Break:* in `policy.seatbelt_profile`, write the denials before the allowances; the test must fail. Undo it and check that `git diff` shows nothing in `policy.py`. Commit.
- [ ] **Step 6: AG-18.** In `test_options.py` parametrize `test_a_reading_gets_no_token_no_tool_and_no_prompt` by the reading, the fake's script, the config it sends, and how often the limit is asked for. Each case keeps its input of today:
  - `"options"`, `{"models": MODELS}` with the `MODELS` of `test_options.py` and no quota, `[["model", "opus"], ["model", "haiku"]]`, 0.
  - `"usage"`, `{"models": [model("opus", name="Opus 5"), model("sonnet", name="Sonnet")], "quota": {"pools": []}}`, which are the `MODELS` and `FULL` of `test_usage.py`, `[]`, 1.

  The fake is `Fake(tmp_path, **script)`, and the reading is `await getattr(b, what)()`. Read the count as `seen.get("quota_asked", 0)`, because the fake leaves the key out when it was never asked. Keep every assertion of both tests: the status 200, for `usage` the answer `{"pools": [], "update_command": None}`, no sandbox left, no MCP server, prompt or system prompt, the session options, no token in the launch, no request to Core, the process gone and its folder removed. Delete the copy in `test_usage.py` and its unused imports. *Break:* leave out `delete_sandbox` in `Reading._read`, then pass a system prompt in `UsageReading._ask`; the test must fail each time, the second time for `usage`. Commit.
- [ ] **Step 7: Run** at the same time, then the checks:
  ```sh
  uv run --locked pytest tests/bridge/test_session.py tests/bridge/test_app.py -q
  uv run --locked pytest tests/bridge/test_signin.py tests/bridge/test_options.py tests/bridge/test_usage.py tests/sandbox/test_policy.py -q
  ```

### Task 6: One copy of each bridge test helper (AG-6, AG-10)

**Files:**
- Modify: `tests/bridge/harness.py`, `tests/bridge/test_signin.py`, `tests/bridge/test_codex_signin.py`, `tests/bridge/test_codex.py`, `tests/bridge/test_real_codex.py`, `tests/bridge/test_profiles.py`

**Interfaces:**
- Produces, in `harness.py`:
  - `class Recorded`: a stand-in program's record, `record: Path`, with `entries(at: str = "start") -> list[dict]` and `async until(at: str = "start", count: int = 1) -> list[dict]`, as in `StandIn` today.
  - `launching(found: Fake, **change) -> Fake`: the same agent, with these fields of its launch replaced.
  - `class Passes(Checks)`: `async def check(self, sign_in, *, reading: bool = False) -> None`, which lets every sign-in through.
  - `ADAPTER_UNTESTED`, `CODEX_UNTESTED`: the two sentences, as in `test_codex.py`.
  - `span_rows(db: Path) -> list[str]`: every row of every table, as text.
- Produces, in `test_profiles.py`: `adapter_in(prefix: Path, package: str, version: str) -> Path`, and a fixture `home` for both agents.

- [ ] **Step 1: AG-6.** Move the helpers. `StandIn` and `Server` extend `Recorded`. `checked(x, claude)` becomes `launching(x, sign_in=claude.sign_in)`, `renewing(x, server, …)` becomes `launching(x, sign_in=server.sign_in, …)`, and `signed_in(x)` becomes `launching(x, sign_in=object())`; the three old functions go. Both `test_the_email_address_goes_nowhere` use `span_rows` and keep `assert spans` and everything else. No test case or assertion changes. Commit.
- [ ] **Step 2: AG-10.** `adapter_in` writes what both `install` functions write today: `lib/node_modules/<package>` with `dist/index.js`, its `package.json` (name, version, and a `bin` named after the last part of the package), `dist/package.json` of only `{"type": "module"}`, a `node` in `bin`, and the link to the entry in `bin`. It returns the package's folder. Claude's `install` adds its `claude`, and Codex's adds the nested Codex. The `home` fixture of `test_profiles.py` unsets both `CLAUDE_CONFIG_DIR` and `CODEX_HOME`; the one in `test_codex.py` goes, and `test_codex.py` and `test_codex_signin.py` import it from `test_profiles.py`. Commit.
- [ ] **Step 3: Run** at the same time, then the checks. Count the tests before and after this task with `uv run --locked pytest tests/bridge --collect-only -q | tail -1`: the number is the same.
  ```sh
  uv run --locked pytest tests/bridge/test_signin.py tests/bridge/test_codex_signin.py -q
  uv run --locked pytest tests/bridge/test_codex.py tests/bridge/test_profiles.py tests/bridge/test_usage.py -m "not slow" -q
  uv run --locked pytest tests/architecture/test_ci_table.py -q
  ```
  `test_real_codex.py` is skipped without `GROUNDLY_REAL_CODEX=1`. CI's `linux-sandbox` job runs it against a stand-in, without a real sign-in.

### Task 7: One way to serve an app, and one base for the worker doubles (AG-7, AG-11)

**Files:**
- Create: `tests/serving.py`
- Modify: `tests/bridge/harness.py`, `tests/bridge/test_options.py`, `tests/relay/test_relay_socket.py`, `tests/integration/test_run_scope.py`, `tests/runs.py`, `tests/worker.py`, `tooling/ci_jobs.py`

**Interfaces:**
- Produces, in `tests/serving.py`:
  - `serving(app, *, sock: socket.socket | None = None, force_exit: bool = False, **config) -> AsyncIterator[uvicorn.Server]`, an `@asynccontextmanager`.
  - `port_of(server: uvicorn.Server) -> int`.

- [ ] **Step 1: AG-7.** `serving` builds `Server(Config(app, log_level="warning", **config))`, serves in a task, with `sockets=[sock]` if one is given, and waits until the server has started. It asserts meanwhile that the task hasn't ended (`the server did not start`). It yields the server, and in a `finally` sets `should_exit` and `force_exit` and awaits the task. It doesn't close `sock`. Use it in:

  | File | Call |
  | --- | --- |
  | `harness.py`, `core` | `port=0, force_exit=True` |
  | `test_options.py`, instead of `served` | `port=0, lifespan="off", force_exit=True`; `served`'s docstring becomes a comment there |
  | `test_relay_socket.py`, instead of its own `serving` | the `http_app(path="/mcp")` of the server, with `host` and `port=0`, or `uds` |
  | `test_run_scope.py`, `_serving` | `sock=sock, timeout_keep_alive=60` |
  | `tests/runs.py`, `run_core` | `sock=sock, timeout_graceful_shutdown=1, timeout_keep_alive=60` |

  The last two still bind their own socket first, because Core needs its port, and close it at the end. Keep the name `_serving`, which `test_activity_http.py` imports. Keep the comments about the idle connection. In `run_core` Core still stops before the bridge, and the bridge before the sandbox. `tests/browser/conftest.py` keeps its own server.
- [ ] **Step 2:** In `tooling/ci_jobs.py` add `tests/serving.py` to `RUNS` and to the rows `py (mcp)` and `py (bridge)`. Run `uv run --locked pytest tests/architecture/test_ci_jobs.py tests/architecture/test_ci_table.py -q`, and add it to any other row the table test names. Commit.
- [ ] **Step 3: AG-11.** In `tests/worker.py` a base class `_Fixed(client, unavailable, state)` holds `now`, `on_idle`, the property `state`, `stop_if_idle` and a `use` that yields the client and maps its errors: a timeout is passed on, any other `httpx.TransportError` becomes `unavailable()`. `FixedWorker(client)` passes `RagUnavailable` and `"running"`, and keeps `mute`, `health`, `unload` and `shutdown`. `FixedService` keeps `answers`, `used`, `broken`, `hold` and `health`; its `use` records the work, waits for `hold`, raises `broken`, and then uses the base's. Both constructors, all public names and the comments beside them stay. If `fix/cancel-frozen-rag` has landed, its `stop_now` stays in `FixedWorker`. Commit.
- [ ] **Step 4: Run** at the same time, then the checks:
  ```sh
  uv run --locked pytest tests/bridge/test_options.py tests/bridge/test_session.py tests/relay -q
  uv run --locked pytest tests/integration/test_run_scope.py tests/integration/test_runs.py tests/integration/test_activity_http.py -q
  uv run --locked pytest tests/contracts/test_http_rag.py tests/server/test_system.py tests/server/test_mediation.py tests/integration/test_run_limit.py tests/integration/test_events.py -q
  ```

### Task 8: Comments and long lines (AG-17, item D)

**Files:**
- Modify: `tests/bridge/test_profiles.py`, `tests/bridge/test_session.py`, `tests/bridge/test_app.py`, `tests/bridge/test_claude_sandbox.py`, `tests/fake_agent.py`, `tests/sandbox/test_bubblewrap.py`, `tests/sandbox/test_egress.py`

- [ ] **Step 1: AG-17.** Delete the three comments left that name a v1 test: above `test_path_based_qualification_survives_cli_and_adapter_updates_while_rejecting_spoofs`, `test_a_foreign_tool_call_ends_the_run_at_once` and `test_a_stop_after_the_result_ends_the_run_once`. Commit.
- [ ] **Step 2: Long lines.** Rename `test_a_runs_span_is_stored_with_its_run_id_agent_and_outcome_and_no_prompt_text_token_or_path` in `test_app.py` to `test_a_runs_span_holds_its_id_agent_and_outcome_and_nothing_private`; no document names it. Split the other long lines without changing a string's value: two in `test_claude_sandbox.py`, one each in `test_bubblewrap.py` (`starts_nothing`'s sentence) and `test_egress.py`, and the docstring of `fake_agent.py`. In `test_egress.py` the line is inside a program's text: break it where that program stays the same Python.
- [ ] **Step 3: Check.** This must print `All checks passed!`:
  ```sh
  uv run --locked ruff check --select E501 services/bridge services/sandbox apps/mcp packages/telemetry tests/bridge tests/sandbox tests/relay tests/telemetry tests/fake_agent.py tests/linux_bridge.py tests/worker.py tests/runs.py tests/serving.py tests/integration/test_run_scope.py tests/integration/test_rag_orphan.py
  ```
  Read every comment and docstring in the files this card changed, and reword one that tells history. Run `uv run --locked pytest tests/bridge/test_app.py tests/bridge/test_profiles.py tests/architecture/test_parity_matrix.py -q` and the checks. Commit.

### Task 9: One client for the sandbox tests (AG-5)

**Files:**
- Create: `tests/sandbox/service.py`
- Modify: `tests/sandbox/linux.py`, `tests/sandbox/test_seatbelt.py`, `tests/sandbox/test_app.py`, `tests/sandbox/test_links.py`, `tests/sandbox/test_bubblewrap.py`, `tests/sandbox/test_egress.py`, `tests/sandbox/test_proxy.py`, `tests/sandbox/test_support.py`
- Modify: `tests/bridge/test_claude_sandbox.py`, `tests/bridge/test_codex.py`, `tooling/ci_jobs.py`

**Interfaces:**
- Produces, in `tests/sandbox/service.py`: `SUPPORTED`, `PYTHON_READS`, `sandbox(**kwargs)`, `body(argv, **fields)`, `launch(client, argv, **fields)`, `output(client, run, after)`, `finish(client, run) -> tuple[str, int]` and `python_launch(client, code, **fields)`, moved from `linux.py` as they are; `printed(client, run) -> str`, the text of `finish` without the exit code; and `status(command) -> str`, moved from `test_seatbelt.py`.

- [ ] **Step 1: Move the shared part.** The docstring of `service.py` says that it is the sandbox service's client for tests, on any system, and that nothing in it is a test. `linux.py` keeps what only the Linux tests use: `until`, `send`, `python`, `unconfined`, `own_address`, `run_folders`, `under`, `alive`, `nothing_left` and `temp_file`. Each test file imports a name from where it is defined; `linux.py` re-exports nothing.
- [ ] **Step 2: The hidden import.** `NO_CORE` in `test_bubblewrap.py` is a program in a string that imports from `tests.sandbox.linux`. Change it to import `SUPPORTED`, `body` and `sandbox` from `tests.sandbox.service`, and `nothing_left` and `run_folders` from `tests.sandbox.linux`. Neither ruff nor a run on a Mac notices a mistake there, so check it by hand: put those two import lines into `uv run --locked python -c '…'`, and see it exit with 0.
- [ ] **Step 3: Seatbelt.** `test_seatbelt.py` uses `printed` where it used its own `finish`. Its `python` stays there and accepts a failing exit code, and its `own_address` stays there, may return `None` and then skips. `test_links.py`, `test_claude_sandbox.py` and `test_codex.py` import `printed`, `launch`, `sandbox` and `status` from `service.py`, so no file imports from `test_seatbelt.py` any more.
- [ ] **Step 4: `test_app.py`.** It keeps its own `sandbox` and `body`, thin wrappers of the shared ones: unconfined and supported unless told otherwise, and a body made from a program's text. `start` calls the shared `launch`. Its `output` goes.
- [ ] **Step 5: The job table.** In `tooling/ci_jobs.py` the row `py (bridge)` names `tests/sandbox/service.py` instead of `tests/sandbox/test_seatbelt.py`, and the row `workspace` gets `tests/sandbox/service.py` beside `tests/sandbox/linux.py`. Run `uv run --locked pytest tests/architecture/test_ci_jobs.py tests/architecture/test_ci_table.py -q`, and add the file to any other row it names.
- [ ] **Step 6: Run** on this Mac. The first command is the one run of the slow suites. Run the others at the same time as each other, after it, so that they don't slow its time limits:
  ```sh
  uv run --locked pytest tests/sandbox/test_seatbelt.py tests/sandbox/test_links.py tests/sandbox/test_policy.py tests/bridge/test_claude_sandbox.py tests/bridge/test_codex.py -q -rs
  uv run --locked pytest tests/sandbox/test_app.py tests/sandbox/test_proxy.py tests/sandbox/test_support.py -m "not slow" -q
  uv run --locked pytest tests/sandbox tests/bridge tests/e2e --collect-only -q
  ```
  The tests of bubblewrap and egress are skipped on a Mac, so this proves nothing about them. If `container` is installed and running, also run `tooling/linux.sh ubuntu:26.04 pytest tests/sandbox -m slow -q`. If it isn't, say so in the report: CI's `linux-sandbox` job on the PR is then the proof, and the card isn't done before it has passed.
- [ ] **Step 7: Run the checks and commit** as `test(sandbox): share one client between the sandbox tests (AG-5)`.

### Task 10: Check it for real

**Files:** none. Nothing is committed unless a check finds a fault.

- [ ] **Step 1: Set up.** Make a temporary folder for the home and pick a free port. Put `GROUNDLY_HOME=<home> GROUNDLY_PORT=<port>` in front of every `uv run --locked groundly` command itself. Run `start`, then `status`: it must show your port. If it doesn't, run no further `groundly` command and report it.
- [ ] **Step 2: A stop.** Ask `http://127.0.0.1:<port>/api/runs/agents` once. This starts the bridge and the sandbox but no run. Note the PIDs of the children of the PID in `<home>/start.json` whose command line holds `groundly_bridge` or `groundly_sandbox`: there is one of each. Run `status` again, see your port, then `stop`. Both processes are gone, and `<home>/traces.db` holds spans of the services `groundly-bridge` and `groundly-sandbox`.
- [ ] **Step 3: A kill.** Run `start` and `status` again, ask the same address, and note the new PIDs. Send `SIGKILL` to the PID in `<home>/start.json`, and to no other process. Within 10 seconds both services are gone. Delete the temporary folder.
- [ ] **Step 4: A confined run.** Run `uv run --locked pytest tests/e2e/test_confined_run.py -q -rs`. It uses the fake agent in the real macOS sandbox, in homes of its own.
- [ ] **Step 5: What must not have changed.** With `BASE=$(git merge-base HEAD origin/main)`:
  - `git diff --name-only $BASE -- services/sandbox/src services/bridge/src` lists only `__main__.py` of each, and `session.py`, `options.py`, `codex.py` and `profiles.py` of the bridge. Read that diff once for a check that went missing.
  - `git diff --name-only $BASE -- '*pyproject.toml' uv.lock apps/ui apps/server apps/cli packages/contracts packages/client .claude .github AGENTS.md docs/superpowers/specs` lists nothing.
  - `uv run --locked pytest tests/architecture/test_openapi_drift.py tests/architecture/test_import_contracts.py tests/relay/test_relay.py -q` passes.
- [ ] **Step 6: Report** for the PR: each finding AG-1 to AG-18 and each small item as done, dropped or changed, with the reason for the last two; for each deleted or merged test, the test that failed when the behavior was broken, from the commit messages; the results of Steps 2 to 4; and whether the Linux tests ran here or only in CI.

## Coverage

| Requirement | Where |
| --- | --- |
| Item 4, A | every *Break* line, the commit messages, Task 10 Step 6 |
| Item 4, B | Global Constraints, Task 10 Step 5 |
| Item 4, C | *Break* lines of Tasks 4 and 5; the parity test in Tasks 4 and 8 |
| Item 4, D | Task 8 |
| Item 5 | Task 1, Task 10 Steps 2 and 3 |
| Item 6 | Task 4 Step 1, Task 10 Steps 4 and 5 |
