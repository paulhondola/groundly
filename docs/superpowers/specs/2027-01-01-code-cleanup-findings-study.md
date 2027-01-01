# Findings for `cleanup-study`

Part of the [code cleanup spec](2027-01-01-code-cleanup-design.md) · [Card](https://github.com/paulhondola/groundly/issues/250)

From an audit of `d482f94b` on 1 January 2027, made by reading. Lines and counts are from that commit, and line savings are estimates. `[recheck #N]` marks a file that card changes. A finding that no longer holds on `main` is dropped, not forced. `cleanup-cli` deletes this file.


Short paths: `G/` = `apps/server/src/groundly_server/modules/grounding/`, `P/` = `.../modules/practice/`, `R/` = `.../modules/retrieval/`, `T/` = `tests/server/`.

The three modules (5,245 lines) are lean. Without the import lists of SG-1, the code gives up about 90 lines. Most of the cut is in the tests.

## Code

**SG-1 shrink** — drop from `G/domain/__init__.py` the eight names used nowhere outside `G/domain`: `MAX_ANSWER`, `MAX_BANK`, `MAX_CODE`, `MAX_OPTION`, `MAX_STEM`, `MAX_SUMMARY`, `MAX_TITLE`, `Reason`. Net −16. Emptying both inner lists was considered and refused: 42 changed imports for no gain. [recheck #122, #117: `container.py`]

**SG-2** merge — Seven practice handlers have the same `__init__` (subjects, bank, attempts, admissions): `P/application.py:133, 224, 320, 431, 480, 546, 612`. Replacement: one base class holding it. The line that flattens all attempts into answers (148, 335, 383, 535, 563, 634) can become one function beside it, and 239-240 and 627-628 can call the existing `_require_subject`. Net −35. Risk: low. Evidence: read all seven; a five-line script confirmed that the installed Dishka resolves an inherited `__init__`. [recheck #122]

**SG-4** merge — Review faults are computed twice: `P/adapters.py:139-163` repeats `review_faults` (`P/domain.py:328-347`). Replacement: the transaction still checks again, but calls `review_faults` with the rows it just read, also selecting `question_id`. Net −13. Risk: low, the re-check inside the transaction must stay; `review_faults` needs a wider parameter type. Evidence: compared both loops; order and reasons are the same except for removed questions, which the store cannot know. Covered by `T/test_progress_db.py` `test_reviews_are_all_or_none`. [recheck #122]

**SG-3** merge — The map is read in two places: `SqlMapStore.read` (`G/adapters/topics.py:44-54`, port `G/ports.py:88`) is the second half of `BankStore.overview` (`G/adapters/bank.py:28-38`). Replacement: `GetTreeHandler` (`G/application/topics.py:258`) and `container.py:435` use `overview`. Net −14 code, +4 tests (`maps.read` is used widely in tests, so `T/present_stores.py` keeps a helper). Risk: low. Evidence: grep for `maps.read` in `apps`; only those two callers. [recheck #122, #117]

**SG-5** merge — A `Passage` is built by hand from a RAG reply twice: `G/application/topics.py:187-203` and `G/application/questions.py:176-188`. Replacement: one helper in `G/application/evidence.py`. Net −8. Risk: none. Evidence: `RagHit` holds every field of `RagPassage`, plus a score.

**SG-6** merge — "Parse the subject, refuse it if unknown" and "which files to leave out": `known_subject` and `leave_out` (`G/application/evidence.py:19, 52-58`) are rewritten in `R/application.py:70-72, 85-89, 224-226`. Replacement: one copy in the `subjects` package API. Net −8. Risk: low. Evidence: read all the copies.

**SG-7** merge — `_find` (`G/application/questions.py:71-77`) is `_locate` (`G/application/topics.py:281-287`) without the parent. Use `_locate`. Net −7. Risk: none. Evidence: read both and their callers.

Small ones: `G/application/questions.py:152-156` and `topics.py:235-242` share one check (−4); `G/application/transfer.py:105-108` has a redundant third tuple element (−1) [recheck #122].

**Optional, not counted:** `BankItem`, `BankTopic` and `_topic` (`G/application/bank.py:17-56`) copy the domain tree, and practice copies it again (`P/application.py:105`). Exporting the domain `Topic` would save about 25 lines, but practice would then see stems and evidence. The docstring says the narrow view is deliberate, so I would keep it.

## Tests

**SG-8** delete — Store tests that repeat handler tests, which already run on the real SQL stores. Net −73. Risk: low, the second check is then tested only through the handler. Evidence: compared each pair; the handler tests also make the change between the search and the commit.
- `T/test_map_store.py:181-203` (map differs in title, summary, order): covered by `T/test_submit_tree.py:488-512`; move over the assert that the whole database is unchanged.
- `T/test_map_store.py:206-226` (questions arrived meanwhile): covered by `T/test_submit_tree.py:515-539`; move over the same assert.
- `T/test_question_store.py:262-279` (topic changed): covered by `T/test_submit_questions.py:436-459`; move over the assert that no evidence is stored.
- `T/test_question_store.py:282-295` (file changed): covered by `T/test_submit_questions.py:409-427`; move over the no-evidence assert.

**SG-9** merge — The pause-before-commit scaffolding is written four times: `T/test_map_store.py:254-282`, `T/test_question_store.py:340-366`, `T/test_progress_db.py:125-147`, `T/test_practice_tests.py:299-323`. Replacement: one helper, and delete the last test, since `test_progress_db.py` `test_a_cancelled_add_stores_nothing` cancels the same `add`. Net −70. Risk: low. `T/test_db.py:18` covers the shared function but not each store, so the other store cases stay. Evidence: read all four; only `test_map_store.py` waits for the thread to finish, so the helper should use its way. [recheck #122]

**SG-10** merge — The builders `_passage`, `_topic`, `_checked`, `_change`, `_rows` and the database fixtures are rewritten in `T/test_map_store.py:49-107`, `test_question_store.py:40-98`, `test_citation_store.py:32-76`, `test_bank_reader.py:43-72`, `test_bank_transfer.py:50-93` and `practice_bank.py:97-105`. Replacement: one helper module. Net −60. Risk: low, defaults differ slightly between files. Evidence: read all six side by side. [recheck #122]

**SG-11** delete — The question-store copies of evidence tests: `T/test_question_store.py:157-198, 321-337`. They have the same names as `T/test_map_store.py:354-393` and test the same `store_evidence` and `evidence_by_owner`. Net −58. Risk: low, keep the one assert that a question without a handle is not `source_changed`. Evidence: for the question gate, `T/test_submit_questions.py:233-249` still checks that the handle is stored, and not stored for a file indexed again; `test_question_store.py:298-318` still checks the states.

**SG-12** merge — Practice review doubles and repeats, in `T/test_practice_reviews.py`. Net −58. Risk: low.
- `163-180` is a smaller case of `259-280` (removed between the two reads).
- `82-97` is a smaller case of `183-213`; move `match="none recorded"` there.
- `344-348` folds into a neighbor.
- `Racing` (twice) and `Recording`, plus `Stale` and `NoQuestions` in `T/test_practice_results.py`, become one wrapper.
- Evidence: read both files; the smaller cases' faults and asserts are all in the larger ones.

**SG-13** merge — `T/test_bank_transfer.py:428-563`: `FAULTS` and `CAUSES` are two dicts with the same keys (about 58). Use one dict: name → (change, cause). Net −55. Risk: none, no case is lost. Evidence: read both dicts; one test uses them, by key. [recheck #122]

**SG-14** delete — Cases of `T/test_practice_tests.py` tested elsewhere. Net −45. Risk: low. Evidence: read each pair. [recheck #122]
- `66-70`: `T/test_practice_rules.py:182-186`.
- `122-132`: rules `205-209`.
- `178-182`: the next test, `185-199`.
- `326-331`: rules `212-215` and the round trip in `test_progress_db.py`.
- `381-390`: `370-378`; move `match="no check"` there. Keep the removed-question case as one line.

**SG-15** merge — Fakes rewritten per file: `Admissions` (`T/test_submit_tree.py:92`, `test_submit_questions.py:146`, `practice_bank.py:61`; also four files of other areas: `test_subject_commands.py:99`, `test_import.py:182`, `test_run_handlers.py:107`, `test_export.py:153`), and `Holding`, `NoJobs`, `SlowDrop` (`test_submit_questions.py:623-653`, `test_practice_tests.py:237-265`). Move them to `T/fakes.py`. Net −35. Risk: low. Evidence: grep for the class names in `T/`, read nine of them. [recheck #122, #117]

**SG-16** merge — Six replaced-course tests each write the course swap again: `T/test_submit_tree.py:572-592, 721-734, 760-785`, `T/test_submit_questions.py:475-495, 839-856, 884-900`. One helper; every case stays. Net −35. Risk: low. Evidence: read all six.

**SG-17** delete — `T/test_practice_tests.py:426-448` (the container resolves three handlers), with its odd import above the docstring (lines 1-3). Net −24. Risk: none. Evidence: `tests/integration/test_practice_http.py:52` draws, checks and submits through the real app. [recheck #122]

**SG-18** merge — `T/test_practice_tests.py:142-175`: nine bad attempts repeat `FAULTS` in `T/test_practice_rules.py:225-250`. Keep two (one refused before the bank is read, one while grading) with "nothing is written". Net −22. Risk: low. Evidence: every case but "both" on a choice question has its twin in the rules list, and "both" is there too. [recheck #122]

**SG-19** merge — `T/test_submit_questions.py:826-836` becomes parameters of `553-571`, and `859-868` becomes asserts in `326-354`. Net −20. Risk: low. Evidence: read both pairs, same setup.

**SG-20** merge — The stalled-probe setup is written twice: `T/test_practice_tests.py:498-532, 565-595`. Net −15. Risk: low. Evidence: read both. [recheck #122]

**SG-21** merge — `FailingRag` and `RefusingRag` in `T/test_citation_lookup.py:171-181, 199-209` become one. Net −10. Risk: none. Evidence: read both, they differ only in which file fails, which becomes a parameter.

Small ones: `T/test_practice_rules.py:213` adds `"x" * 0`; `_ids` there (108-109) only calls `draw`; `T/test_topic_gate.py:292-293` repeats 280-289.

## Broken rules

**SG-23** rule — "ruff line length 100" (`.claude/rules/conventions.md`, Style). Too long, in characters: `G/ports.py:102` (117), `G/domain/topics.py:235` (115), `G/application/transfer.py:57` (107), `R/domain.py:39` (101), `T/test_question_store.py:272` (109), `T/test_topic_gate.py:239, 243` (107, 106). Net about +7. Risk: none. Cause: `pyproject.toml` has no `E501`, so nothing checks it. In other areas the same count found 15 more lines in `T/`, most in `T/test_run_handlers.py:212-219`. [recheck #122 for ports.py and transfer.py]

No other broken rule seen. Domain files import no framework, modules use only each other's package API, and only the container imports adapters (found by reading; `lint-imports` was not run).
`infra/progress_db.py:22` imports an exception from the practice module. Other infra files do the same, and I found no rule against it.

## Looks redundant, keep

- The gates' second checks inside the transaction (`check_stored`, `check_files`, `refuse_other_course`, the second `settle`): the guarantee itself.
- `_shape` in both `check_call` and `grade`: a single answer check calls only `grade`.
- The near-identical ports `CourseFiles`, `MaterialCatalog` and `Admissions` per module: the rule gives outbound ports to the consumer.
- `_NAME` in `R/domain.py`, `file_state`'s passed-in cause, and practice's own `Topic` and `Item`: they keep other layers out of the domain.
- The `_evidence_read` loop: it keeps the disk probe outside the subject's lock.
- `_code`'s string scans: no regex backtracking on agent text.
- The memory limits in `G/application/transfer.py`: a trust boundary. #122 moves these helpers to `infra/data_lines.py`.
- Concurrency tests at store level: the lock serializes handler calls, so only these reach the database lock.
- The deleted-index tests per handler: each tests a different handler.

## Also fix

- Fixed `asyncio.sleep(0.2)` waits in `T/test_practice_tests.py:321` and `T/test_progress_db.py:147` may be too short on a slow machine, and the test would then pass without proving the rollback. The helper of SG-9 waits for the thread instead.
