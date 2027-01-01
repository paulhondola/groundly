# Groundly Code cleanup — Every part earns its place

**Draft for Paul · 1 January 2027** · [Component](https://github.com/paulhondola/groundly/issues/246) · [Architecture](2026-12-09-v2-architecture-design.md) · [Extraction](2026-12-27-v2-extraction-design.md) · [Backup and sharing](2026-12-26-v2-backup-and-sharing-design.md) · [Release](2026-12-31-release-design.md)

**Rule files changed:** `.claude/rules/architecture.md`, `.github/workflows/ci.yml`, `.github/hooks/impeccable.json`

## Intent and scope

The code and its tests follow the project's rules, and hold nothing that no one needs. An audit of `main` at `d482f94b` read every area and listed what to delete, merge or simplify. The owner decided what goes. About 9,300 of some 142,000 lines go, 3,700 in code and 5,600 in tests, by estimate. The estimate is not a goal.

Behavior stays the same, apart from [four small exceptions](#what-changes-for-a-student). No guarantee about citations, study data, privacy or security gets weaker.

| Card | Area | Findings | Waits for | Lands before |
| --- | --- | --- | --- | --- |
| [`cleanup-tooling`](https://github.com/paulhondola/groundly/issues/253) | Import contracts, CI, leftovers of v1 | [list](2027-01-01-code-cleanup-findings-tooling.md) | nothing | `cleanup-cli` |
| [`cleanup-agents`](https://github.com/paulhondola/groundly/issues/249) | Bridge, sandbox, relay, telemetry | [list](2027-01-01-code-cleanup-findings-agents.md) | #117 | `cleanup-cli` |
| [`cleanup-rag`](https://github.com/paulhondola/groundly/issues/247) | `services/rag`, `tests/rag` | [list](2027-01-01-code-cleanup-findings-rag.md) | #112, #113 | #114, `cleanup-cli` |
| [`cleanup-bench`](https://github.com/paulhondola/groundly/issues/248) | `bench`, `tests/bench` | [list](2027-01-01-code-cleanup-findings-bench.md) | #112, #113 | #114, `cleanup-cli` |
| [`cleanup-study`](https://github.com/paulhondola/groundly/issues/250) | Grounding, practice, retrieval | [list](2027-01-01-code-cleanup-findings-study.md) | #112, #117, #122 | #118, `cleanup-cli` |
| [`cleanup-courses`](https://github.com/paulhondola/groundly/issues/251) | Subjects, sharing, indexing, `subject.db` | [list](2027-01-01-code-cleanup-findings-courses.md) | #112, #117, #122 | #118, `cleanup-cli` |
| [`cleanup-jobs`](https://github.com/paulhondola/groundly/issues/252) | Jobs, runs, system, infrastructure, hosts | [list](2027-01-01-code-cleanup-findings-jobs.md) | #112, #117, #122 | #118, `cleanup-cli` |
| [`cleanup-page`](https://github.com/paulhondola/groundly/issues/255) | `apps/ui`, `tests/browser` | [list](2027-01-01-code-cleanup-findings-page.md) | #117, #122 | #130, then #118 |
| [`cleanup-cli`](https://github.com/paulhondola/groundly/issues/254) | CLI, client, contracts, the suites across packages | [list](2027-01-01-code-cleanup-findings-cli.md) | every card above | |

**Why this order.** #112 `engine-choice`, #113 `semantic-chunking`, #117 `usage-limit` and #122 `backup-restore` are changing this code now. #112 raises the version of `subject.db` and changes grounding, sharing, the hosts and the wiring, so the three server cards wait for it too. #114 `thesis-results` measures the cleaned code. #130 `material-reader` and #118 `run-progress` build on the cleaned page. `cleanup-cli` is last, because a test across packages and a test inside one often cover each other: if two cards cut at the same time, both could go.

**Not in this component:** new features, faster code, bugs other than the small ones each list names under "Also fix", and the generated files. `.servo/hooks`, `.claude/hooks` and `.claude/settings.json` are cleaned in a PR of their own, which Paul merges, because deliveries may not change them.

**Left alone on purpose:** the Colab runner and `bench/acceptance/offline.py`, both decided again after #114; the thread handling of RAG's routes and the link checks of its extraction cache; the trace-privacy tests that send private text through the tools. Each list also names, under "Looks redundant, keep", what carries a guarantee.

## How a card works

1. **Check again.** The lists were made by reading, on one commit. When a card starts, each of its findings is checked on `main`. One that no longer holds is dropped, and the PR says so. New ones of the same kind, in code that #112, #113, #117 or #122 added to the card's area, may be added. The plan names them.
2. **Prove before deleting a test.** A list names the test that still covers a deleted one. Break the behavior once, and that other test must fail. If it doesn't, keep the test or move its assertion first. This isn't needed for a test that only tests a fake, a constant or code that goes in the same PR.
3. **Merge without losing a case.** A merged test keeps every input and every assertion of its parts.
4. **Delete code only when nothing uses it.** Search source, tests, `bench`, `tooling`, the page, entry points and wiring, on the `main` of that day.
5. **Keep commits apart.** Deletions, merges and the "Also fix" items are separate commits, so that one can be reverted alone.

A finding that turns out to need a new abstraction bigger than what it removes is dropped.

## Decisions that change

**`subject.db` upgrades start at version 7** (*`cleanup-courses`*). Today a file from version 2 on is upgraded in place, and the code still upgrades version 1 too. Only unreleased builds wrote versions 1 to 6. On 1 January 2027 every `subject.db` of the only home in use was at version 7. From this card an older file is refused with a message that names its version, and nothing is changed in it. The upgrade from 7 that `engine-choice` brings stays, with its tests, and so does the rule: from 7 on a file is upgraded in place, never rebuilt. *Cost:* a course last opened by an older build can't be opened. *Alternative:* keep them: about 500 lines, mostly tests, for files that no longer exist.

**Course folders that builds before `replace-safety` set aside are no longer recognized** (*`cleanup-courses`*). Nothing has written `transfers/replaced/` or `transfers/replaced-copies/` since then, and the home in use has neither. From this card they are ordinary leftovers, which the next start deletes. This replaces the row "Something set aside without an owner, from an earlier Groundly" in the [Backup and sharing spec](2026-12-26-v2-backup-and-sharing-design.md). A set-aside course with an owner file is handled as today. *Alternative:* keep the code: about 250 lines for folders that no longer exist.

**A `domain` file may import the shared worker exceptions** (*`cleanup-jobs`*). The rules say both that `domain` imports nothing from other layers and that modules may reach the exceptions in `infra/workers.py`. One file does it. The rule now names the exception.

**Import contracts cover more** (*`cleanup-tooling`*). One contract holds for every module, so a new one needs no new contract. Two are added: a module's `domain`, `application` and `ports` import no database library or database file, and no module imports Dishka or a web framework. The code obeys both today.

**The page's feature folders don't depend on each other in a circle** (*`cleanup-page`*). The architecture spec asks for this already, but only files are checked. Three pairs of folders break it: `courses` and `status`, `map` and `practice`, `jobs` and `events`. Three pieces move, and the lint or a test checks folders.

**The line length of 100 is checked** (*`cleanup-cli`*). About 100 lines are longer, because ruff's rule was never switched on. Each card shortens the ones in its files, and the last card switches the rule on.

## What changes for a student

- An old `subject.db` is refused, as above.
- An old set-aside folder is deleted, as above.
- The message for a file with too many pages no longer names `groundly config set`, a command that doesn't exist.
- Stopping or retrying a job uses the same words everywhere on the page.

## What holds for every card

- **A.** The PR lists each finding of its list as done, dropped or changed, with the reason for the last two. For each deleted test that covered behavior, it names the remaining test that failed when the behavior was broken.
- **B.** The OpenAPI file, the page's types, the MCP tools with their descriptions, and the CLI's commands and options are unchanged. No dependency is added.
- **C.** No case is lost for verification, evidence, authorization, transactions, import and export, worker isolation or privacy. A test that `docs/v2/parity.md` names goes only together with its entry there, which then names the test that covers it.
- **D.** In the card's files, comments state intent and not history, and no Python line is longer than 100 characters.

## Acceptance: Must

**Tooling**

1. `cleanup-tooling`: [A to D](#what-holds-for-every-card) hold.
2. `cleanup-tooling`: One contract each covers the layers and the package API of all modules. A planted violation in every module, `runs` included, makes the contract fail and is named in the output. The two added contracts each fail on a planted import.
3. `cleanup-tooling`: CI runs the same jobs with the same steps as before, shown by a run on the PR.

**Agents**

4. `cleanup-agents`: [A to D](#what-holds-for-every-card) hold.
5. `cleanup-agents`: The bridge and the sandbox start through one shared function. The token is taken from the environment first, the port is written before the app is built, and traces are written before the socket closes. Both services end with Core, also when Core is killed.
6. `cleanup-agents`: No check in the sandbox policy, the launch or the bridge goes. A bridge test shows that the fake agent asked for permission before an allowed call.

**RAG and benchmarks**

7. `cleanup-rag`: [A to D](#what-holds-for-every-card) hold.
8. `cleanup-rag`: The pinned cache keys and `tests/rag/gate_answers.json` pass without being edited. An index and a cache built before the card are used without extracting, embedding or rebuilding anything.
9. `cleanup-rag`: The model catalog holds the same files, checksums, revisions and install folders as before, compared entry by entry on both platforms. Installed models stay installed.
10. `cleanup-rag`: `bench.acceptance.gate_decisions` shows no changed decision, and the retrieval benchmark on `default` gives the same ranks as the commit before the card.
11. `cleanup-bench`: [A to D](#what-holds-for-every-card) hold.
12. `cleanup-bench`: The retrieval, fusion, citation, gate and accuracy benchmarks still run, and a saved result gives the same numbers, digit for digit, before and after. Everything items 1 to 7 of the [Release spec](2026-12-31-release-design.md) need is there.
13. `cleanup-bench`: The corpus manifest holds the 100 rendered pages under their old numbers and the 40 pages marked `ref`, with only the fields that are used.

**Server**

14. `cleanup-study`: [A to D](#what-holds-for-every-card) hold.
15. `cleanup-study`: Both gates still check before the work and again in the transaction that stores the result. A test for each shows a change between the two being refused with nothing written.
16. `cleanup-courses`: [A to D](#what-holds-for-every-card) hold.
17. `cleanup-courses`: A `subject.db` at version 7 opens and, if `main` has a newer version, upgrades with its map, questions, citations and handles equal. One at version 6 is refused with its version in the message, and the file is unchanged, byte for byte.
18. `cleanup-courses`: With set-aside folders that have an owner file, every case of the table in the Backup and sharing spec but the last behaves as before. A link is never followed, and one failure doesn't stop the others.
19. `cleanup-courses`: Every store method that writes checks for a cancel before its commit. A test fails if that check goes.
20. `cleanup-courses`: The architecture map and `.claude/rules/architecture.md` say what the first two decisions above say.
21. `cleanup-jobs`: [A to D](#what-holds-for-every-card) hold.
22. `cleanup-jobs`: A `jobs.db` of every version that upgrades today ends with the same columns and version as before the card.
23. `cleanup-jobs`: Core still checks every reply of RAG. `.claude/rules/architecture.md` names the exception for worker exceptions.

**Page**

24. `cleanup-page`: [A to D](#what-holds-for-every-card) hold.
25. `cleanup-page`: No two feature folders depend on each other, directly or in a circle, and a check in CI fails when one is planted.
26. `cleanup-page`: The browser tests pass in all three browsers on the rebuilt page. Keyboard focus and announcements are as before.

**CLI and the suites across packages**

27. `cleanup-cli`: [A to D](#what-holds-for-every-card) hold.
28. `cleanup-cli`: Each CLI command gives the same text and exit code as before for a missing server and for a refusal.
29. `cleanup-cli`: Ruff checks the line length, and the whole repository passes. The nine findings files are deleted, and this spec no longer links to them. `bench/acceptance/gate_decisions.py` goes with its tests, because `cleanup-rag` was its last use.

## Acceptance: Later

Nothing is put off.

## Acceptance: Paul

Nothing needs Paul, apart from approving this spec.

## Risks accepted

- **The lists come from reading.** No cut was tried, except the import contracts, the `jobs.db` upgrade and one function, on scratch copies. Steps 1 and 2 above catch a wrong claim.
- **#118 starts later,** because it waits for #112 as well as #117 and #122.
- **Fewer tests find less.** What is deleted repeats another test, but a failure can then be harder to place.
- **A cut can still change behavior that no test covers.** Items 8 to 13 compare results for RAG and the benchmarks. Elsewhere the remaining tests and the review decide.
