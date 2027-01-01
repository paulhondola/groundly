# Findings for `cleanup-cli`

Part of the [code cleanup spec](2027-01-01-code-cleanup-design.md) · [Card](https://github.com/paulhondola/groundly/issues/254)

From an audit of `d482f94b` on 1 January 2027, made by reading. Lines and counts are from that commit, and line savings are estimates. `[recheck #N]` marks a file that card changes. A finding that no longer holds on `main` is dropped, not forced. `cleanup-cli` deletes this file.


**Before cutting any test:** `docs/v2/parity.md` names tests by function, and `tests/architecture/test_parity_matrix.py:84` fails when a named test is gone. Findings marked *(parity)* must update that file in the same commit. `.github/workflows/ci.yml` also names single tests of `test_cli.py`, `test_client.py` and `test_cache.py`; no cut below touches those.

## Code

**CC-1 shrink** — `apps/cli/src/groundly_cli/app.py`: about 20 commands end in `except GroundlyError as exc: raise _fail(str(exc)) from exc` (for example 119-122, 331-334, 380-383, 397-400, 432-435, 470-473, 605-608, 657-658, 693-694, 741-744). Replacement: one root `TyperGroup` whose `invoke` catches `GroundlyError` and raises `_fail`; `_SubjectGroup` (343) already shows the pattern. Keep the handlers that do something else: `start` (85-91), `_after_reading` (234-237), and the thread and Ctrl-C handling of `install_models` (779-800).
Net −45 lines. Risk: low, every command changes at once, but `test_every_verb_names_the_missing_server` runs all of them. Evidence: 25 `except GroundlyError` in the file, about 20 of them with this exact body; the #122 branch has 29, so the saving grows. [recheck #122]

**CC-2 shrink** — small ones, one line per file. Together net −10 lines, risk none to low.
- `apps/cli/.../skill.py`: `SKILL_NAMES as NAMES` (11) only renames. `_packaged` (45-46) looks like `skill_text` but must stay: it compares bytes, and reading text changes line ends. `_fail` (27-29) is a second copy of `app.py:56`, without the control-character cleaning (see CC-25).
- `apps/cli/.../app.py:769-773`: `getattr(client, "base_url", None)` and a second `Client` in the thread. `client.install_models()` does the same, since an httpx client may be shared between threads. The `getattr` exists only for test fakes. `Client.base_url` (`packages/client/.../__init__.py:74`) then has no reader. [recheck #122]
- `packages/contracts/.../api.py`: `RunFlow` (75) and `acp.Flow` (`acp.py:7`) are the same literal; the started/finished/failed literal in `api.py` (100, 203) is `acp.ToolState`; `TopicQuestion.kind` (811) repeats `QuestionKind`. [recheck #117, #122]
- `packages/contracts/.../rag.py:373`: `RagDropResponse.removed` is sent by RAG (`services/rag/.../app.py:766`) and never read; Core reads only `.subject` (`apps/server/.../infra/rag.py:540`). Only tests name it (`tests/rag/test_app.py:264,271` and the replies in `test_http_rag.py`). [recheck #122]

**CC-25 merge** — `apps/cli/src/groundly_cli/skill.py:27-29` and its other `typer.echo` calls skip `_inert`, while `app.py:52` states "every line goes through here". This breaks the code's own stated invariant, not a rule file. Harmless today: this command prints only local paths and fixed text. Move `_inert`, `_echo` and `_fail` where both files can import them (`app.py` imports `skill.py`). Net about 0. Risk: none. Evidence: every `typer.echo` in both files read. [recheck #122]

**No other dead DTO or field is worth a cut.** For every field in `api.py`, `rag.py`, `acp.py` and `sandbox.py` I searched the receiving side only (attribute reads, string keys and destructuring: apps/ui, CLI, relay, client, bench and tooling for the public API; Core or the bridge for the workers), and read by hand every field with three hits or fewer. What has no reader there:
- `JobInfo.retry_of` (`api.py:159`): no page or command shows it; only tests read it. Core needs the stored value for traces, so the public field stays.
- `SearchSettings.depth` and `.rerank_pool` (231, 233): no code reads them one by one, but the fusion benchmark stores the whole object (`bench/retrieval/fusion.py:122`). Keep.
- The rest goes to agents (`TopicSummary.source_count`, `TopicProgress.recent`, `remaining` in the review replies, the outline's `omitted`, `not_indexed` and `truncated`) or is sent by the consumer, not read by it.

A field whose name is common (`subject`, `state`, `error`, `name`) has many hits and was not cleared one by one.

Two classes are used only inside Core and never cross a host: `IndexResult` (`api.py:62`, used by `modules/indexing/application.py`) and `HeadingList` (`api.py:488`, used by `modules/retrieval/application.py`). Moving them into their modules saves no lines.

`Client.outline()` and `Client.tree()` (`__init__.py:286-290`) have no product caller, only tests (`test_client.py:154,369`, `test_core_process.py:210,304,317`, `test_acceptance.py:138,191`). Not counted: removing them makes those tests longer.

`RagDropResponse.removed` is the one contract field that goes. It is between Core and RAG, so the OpenAPI file doesn't change.

## Tests

**UI-21** in the page audit is the same as CC-9 here: count it once.

**CC-3 merge** — `tests/cli/test_cli.py`: fakes and DTO literals written out again in each test.
- Status shapes 979-1106 can use the helpers of 1492-1526 (−75).
- `ModelList`/`ModelInfo` literals 758-789, 800-831, 862-874, 886-899, 1216-1228 → one `_model()` (−60).
- `test_index_prints_job_cache_warnings` 1338-1390 writes out a `JobInfo` and a `JobDetail`; `_job()` (100) builds both (−40).
- `SearchHit` fakes 419-471, 494-517, 571-582, 1827-1845, 1934-1954 → one (−40).
- `SubjectInfo` literals 622-669, 1809-1820, 1969-1980 → one (−30).
- The repeated pop-a-step methods of `FakeClient` 132-137, 150-162, 177-182 (−10).

Net −255 lines. Risk: low, no assertion goes. Evidence: read whole. [recheck #122: its changes to this file are 14 lines, outside these ranges]

**CC-4 merge** — in-process Core is started by hand at about 20 places although `tests/conftest.py:132` `core` does it: RAG app, httpx client, `build_app`, lifespan, httpx client. `test_traces.py:31-58` is a line-for-line copy of `test_jobs_http.py:51-78`, and already imports that file's `GatedRag`. Others: `test_agent_calls` 270-296, `test_export_http` 301-327, `test_import_http` 451-476, `test_index_presets` 97-127, 139-167, 782-817, `test_citations_by_text` 180-204, `test_jobs_http` 227-245, 329-347, 424-454, 491-499, 768-789, `test_run_scope` 78-93, `test_activity_http` 278-304, `test_cache` 135-157, 344-365, 405-426, `test_core_paths` 147-155, `test_index_switch` 367-375, 394-401, `security/test_perimeter` 53-68, `security/test_linked_folders` 78-88.
Replacement: `rag_client(home, models, transport=…, **options)` and a context manager `serving(home, worker)` in `tests/conftest.py`; `core` uses them too.
Net −250 lines. Risk: low, setup only. Evidence: `create_rag(` and `build_app(` searched in all tests. [recheck #122 for test_perimeter]

**CC-5 merge** — `tests/contracts/test_http_rag.py`: the app-and-client block 142-155, 298-303, 329-342, 401-408, 712-721, 817-830, 880-893, 948-961 → one helper (−90); `MockTransport` written out although `_answering` (56) and `_replying` (1029) exist (−50); the first `_PASSAGE` 1003-1011 is overwritten before use (−9); 208-217 is covered by 737-750, which drops representations and the cache together (−11).
Net −160 lines. Risk: low. Evidence: read whole. [recheck #122: it adds 9 lines at 991 and 1067]

**CC-6 merge** — `tests/security/test_trace_privacy.py`.
- 86-111 is 29-83 again with a second heading level. Put that heading into the first (−24).
- Setup, shutdown and the "SECRET" check are written six times → one context manager (−30).

Net −54 lines. Risk: low. The two tests at 114-206 stay as they are, although `test_agent_calls.py` holds most of them: this is a privacy guarantee. *(parity)* [recheck #122: it adds 100 lines here]

**CC-7 merge** — course-building steps repeated over the integration suite → one `tests` module:
- a topic from a search hit: `test_run_scope` 103-107, `test_runs` 51-57, `test_run_choice` 149-153, `test_topic_map` 102-109, 165-168, 209-214, `test_questions` 373-375
- an open question: `test_agent_calls` 146-152, `test_run_scope` 279-284, `test_runs` 70-75, 203-208, 501-506, `e2e/test_linux_run` 72-77, `test_topic_map` 388-393, `test_index_presets` 301-306
- taking a test: `test_agent_calls` 155-169, `test_runs` 91-104, `e2e/test_linux_run` 83-92, `test_practice_tools` 22-35, `test_index_switch` 47-62, `test_import_http` 290-303
- recording `RunTokens.issue`: `test_events` 148-155, `test_runs` 536-543, 667-674
- the traces fixture: `test_agent_calls` 99-104, `test_run_choice` 178-183, `test_runs` 650-655

Net −90 lines, without what CC-10 already removes from `test_runs` and `test_linux_run`. Risk: low, setup only. Evidence: read whole. [recheck #117 for test_runs]

**CC-8 delete** — `tests/cli/test_cli.py`: 1109-1146 and the first part of 1149-1196 pin how many times `read_start` is called; the Ctrl-C and error parts move into 883-976 (−80). 474-491 and 533-545 print the same explained search (−12). 1475-1483 is covered against a real Core by 1574-1578, 1486-1489 by 269 and 1571, and 1863-1870 is a row of the parametrized test at 1873-1882 (−18).
Net −110 lines. Risk: low. What is lost: a proof that `status` reads `start.json` once. Evidence: each pair read together. [recheck #122]

**CC-9 delete** — `tests/integration/test_page.py:9-75`: six tests. Four search the committed JavaScript for strings such as `"/api/jobs"` and `"data-sveltekit-reload"`. 29-39 repeats 1-6; move its content-type and equality checks there.
Net −65 lines. Risk: low. Evidence: `tests/browser` checks the same things on the same build: the `#page=` link (`test_course_tabs.py:193`, `test_subject_page.py:104`), a click that really loads the PDF from Core, which is what `data-sveltekit-reload` is for (`test_subject_page.py:69`), `groundly skill install` (`test_runs.py:931`), `groundly index <name> <folder>` (`test_sidebar.py:1107`), `?tab=material` (`test_waiting_files.py:112`). The course, job, tree and progress routes are what every one of those pages shows. *(parity: names three of them)*

**CC-10 merge** — `tests/integration/test_runs.py`: 140-146, 149-158 and 186-192 run map, write and grade one by one; 195-217 runs the three in order; 491-521 does so with Codex; `tests/e2e/test_linux_run.py:60-96` again in the Linux sandbox. → one `each_flow(rc, agent)`, called by all three. Move the extra assertions: the accepted tree, the topic ID in the prompt, the empty review list. The Linux run stays a test of its own.
Net −65 lines. Risk: low, a failure names the flow less directly. Evidence: the four step lists compared. *(parity: names four)* [recheck #117]

**CC-11 merge** — `tests/client/test_client.py`: a recording handler is written out in 12 tests (64, 87, 133, 175, 197, 244, 257, 314, 361, 502, 526, 574) → `_recording(replies)` (−50). 344-351 repeats a check the contract makes (−8).
Net −58 lines. Risk: none, requests and replies stay. Evidence: read whole. [recheck #122: it only appends at 612]

**CC-12 delete** — `tests/integration/test_cache.py`: the CLI half of 45-112 repeats `tests/cli/test_cli.py:1246-1317` case by case with another fake (bare `clear -y`, conflicting targets, declined prompt, `--subject clear`); keep the HTTP half (−38). 436-454 repeats the two 422s of 324-328, pins the private `_STATUS`, and calls a handler guard no host can reach: `CacheClearRequest` already refuses it (`api.py:540`) (−19).
Net −57 lines. Risk: low, the refusals stay tested in both places that make them. Evidence: both files compared. Not counted, in another module: the guard itself, with its exception and status row (`modules/system/application.py:350-351`, `domain.py:20`, `hosts/api.py:602`).

**CC-13 merge** — `tests/integration/test_core_paths.py`: 560-580 is covered by `test_current_files.py:623-657`, which checks four causes on the same three hosts; move the assertion that the message ends in `` `groundly index demo` `` (−20). 583-605 is covered by `assert_counts` (`test_current_files.py:246`), called for every state; move the check that the MCP and HTTP hits are equal (−23). 517-528 repeats 315-329 (−12).
Net −55 lines. Risk: low, the other file makes each state by a real scan instead of editing the database. Evidence: both files compared. *(parity: names 583)*

**CC-14 merge** — process tests: `test_core_process.py` 34-44, 729-739 with 750-759, and 773-785 build the environment and `Popen` by hand although `_env` (112) and `_core` (132) exist. `test_models.py:33-76` has its own `_free_port`, `_until` and Core start; `e2e/test_acceptance.py:225` has a third `_until`.
Net −50 lines. Risk: low, setup only. Evidence: read whole.

**CC-15 delete** — tests of the removed word "stale": `test_core_paths.py:608-623`, `test_cli.py:2016-2030`, `test_skill.py:402-407` (the last line) and 416-421.
Net −40 lines. Risk: low. Decided: they go. Item 10 of `2026-12-22-v2-phase-5b1-current-files-design.md` asked for them. The removal is done, and these tests only stop the word from returning. `tests/browser/test_waiting_files.py:159` does the same for the page. Evidence: `stale` searched in tests, specs and rules. [recheck #122 for test_cli]

**CC-16 merge** — `tests/security/test_linked_folders.py`: 308-342 and 382-411 build the same `DocumentKey`, `Page` and stream → one helper. Every link case stays: `tests/rag/test_extraction_cache.py` covers corruption and key isolation, not links.
Net −40 lines. Risk: none, setup only. Evidence: both files read.

**CC-17 delete** — `tests/architecture/test_parity_matrix.py` 95-98, 101-113 and 116-133 check that phases 7, 8a and 8d were finished. 61-92 already require every ported or redesigned row to name a test that exists.
Net −40 lines. Risk: none, those phases are built. Evidence: all tests of the file read; spec §5 asks for none of them.

**CC-18 merge** — `tests/cli/test_skill.py`: 133-147 and 267-284 repeat 83-121 and 150-154 for a v1 copy; the code only compares bytes. Parametrize 98-111 with the two v1 texts.
Net −33 lines. Risk: low, the v1 texts stay as cases. Evidence: read whole. *(parity: names both)*

**CC-19 merge** — seven transports that hold one RAG path: `test_jobs_http` 38-48, `test_index_presets` 73-91, `test_agent_calls` 276-280, `test_activity_http` 284-288, `test_cache` 122-133, 334-342, `test_index_switch` 132-136 → `GatedRag(app, path, gate)` in `conftest.py`, with CC-4.
Net −20 lines, without the two that CC-4 already counts. Risk: low, setup only. Evidence: read whole.

**CC-21 merge** — `tests/security/test_perimeter.py`: 36-43, 87-102, 179-194 and 215-226 check the same JSON and Origin refusals for different routes → one table of routes. No route or case leaves it, and the check that nothing was written stays (229).
Net −20 lines. Risk: low. Evidence: read whole. [recheck #122]

**CC-22 merge** — `tests/architecture/test_storage_ownership.py`: the walkers 19-38 and 63-79 differ only in what they look for.
Net −20 lines. Risk: none. Evidence: read whole.

**CC-23 delete** — `tests/integration/test_jobs_http.py:688-706`: the same check, with the same word, as `test_index_switch.py:312-333`, which also covers a second index. Move the two-line comment on FTS5 prefixes.
Net −20 lines. Risk: none. Evidence: both read.

**CC-24 delete** — small ones, one line per file. Together net −55 lines, risk none to low. Evidence: each file read.
- `tests/architecture/test_agent_rules.py` (20): passes if words such as "Host" are anywhere in two rule files.
- `tests/architecture/test_core_imports.py:18-34`: a handwritten `tests.worker.FixedWorker` (−16).
- `tests/architecture/test_workspace.py` (15): each package is imported by its own tests, and the clean install checks the wheel.
- `tests/security/test_material_route.py:92-116`: the same checks on a linked and on an indexed file → one parametrized test, both cases kept (merge, −5).

Not counted: `test_agent_instructions.py` (116) and `test_ci_table.py` (472) test prose and CI tables, much of the second testing its own parser (244-327, 450-463). They guard the working process and stay.

## Broken rules

**CC-26 rule** — "Comments and docstrings state intent and invariants, never history." Net −10 lines, risk none.
- `tests/security/test_perimeter.py:3-4`: "Ports v1's test_foreign_host_header_is_rejected and …". It also stands below an import, so it is not a docstring. [recheck #122]
- `tests/integration/test_jobs_http.py:250-254` and 457-463: the author thinking aloud ("drop hit.md/corrupt.md from index.db? No:", "Wait: if no files changed …").

I found no layer, import, contract or privacy rule broken in this area.

## Looks redundant, keep

- `packages/contracts/.../runtime.py`: the checks of `start.json` (process, port, age) decide which server the CLI trusts.
- `app.py` `_inert`; the client's temporary file and rename in `export`; every link refusal in `skill.py`.
- `RagCacheUsage`/`CacheUsage`, `RagStatus`/`ServiceStatus`, `RagIndexedFile`/`RelativeFile`: one is a worker's reply, the other Core's public API, and Core validates between them.
- `tests/integration/test_rag_orphan.py` (50): looks like `test_core_process.py:322[core]`, but that one kills Core during an extraction. This is the only test that an idle RAG service ends with Core.
- `tests/integration/test_activity_http.py:344-357` (a v1 `activity.db` is left alone): item 14 of the activity spec.
- `test_run_scope.py:372-389` and `test_runs.py:664-691`: the token is in no span or log, for different refusals.
- `test_export_http.py:110-117` and 269-283: test history is never exported, by two routes.
- `e2e/test_confined_run.py` and `test_linux_run.py`: one sandbox each. `e2e/test_acceptance.py`: the only test with real models.
- The planted-probe tests in `tests/architecture`: they prove that the checks can fail.
- The tool-description tests (`test_topic_map` 316-334, `test_questions` 309-337, `test_practice_tools` 150-171): "The tool surface is pinned by a test".

## Also fix

- `tests/integration/test_cache.py:397-403`: "load no models" can't fail. It overrides `embed_documents` and `embed_query`, which exist nowhere else. Override what the service calls, `encode_stream` or its successor after RG-2.
- `tests/integration/test_models.py:84`: the assertion is always true.
