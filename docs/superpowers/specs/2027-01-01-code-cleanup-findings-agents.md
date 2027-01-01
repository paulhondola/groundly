# Findings for `cleanup-agents`

Part of the [code cleanup spec](2027-01-01-code-cleanup-design.md) · [Card](https://github.com/paulhondola/groundly/issues/249)

From an audit of `d482f94b` on 1 January 2027, made by reading. Lines and counts are from that commit, and line savings are estimates. `[recheck #N]` marks a file that card changes. A finding that no longer holds on `main` is dropped, not forced. `cleanup-cli` deletes this file.


Dead names: every `def`, `class` and upper-case constant in the four source folders was counted over all tracked Python, TOML and YAML. None appears only at its definition, apart from `capture_signals` (`forward.py:46`), a uvicorn override. That is a word count: a name shared with something else would hide, and annotated constants or ones with digits were not matched.

## Code

**AG-1 merge: the service start-up is written three times.** `services/bridge/src/groundly_bridge/__main__.py:20-69`, `services/sandbox/src/groundly_sandbox/__main__.py:18-54`, `services/rag/src/groundly_rag/__main__.py:22-83`. All three have the same `_on_signal`, descriptor swap, loopback socket, `write_port`, logging and tracing set-up, SIGTERM handler, `exit_at_eof`, and the same two `finally` blocks. Replacement: a context manager in `groundly_telemetry/service.py`, `with private_port("groundly-bridge", traces_db) as sock:`, which does everything up to the handlers and the cleanup after. This card moves the bridge and the sandbox to it. RAG follows in `cleanup-rag`. Each `main` keeps its token, its `uvicorn.Config` and its server class, so telemetry needs no uvicorn. Net −45 lines with RAG's part. Risk: low. The order matters: pop the token first, write the port before the app is built, flush tracing before the socket closes. Keep the bridge's `_Server.handle_exit`, and the 1/1/5 s graceful limits.
Evidence: read side by side; no open card changes a `__main__.py`. `tests/rag/test_presets.py:358-364` patches nine names of RAG's `__main__` and must patch the helper instead. Still covered by `tests/telemetry/test_service.py`, `tests/rag/test_lifeline.py`, `tests/integration/test_rag_orphan.py`, `test_core_process.py`, and the service-stop cases in `test_signin.py`.

**AG-2 merge: one race, two copies.** `Run._check` (`services/bridge/src/groundly_bridge/session.py:328-340`) and `Reading._while_wanted` (`options.py:128-140`) both wait for work or an event, cancel both and gather. Replacement: one function in `session.py`, which `options.py` already imports from, that waits, cancels, gathers and returns the settled task. Each caller then reads it: `_while_wanted` raises when it was cancelled, `_check` raises only the task's exception. It can't return None for "the event came first", because a passed sign-in check also returns None. Net −9 lines. Risk: low; the check must still go on by itself after a stop. Covered by the stop-during-check tests in `test_signin.py`, `test_codex_signin.py` and `test_options.py`. [recheck #117: both copies are still there on its branch]

**Small, one line per file (net −10 together, risk none unless said)**
- `services/bridge/src/groundly_bridge/codex.py:233-237`: `_version` repeats the package.json read in `profiles.installed` (`profiles.py:235-243`). Share one. −3 [recheck #117]
- `apps/mcp/src/groundly_mcp/__init__.py`: the offline server is built twice, in `build_relay` and in `_NotRunning`. Pass one. −1
- `packages/telemetry/src/groundly_telemetry/sqlite.py:55-57`: goes with AG-4, and has its risk (low). −3
- `packages/telemetry/src/groundly_telemetry/__init__.py:1`: says "for Core and the RAG service"; the bridge and the sandbox use it too. 0

## Tests

**AG-3 delete: `tests/relay/test_fake_agent.py` (334 lines) tests the test double.** Replacement: one assertion, `fake.seen()["permissions"] == ["selected"]`, in the first test of `tests/bridge/test_session.py`. Without it, nothing else shows that the Claude form of the fake asks before an allowed call. Net −333 lines. Risk: low. A fake that stops doing something shows up in a bridge or run test, which is harder to read. Assertions that nothing happened can't show it, but positive ones on `prompts` and `config` remain (`test_session.py:53,480,490,497`).
Evidence, behaviour by behaviour: relayed call, system prompt, folder (`test_session.py:23-63`); refused permission answered "cancelled" (`test_options.py:133`); foreign and unnamed tools (`test_session.py:120-150`); stop reasons (275); cancel and ignored cancel (250-268); version 1 (81); print, long line, exit (302-304); `from_prompt` (`tests/integration/test_runs.py:210,507`, so the step stays). Lost, all properties of the fake only: it does not ask outside default mode, it makes no call it was refused and reports it `failed`, and it exits with 70 when the prompt lacks the argument. The CI spec's fix ("each agent writes its own file and renames it once it is whole") is in `tests/fake_agent.py:147`, and no test here covers it. No file outside old plans names this one. [recheck #117: it adds 2 lines here]

**AG-4 delete: the upgrade of a Phase 3 `traces.db`.** `tests/telemetry/test_tracing.py:132-171` and the `alter table` branch in `sqlite.py:55-57`. The column came on 2026-12-14 (511b9c53) and the repository's tags stop at v1.9.0, so no tagged v2 release had the old table. Replacement: keep a 3-line check that `start_ns` is indexed. Net −37 lines (test). Risk: low. A development `traces.db` last opened before that date would stop storing spans until it is deleted; pruning removes rows, not the old table. The `links` column itself stays: the Phase 4 spec ("Job spans link to the request that queued the job") asks for it. Evidence: no spec promises an upgrade of `traces.db` (searched `docs/superpowers/specs` and `docs/v2`); the other tests in the file cover the current table.

**AG-5 merge: the sandbox test client is written three times.** `tests/sandbox/linux.py:23-50`, `tests/sandbox/test_seatbelt.py:25-64`, `tests/sandbox/test_app.py:49-80`; `SUPPORTED` twice. Replacement: move the shared part of `linux.py` to a neutral module; `test_app.py` keeps a wrapper with its own defaults. `test_claude_sandbox.py:14`, `test_codex.py:24` and `test_links.py:11` then stop importing from a test module. Net −35 lines. Risk: low. Keep three differences: Seatbelt's `finish` returns only the text, its `python` accepts a failing exit code, and its `own_address` may return None and skip. `tooling/ci_jobs.py` lists files per job and needs the new one. Evidence: the three versions compared line by line; every test that uses them stays.

**AG-6 merge: helpers of the two sign-in test files.** `entries`/`until` (`tests/bridge/test_signin.py:82-92`, `test_codex_signin.py:115-125`); `checked`, `renewing`, `signed_in` (`test_signin.py:95-99`, `test_codex_signin.py:128-132`, `test_codex.py:34-38`); `Passes` (`test_codex.py:41`, `test_real_codex.py:403`); the two untested-version sentences (`test_codex.py:272-275`, `test_codex_signin.py:382-385`); the dump of every span row (both `test_the_email_address_goes_nowhere`). Replacement: move each to `harness.py` once. Net −33 lines. Risk: none. Evidence: all copies compared; no case is removed. [recheck #117]

**AG-7 merge: "start uvicorn and wait" is copied.** `tests/bridge/harness.py:65-77`, `tests/bridge/test_options.py:75-90`, `tests/relay/test_relay_socket.py:34-45`, `tests/integration/test_run_scope.py:57-75`, `tests/runs.py:183-210`. Replacement: one `serving(app, **config)` in `tests/`. `tests/browser/conftest.py` restarts its server and keeps its own. Net −25 lines. Risk: low; keep `timeout_keep_alive=60` where it is set, and `force_exit` where it is used, and list the new file in `tooling/ci_jobs.py`, which names `harness.py` by path. Evidence: searched `uvicorn.Server(` and `Server(Config(`; no case is removed. [recheck #117 for harness.py and runs.py]

**AG-9 merge: `test_a_refused_sign_in_after_a_check`** (`tests/bridge/test_signin.py:408-436`). Its three "unchecked" cases repeat the −32000 cases in `test_session.py`, and `_failed_turn` is a second copy of `test_session.py:384-393`. Drop those cases and share the function. Net −12 lines. Risk: none. Evidence: the "checked" cases stay, and `test_session.py:396-460` keeps the unchecked sentence for the mode, the prompt and the failed turn. [recheck #117]

**AG-10 merge: the npm-prefix builder and the `home` fixture** (`tests/bridge/test_codex.py:215-241`, `test_profiles.py:29-53`). One builder for the package, its link and node; each file adds its own program. Net −12 lines. Risk: none; `tooling/ci_jobs.py` names `test_profiles.py` by path, so a helper in a new file needs an entry. Evidence: both builders compared; no case is removed. [recheck #117]

**AG-11 merge: `FixedWorker` and `FixedService`** (`tests/worker.py:19-113`) repeat the state, `use` and its error mapping. Replacement: a small common base. Net −10 lines. Risk: low; many tests use both. Evidence: both classes read; what differs (the health answer, `used`, `hold`, `broken`) stays in the subclasses.

**AG-8 merge: `test_a_choice_refused_for_the_sign_in_says_so`** (`tests/bridge/test_session.py:546-562`) becomes two rows of the table above it (500-543), which also checks that no prompt is sent. Net −9 lines. Risk: none. Evidence: same fake, same call; the two causes become the rows' expected sentence, and its docstring a comment beside them. [recheck #117]

**AG-12 delete: `test_a_profile_lacking_isolation_enforcement_is_rejected`** (`tests/bridge/test_profiles.py:69-76`). `tests/bridge/test_app.py:27-41` checks the same listing and sentence, and also that a start is refused and nothing is launched. Net −9 lines. Risk: none. Evidence: criterion 19 of the 8a spec and the v1 row in `docs/v2/parity.md:118` stay covered. [recheck #117]

**AG-13 delete: `test_offline_search_has_the_servers_parameters`** (`tests/relay/test_relay.py:96-101`). Net −8 lines. Risk: none. Evidence: `test_the_relay_lists_the_servers_tools`, just below, compares every tool's whole schema, `search` included.

**AG-14 merge: `test_a_second_start_of_one_run_is_refused`** (`tests/bridge/test_app.py:106-111`) into `test_two_requests_for_one_run_start_it_once` (125-133), which makes the same two requests; add its third start. Net −7 lines. Risk: none. Evidence: the kept test makes the same pair of requests and also counts launches.

**AG-15 merge: `test_another_protocol_version_fails_with_the_cause`** (`tests/bridge/test_session.py:81-86`) into `test_app.py:59-69`, which runs the same agent; move the `ended`/`failed` assertions there. Net −7 lines. Risk: none. Evidence: both start the fake with version 1 and expect the same sentence. [recheck #117]

**AG-16 merge: `test_denials_come_after_every_allowance`** (`tests/sandbox/test_policy.py:183-187`) into `test_closed_folders_are_written_with_the_last_denials` (101-107). Give that launch a read and a write path. Net −6 lines. Risk: none if both paths are added. Evidence: both compare the denial's line with the last allowance.

## Broken rules

**AG-17 rule: comments that state history.** "Comments and docstrings state intent and invariants, never history." (`conventions.md`, Style.) `tests/bridge/test_profiles.py:69,79-80` and `tests/bridge/test_session.py:129-130,238` name the v1 test each was ported from. `docs/v2/parity.md:104-119` and the 8a spec already list those v1 tests, and nothing in `tooling` or `tests/architecture` reads the comments. Net −5 lines (line 69 goes with AG-12). Risk: none. [recheck #117]

No import, layer, token or exposure rule was found broken.

## Looks redundant, keep

- `enforces_isolation`, always true today: criterion 19 of the 8a spec requires the refusal.
- Policy checks repeated in `policy.check`, `policy.linux`, the bubblewrap mounts and `_make_links`, and `launch.recheck`: each closes a path that changed or was spelled differently after the earlier check.
- The second look at model and mode before the prompt, and deleting the sandbox twice in `Run._run`: they cover a late change and a stop during the launch.
- `create_app` arguments for confinement, lookup and connection: the 8c spec names them as the only test hooks.
- The eleven offline stubs in `groundly_mcp`: a host must list the tools with no server running, and a test pins them to Core's.
- Codex's Linux path in `_resolve`: unreachable for students on purpose, and held by tests until a real run passes.
- `BearerToken` tests per service, `test_proxy.py` beside `test_egress.py`, detached-child tests beside Seatbelt's: same control, different place where its effect is received.
- The app wiring in each service (`BearerToken`, `TracingMiddleware`, `/health`): two or three lines each, already built on shared classes, and each `/health` answers something else.
- `SERVICE_RULES` in `test_policy.py:197-222`: copies the policy text, but pins a security list.
- Codex's two mode tests (`test_codex.py:121-133`): the same code as Claude's, but they pin read-only for the second agent.
- `tests/bridge/test_real_codex.py`: a binding rule accepts a new Codex only after it passes.
- `tests/sandbox/follow_commands.py`: run by `.github/workflows/ci.yml:338`.
