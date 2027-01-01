# Findings for `cleanup-jobs`

Part of the [code cleanup spec](2027-01-01-code-cleanup-design.md) · [Card](https://github.com/paulhondola/groundly/issues/252)

From an audit of `d482f94b` on 1 January 2027, made by reading. Lines and counts are from that commit, and line savings are estimates. `[recheck #N]` marks a file that card changes. A finding that no longer holds on `main` is dropped, not forced. `cleanup-cli` deletes this file.


`S` = `apps/server/src/groundly_server`, `T` = `tests/server`. Net lines are estimates unless a finding says it was tried. "Names searched" means a grep of `*.py`, `*.toml` and `*.yml` over apps, packages, services, tests, bench, tooling and .github.

## Code

**SJ-2** shrink: `S/infra/rag.py:150-600`. The block "post, `if status != 200: raise self._fail`, `_reply`" appears in almost every method (20 status checks). The block for 404 with its comment appears five times, in `page`, `headings`, `passages`, `find_citations` and `export_passages`. Use one helper, `_ask(model, work, path, body, *, timeout=60, subject=None)`. `prepare()` and `install()` differ only in `purpose` and can share a body. `drop` and `drop_index` share the 409 translation. Every per-reply check stays. Net −45. Risk: low, because the special statuses (409, 422, the import's cause) must stay outside the helper. Evidence: read; covered by `tests/contracts/test_http_rag.py`.

**SJ-3** shrink: `S/modules/jobs/adapters.py:29-34,100-133`, the upgrade ladder of `jobs.db` with its version history. Replace it with `create_all`, then "add each column of `metadata` the table lacks". Net −30. Risk: low. Every added column is nullable, and a future NOT NULL one would fail loudly. Evidence: tried in a scratch folder. Files of version 1, version 1 cut off mid-upgrade, version 2 and version 4 end with the same columns, types and `user_version` as with today's code. [recheck #122: it changes this file, not the schema version]

**SJ-4** shrink: `S/container.py:539-541,547-561,566-568,578-580`. Seven provider methods only call one constructor. Write `x = provide(SqlX, provides=Port)`, as `question_bank` and `bundles` (563-564) already do. Net −20. Risk: low. The constructors are annotated with the types Dishka provides; the change was not run. [recheck #117 #122]

**SJ-5** stdlib: `S/infra/supervisor.py:177-198`, `_await_start` builds a future by hand to wait for a task without cancelling it. `await asyncio.wait([start_task]); return start_task.result()` does that, and `OptionLists.get` (`modules/runs/application.py:393`) already does it so. Net −18. Risk: low. Keep the function name, since `test_supervisor.py` patches it. Its tests for a caller that gives up, a failed start with no waiter and concurrent first uses cover this.

**SJ-6** shrink: `S/settings.py:21-29,57-88`. The three defaults are written twice and each table is walked by hand. Use one table from TOML key to field name, and let the dataclass supply the defaults. Net −17. Risk: low. `T/test_settings.py` checks every refusal and default.

**SJ-7** merge: the worker handle is declared in `S/infra/supervisor.py:49-62`, `S/infra/rag.py:118-136` (two protocols) and `S/modules/system/ports.py:52-71` (two). Let `ManagedService` extend `ServiceControl`, `WorkerControl` extend `ServiceControl`, and `ManagedWorker` combine them. Drop `RagWorker`. Net −14. Risk: low, types only. `BridgeControl` and `SandboxControl` stay, because Dishka needs them as keys.

**SJ-8** delete: code that only tests use. Net −12. Risk: none. Names searched.
- `HttpRag.health` (`S/infra/rag.py:599`): only two asserts in `tests/contracts/test_http_rag.py:178,639`. The status asks the supervisor.
- `RunTokens.tools` (`S/modules/runs/application.py:120`): only `T/test_run_tokens.py:138`.
- `JobStore.recent` (`S/modules/jobs/ports.py:23`, `adapters.py:172`): only tests; they can use `listed`.
- `EnqueueIndex.sources` (`S/modules/jobs/application.py:787,904-905`): the HTTP route never sets it (`hosts/api.py:400`).
- The `reason` parameter of `JobRunner.shutdown` is never passed.
- Attributes `RagStartFailed.log_path`, `RagCrashed.cause` and `WorkerBusy.work` (`S/infra/workers.py`) are never read.
[recheck #122 for the jobs files, #117 for the runs file]

**SJ-9** merge: `S/modules/jobs/application.py:639-647` and `:659-667` are the same "read it, or leave it queued" block. Use one helper. Net −8. Risk: low. `T/test_job_runner.py:566` tells the caller by the frame name `_run`, so that test changes too. [recheck #122]

**SJ-10** merge: "open a scope, get the Mediator, send" is written six times (`S/container.py:295,318,347,370,504`, `S/app.py:50`). Use one context manager. Net −6. Risk: none. #122 adds a seventh. [recheck #117 #122]

**SJ-11** shrink: `S/infra/memory.py:65-72`, a class that only calls the two functions above it. Put the functions in the class. Net −6. Risk: none. `T/test_memory.py` then calls the class.

## Tests

**SJ-21** merge: `T/test_jobs_store.py:73-139,287-313`. Four upgrade tests write the old tables out again beside the parametrized test at 209. Make them cases of it (version 1, 1 cut off, 2, 5, 5 with one column). Keep the check that an old file's cache counts read as 0. Net −65. Risk: low. [recheck #122]

**SJ-22** shrink: `T/test_job_runner.py`. Net −50. Risk: none. [recheck #122]
- Ten or so imports inside functions, of handlers the file could import at its top.
- `async def broken(_cancel): raise JobFailed("no")` in six tests. `raising(JobFailed("no"))`, at line 148, already does that.
- The import-retry setup in four tests (856, 898, 922, 941): one helper, like `_retry_rig`.

**SJ-24** delete: three tests in `T/test_job_runner.py` that others cover. Net −37. Risk: low. [recheck #122]
- 1647-1662 `test_a_retried_import_keeps_its_refusal`: `test_an_import_retry_needs_no_existing_subject_and_refuses_an_existing_one` (856) has both refusals and their exact text.
- 967-975 `test_a_job_failed_is_recorded_with_its_cause`: the failed case at 700 runs the same path; move the assertion on the error text there.
- 1504-1512 `test_the_courses_own_index_by_name_is_a_plain_request`: make it a case of 1524 that names the index.

**SJ-25** merge: `T/test_system.py:34-64` is a copy of the fake timer in `T/test_supervisor.py:27-61`. Import it. Also drop `test_stop_idle_delegates_to_worker_control`; the two tests through the running app (283 and the bridge and sandbox one) cover all three services. Drop `use_calls`, which nothing ever increases: its four asserts can't fail. The fake has no `use` method, so a handler that started a service would already fail the test. Net −42. Risk: none.

**SJ-26** merge: `T/test_mediation.py` inserts two spans with 16 lines each (use `executemany`). It and `T/test_system.py` and `tests/conftest.py` write out the client of a running app five times; a `client_of(app)` helper beside `running` fits all. Net −33. Risk: none. `tests/integration` and `tests/security` may gain from it too; those weren't counted.

**SJ-27** delete: `T/test_runs_domain.py`, tests of phrases and tools that the exact-text tests already pin: `test_no_flow_may_remove_questions_or_list_subjects`, `test_a_write_run_is_told_what_to_use_for_outline`, `test_a_big_topic_gets_the_subtopic_prompt`. `test_each_prompt_is_fixed_text` and `test_each_flow_has_exactly_its_tools` cover them. Net −16. Risk: none.

**SJ-28** shrink: `T/test_run_options.py`, the last two tests build the same gated `read`. Share it. Net −10. Risk: none. [recheck #117]

**SJ-29** merge: `T/test_run_tokens.py` `test_get_page_is_scoped_by_its_citation` repeats the `get_page` cases of the two parametrized tests. Use `demo-2` as their other subject, so that a name that starts with the run's own stays tested. Net −6. Risk: none.

## Broken rules

**SJ-40** rule, borderline: `S/modules/subjects/domain.py:15` imports `IndexNotBuilt` and `RagFailed` from `infra.workers`. "`domain` imports nothing from the other layers or any framework." The same file also says these exceptions "are reachable by modules and hosts". It is the only domain file that does this. Decided: the rule names this exception. Net 0.

**SJ-41** rule: `S/modules/jobs/adapters.py:29-34` tells the history of the schema. "Comments and docstrings state intent and invariants, never history." SJ-3 removes the need for it. Counted there.

Nothing else is broken. Over all of `apps/server`, hosts only dispatch through Mediary. What else they import is messages, errors and pure helpers.

## Looks redundant, keep
- `_check_course` runs before and after the agent is asked, and again at the start of the run: the course can be replaced meanwhile.
- Each check of a RAG reply in `infra/rag.py`: Core validates what a worker returns.
- `_timer_token` and `_use_seq` in the supervisor: cancelling the timer seems enough, but they guard against stopping a service in use.
- `RunScopeBehavior`'s shielded gate task, `withdraw` and `settled`: the count of a stopped run.
- Two places swallow a listener's failure (`JobRunner._announce`, `PublishedRunFeed`): one is for jobs, one for runs.
- `web._is_material_path`, `_needs_origin`, and the probe of `::1` in `__main__.py`: the perimeter and the port check.
- "Core loads no model" as a contract and as `test_core_imports.py`: one is static, one is at run time.
- `EventHub.listeners`: only tests read it, but it is how they see a slow listener dropped.
