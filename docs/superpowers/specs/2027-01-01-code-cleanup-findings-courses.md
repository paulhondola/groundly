# Findings for `cleanup-courses`

Part of the [code cleanup spec](2027-01-01-code-cleanup-design.md) · [Card](https://github.com/paulhondola/groundly/issues/251)

From an audit of `d482f94b` on 1 January 2027, made by reading. Lines and counts are from that commit, and line savings are estimates. `[recheck #N]` marks a file that card changes. A finding that no longer holds on `main` is dropped, not forced. `cleanup-cli` deletes this file.


Paths are short: `files.py` and `sql.py` are in `apps/server/src/groundly_server/modules/subjects/adapters/`, `subject_db.py` in `apps/server/src/groundly_server/infra/`, tests in `tests/server/` unless named in full.

## Code

### Decided by the owner

**SS-1 delete — set-aside folders in the layout before `replace-safety`.**
`files.py`: 84-87, 377-378, 421-422, 461-471, 568-569, 575-579, 606-609, 613-616, 620, 637-642,
649-657, 659, 733-738, 752-775, and the `.kept-` sentence at 449-452.
Since `replace-safety`, set-asides go to `transfers/set-aside-<id>/` with an `owner.json`. Nothing
creates a `transfers/replaced/<name>` or `transfers/replaced-copies/` folder any more; the code only
reads, renames, restores or deletes ones an older build left.
Replacement: none. Net −85 lines. Risk: **medium**. Such a folder can be the only copy of a course.
After the cut the next start deletes it as an ordinary leftover (`recover`, 658-663). Checked on 1 January
2027: the owner's home has neither folder, and nobody else has a v2 build.
It is a decision change: `docs/superpowers/specs/2026-12-26-v2-backup-and-sharing-design.md:98` says
"Something set aside without an owner, from an earlier Groundly | As today", and
`docs/v2/architecture-map.md:382` repeats it.
Evidence: grep for `replaced-copies`, `transfers/replaced`, `.kept-` over apps, services, packages,
tests, tooling, docs and bench. Only `files.py` uses them, plus tests and docs. No v2 tag or release
exists (the latest is v1.9.0). `[recheck #122]`: that branch adds 16 lines to the file and touches
none of these. Tests: SS-8.

**SS-2 delete — upgrades of `subject.db` from schemas 1 to 6.**
`subject_db.py`: 276-325 (`_split_materials`, `_file_handles`), 358-359, 361-376, the Python name
`question_evidence_index` at 196 (the index itself stays in the schema), and the `without_path`/`UNSHOWN_CAUSE` import at line 9.
Replacement: schema 7 is the baseline of 2.0, and a file with an older version is refused by name, as
a newer one already is (about 4 lines). Net −70 lines. Risk: **medium**. A course not opened by a
current build before the cut could no longer be opened, and it holds the map and questions. Checked on
1 January 2027: every `subject.db` of the owner's home is at version 7.
It is a decision change. `.claude/rules/architecture.md`: "`subject.db` … is upgraded in place, never
rebuilt". The v2 architecture spec, line 140: "From schema 2 an earlier file is upgraded in place".
Only development builds wrote versions 1 to 6. The rule keeps holding from 7 on, and every upgrade
after 7, such as the one `engine-choice` brings, stays with its tests.
Evidence: callers and fixtures grepped; `UNSHOWN_CAUSE` stays used by `jobs/adapters.py`. `engine-choice` (#112)
changes this file, so this card waits for it. #122's restore doesn't lean on it: a backup holds data files, never a
`subject.db` (grep of its `sharing` code for schema versions and `subject.db`). Tests: SS-7.

### No decision needed

**SS-3 shrink — `subjects/__init__.py` and `sharing/__init__.py` export names no other module uses.**
Sharing: DATA_ENTRIES, FORMAT, MAX_DIRECTORY_BYTES, MAX_ENTRIES, MAX_MANIFEST_BYTES, PARTS,
REPRESENTATION_KIND, RESTS_ON, SPARE_BYTES, BundleFile, BundleManifest, Entry, Pin, expected_entries,
manifest_bytes, material_entry, parse_parts, read_manifest, sentence. Subjects: UNREADABLE, TreeNode,
build_outline, check_link.
Replacement: the tests that use them import from the module's `domain`. ExportSummary, ImportSummary,
ExportPart and Prepared stay: they are results of public messages. Net −41 lines (46 removed, about 5
more import lines in tests). Risk: low, imports only.
Evidence: word grep of each name over the server source outside its own module, on this branch and on
#122's. `tests/architecture/test_module_api.py` checks only that `__all__` matches. `[recheck #122]`:
it adds 72 lines to `sharing/__init__.py`.

**SS-4 shrink — the same transaction wrapper in thirteen store methods.** `sql.py:68-296`.
Each method repeats "no file → this answer", `engine = …`, `def work`, `with engine.begin()`,
`return await run_unit_of_work(work)`.
Replacement: `_reading(subject, absent, work)` with one snapshot, and `_writing(subject, work)`, which
starts with `BEGIN IMMEDIATE` and checks for a cancel before the commit. `drop_removed` (226-239)
becomes one DELETE with a subquery per file. Net −30 lines. Risk: low, if the locks stay: `switch`
(174) and `begin_delete` (196) read, decide and then write, so they must hold the write lock before
they read. `course`, `indexes` and `reread` need their explicit `BEGIN` for one snapshot.
Evidence: test_subjects_store.py covers `reread`, `switch`, both deletion steps, `drop_removed`,
`record_scan` and `record_import`; test_subject_commands.py covers `indexes` and `course_index`;
test_subject_catalog.py:246 covers `records`. The cancel before a commit is tested only on
`run_unit_of_work` itself (test_db.py:15), so no test would notice a store method that lost its
`check()`. Add one for `_writing`.

**SS-5 shrink — rows built by eleven positional arguments, and one empty result built twice.**
`indexing/application.py`: 446-459, 520-534, 653-656, 669-672.
Replacement: defaults on `Material` for the fields without an outcome (`pages=None, chunks=0,
error=None, indexed_at=None`), and one `_cancelled(subject)` for the two identical
`IndexRun(nothing, stopped_on_cancel=True)`. Net −14 lines. Risk: none.
Evidence: read all four constructors of `Material` in `src`. `[recheck #122]`: it adds 17 lines to
`subjects/domain.py`, where `Material` is.

**SS-6 shrink — `_prepare` reads the exception of its task by hand.**
`indexing/application.py:820-845`. `asyncio.gather(..., return_exceptions=True)` already does so, which
makes `consume_prepare`, the second gather and the last `if` redundant.
Replacement: wait; return True if `prepare` isn't done; `prepare.result()`; `return cancel.is_set()`;
in `finally`, cancel both and gather. Net −10 lines. Risk: low.
Evidence: I ran the short version alone with a normal end, an error, a cancel, and an outside cancel
with a failing cleanup: same results, no unretrieved exception.
`test_external_cancel_during_prepare_…` (test_handlers.py:1239) covers the last case.

**SS-17 shrink — the same try-and-log loop six times.** `files.py:622-663`, in `recover`.
Replacement: one `_attempt(what, act, *args)`. Net −10 lines, or −4 after SS-1. Risk: none.
Evidence: read; `test_recover_never_raises` and the put-back tests cover it. `[recheck #122]`

Under 5 lines each, −7 together. `[recheck #122]` for all but the second.
`sharing/application.py:489-496` can call `_record` (175-181) with an outcome argument (−3).
`sql.py:280-282` repeats its port's docstring (−3). `SubjectCatalog.stage` returns a path that `src`
never reads (−1; test_subject_catalog.py does).

## Tests

### Follow SS-1 and SS-2

**SS-7 delete — the upgrade tests (only with SS-2).** test_subject_db.py: the scripts of schemas 1 to 6
and their rows (23-292), `_old` and its helpers (300-319, 339-371), 376-502, 505-507, 654-667, 680-698.
Net −425 lines. Risk: as SS-2.
Still needed: one test that an older version is refused by name, and
`test_two_processes_can_open_an_old_file_at_once` (523-536) on a new file, because creating one takes
the same lock. `test_deleting_a_material_…` (539)
and the `version=None` case of `test_deleting_evidence_…` (516) stay, the first on rows of its own.
`test_the_upgrade_decides_activity` is covered by `test_the_first_indexed_file_activates` (733), whose
outcomes are at an old revision too.

**SS-8 delete — tests of the old set-aside layout (only with SS-1).** test_subject_registry.py: delete
588-629, 745-765, 802-811, 855-886, 1517-1524 and 1578-1587. Shorten 542-585 and 632-656. Drop the
legacy lines from 431-439, 814-852 and 1265-1274. In tests/integration/test_core_process.py (729-760)
the same test starts from a `set-aside-` folder. Net −165 lines. Risk: as SS-1.
Rewrite, don't drop, onto `set-aside-`: never following a link, one failure not stopping the others
(659-665), `remove` under another spelling (768-778), an undeletable folder (781-799).
What covers the rest in the new layout: 1026, 1047, 1407, 1421, 1444, 1453, 1527.
`[recheck #122]`: that branch only appends to the file.

### No decision needed

**SS-9 delete — `InMemorySubjectStore`.** fakes.py:13-125, and the `memory` variant of the `store`
fixture (test_subjects_store.py:42-46).
It is a second version of the store's outcome rules (113 lines), and some tests already have to prove
that the two agree. The real store works on a temporary file with no service, and `_sql_world`
(test_handlers.py:1357) uses it for 27 worlds already. Conventions: "pytest with SQLite files and
stub embedders".
Replacement: `SqlSubjectStore(SubjectDatabase(home))`. `FailingOnceStore`, `Removing` and `Failing`
subclass that, and reads of `store.rows[…]` become `_rows(w)`. Net −95 lines. Risk: medium. The real
store refuses a course without a manifest, so a few setups need one. Used in 8 test files, and
tests/security/test_linked_folders.py is one of them. The suite gets slower by one small SQLite file
per test. `[recheck #122]`: it changes another class of fakes.py.

**SS-14 merge — setups and branches repeated in test_handlers.py.** Net −37 lines. Risk: none.
526-533 is the "no file" case of 476-493 once that one also counts the requests (−9). The
`if reader == "search" … else …` blocks at 1942-1948, 1961-1979 and 1993-1999 become one `_read(w,
reader)` (−18). The `labs` folder is made by hand in six tests (−10). SJ-20 below names the
same folders and reader tests: count them once.

**SS-11 delete — tests that a method delegates.** test_subject_catalog.py:69-90 and, but for its
`records` asserts, 246-265. Net −32 lines. Risk: low.
Linking twice is covered by test_handlers.py:663-672. Saving, scans, rereads and removals are covered
by test_subjects_store.py on the real store, and every run in test_handlers.py goes through the
catalog. Keep the `records` checks for a missing course: that rule is the catalog's own.

**SS-10 merge — three import tests that repeat another.** test_import.py, net −30 lines. Risk: none.
`test_the_steps_run_in_order_…` (542-546) is a subset of the next test, which compares the whole log
(549-553). `test_a_refused_answer_places_nothing` (584-593) is the `citations` case of
`test_a_failure_at_any_step_…` (653-663). `test_an_unreadable_subject_file_…` (1019-1027) is the
`SourcesFileInvalid` case of `test_a_failed_import_keeps_the_named_sentence` (974-998).
`[recheck #122]`: it changes the file, not these tests.

**SS-12 merge — one call written out 26 times.** test_subject_commands.py:577-1032 builds
`SwitchIndexHandler(registry, store, FakeJobs(), …).handle(SwitchIndex("demo", …))` 15 times and the
delete handler 11 times, 3 or 4 lines each.
Replacement: `_switch(…)` and `_delete(…)` beside `_two_index_course`. Net −25 lines. Risk: none.
`[recheck #122]`: it changes 21 lines of the file.

**SS-15 merge — the tests of a bad `sources.toml` entry.** test_subject_registry.py:269-285 joins the
table at 90-104. Its third case, mode `moved`, repeats mode `copy` there. The class `_Cut` is defined
twice (212-213 and 668-669). Net −21 lines. Risk: none. `[recheck #122]`: it only appends.

**From the neighboring areas,** because they are in the same files (`S` is `apps/server/src/groundly_server`, `T` is `tests/server`):

**SJ-20** merge: `T/test_handlers.py`, 2,003 lines. Despite its name it tests indexing and retrieval. Net −60, without the cut already counted as SG-22. Risk: low, no case is lost.
- The `labs` folder with one file is built six times (906, 1533, 1560, 1579, 1659, 1707): a helper.
- `RagHit` with its explain part is written out at 990-1007 and twice at 1113-1147: lift the `hit()` helper that 980 already has.
- The reader tests at 1926, 1957 and 1987 branch on `reader` by hand: one `_read(w, reader)` helper.
- `FakeRag.health` has no caller.

**SG-22** delete — `T/test_handlers.py:893-900` (unknown file never returned). `test_search_drops_unknown_file_together_with_its_explain_entry` (from 1101) checks the same drop and the same log line. Net −10. Risk: none. Evidence: read both.

## Broken rules

**SS-16 rule — comments that tell history.** `.claude/rules/conventions.md`: "Comments and docstrings
state intent and invariants, never history." Net 0 lines, risk none.
- `indexing/application.py:64`: "…never course material, as v1 skipped it." Drop the last clause.
- `subject_db.py:172`: "Phase 7's answers refer to ids". Say "stored answers refer to ids".
- `subject_db.py:278` ("An earlier build stored causes as they were raised") and `:303` ("before there
  was a table for them"). Borderline, because they explain upgrade code. They go with SS-2.
- Test names: `test_a_manifest_without_one_is_written_as_before` (test_subject_registry.py:389) and
  `test_leftover_phase_1_data_is_refused` (test_handlers.py:739).

No layer or import rule is broken here. All three `domain` files import only the standard library,
contracts and `infra/workers.py`, which the rules allow.

## Looks redundant, keep

- `SwitchIndexHandler` checks everything again under the admission: RAG is asked before it.
- The name check in the request, the job and the placing (`refuse_taken`): each closes a different gap.
- `ZipBundles` reads the zip's end record by hand before `zipfile` does: it bounds memory on a
  stranger's file. Also `_stays`, which checks names as Windows joins them.
- Export reads back the manifest it is about to write: it proves that import accepts it.
- The repeated cancel checks in the import job, and the `check()` before each commit.
- `_same_drive` and `_stayed` asked several times in one scan: a pulled drive must not read as deleted.
- `_sync`, `_sync_folder` and the owner file written first: a power loss never leaves a course without
  an owner.
- The `O_NOFOLLOW` walk in `material_files.py`.
- `_cancellable` in sharing beside `_prepare` in indexing: the first must wait for RAG's build to end.
- `SubjectCatalog`'s one-line methods: one adapter for the narrow ports of several modules.
- The name rule and the ignored folders written in both sharing and subjects/indexing: they keep
  sharing's domain free of other modules, and test_bundle_format.py:358-375 holds them equal.
- test_ignore_rules.py:331-408 pulls a drive through the whole app, and test_drives.py:171-205 does the
  same twelve ways below it. Only the first proves that evidence stays current, a mandatory case:
  test_drives.py uses a stand-in for the evidence check. (This was SS-13, withdrawn.)
- The table of 90-odd manifest faults in test_bundle_format.py: a trust boundary, one case a line.

## Also fix

- Nothing would notice a store method in `sql.py` that lost its cancel check before the commit. SS-4 asks for that test.
