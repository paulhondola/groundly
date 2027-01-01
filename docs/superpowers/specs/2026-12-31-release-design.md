# Groundly Release — 2.0 on Apple Silicon, and the thesis measurements

**Design approved · 31 December 2026** · [Component](https://github.com/paulhondola/groundly/issues/105) · [Architecture](2026-12-09-v2-architecture-design.md) · [Cards](2026-12-24-feature-cards-design.md) · [Parity matrix](../../v2/parity.md) · [Baseline](../../v2/baseline.md)

**Rule files changed:** `AGENTS.md`, `.claude/rules/architecture.md`, `.claude/rules/conventions.md`, `.github/workflows/ci.yml`, `.github/workflows/publish.yml`

## Intent and scope

Groundly 2.0 is released as soon as the core is finished: index a course, search it, map it, write questions, take a test and get it graded, on a Mac. Everything after that ships in small releases. The thesis measurements run beside this and don't hold it up.

| Card | What it brings |
| --- | --- |
| [`thesis-results`](https://github.com/paulhondola/groundly/issues/114) | Chunkers, engines and fusion methods measured again in one session, on more courses and queries |
| [`install-macos`](https://github.com/paulhondola/groundly/issues/126) (was `install-any-platform`) | One wheel, installed and tested on a clean Mac in CI, and published by a version tag |
| [`release-2-0`](https://github.com/paulhondola/groundly/issues/127) | The security review, the comparison with v1, the guide, the notes and version 2.0.0 |

**Order.** `install-macos` comes before `release-2-0`. `thesis-results` waits for `mineru-engine` and `semantic-chunking`, and neither of the others waits for it.

**What 2.0 waits for:** `install-macos`, `replace-safety` ([#120](https://github.com/paulhondola/groundly/issues/120)), `sandbox-leftovers` ([#78](https://github.com/paulhondola/groundly/issues/78)), and the bugs [#182](https://github.com/paulhondola/groundly/issues/182), [#185](https://github.com/paulhondola/groundly/issues/185) and [#186](https://github.com/paulhondola/groundly/issues/186).

**What comes after 2.0, as 2.x:** backup and restore, pairing, sharing on the page, Codex, the usage limit, run progress, MinerU, engine choice and semantic chunking. Those cards don't change. Any of them that is merged by then is simply part of 2.0.

**Not in this component:** Linux and Windows as supported systems (the parked card `install-linux-windows`), moving the website to a repository of its own (the [repo split](2026-12-31-repo-split-design.md) does that), reading v1's data, and v1's figures for torch against MLX and for energy.

## What was checked first

On 31 December 2026, on the Mac (M1 Pro, macOS 27.3, uv 0.14.0, Python 3.14.6), in a temporary folder outside the repository.

| Doubt | Result | Consequence |
| --- | --- | --- |
| Can one wheel hold all packages? | Yes. The nine packages and the root build into one wheel of 827 kB, with the page in it. | One wheel. |
| Does it run outside the workspace? | Not as the code is: `groundly_contracts/runtime.py` looks up the version of `groundly-contracts`, which is then no installed package, and every command fails. With that line changed, it started, indexed the five test files, searched, served the page and stopped. | The lookup changes. |
| Does a student get what CI tested? | No. An ordinary install had about 55 packages in other versions than `uv.lock`, among them torch 2.16.0 for 2.15.0 and sse-starlette 5.0.1 for 3.7.1. | The wheel pins them. |
| Can the wheel name every locked version? | Yes, it installs without a conflict, and the five versions compared match. Only `groundly --help` was run on it. | The full run is an acceptance item. |
| Does uv's override for `opencv-python` reach a student? | No, an override isn't part of a wheel. Docling then installs `opencv-python` beside `opencv-python-headless`. | It is pinned to the same version. |
| Which names are free on PyPI? | `groundly` is Paul's, at 1.9.0. The nine others don't exist. | None is needed. |
| Is an install by name safe to test? | Only with a version. Asked for `groundly`, uv took 1.9.0 and ignored the 2.0 development wheel. | Tests check which version answers. |
| Is anything left of v1's publishing? | The GitHub environment `pypi` is there, `publish.yml` was deleted with v1. Whether PyPI still trusts them is unknown. | Same names again, tried with `2.0.0rc1`. |

Not tried: agent runs, `groundly mcp`, `groundly skill install` and a model download from the installed wheel. They are acceptance items.

## Approaches

1. **One wheel (chosen).** One name, one upload, and a student can't get packages of two versions. *Cost:* a build step puts the packages together, and the wheel has to be tested by itself, because the workspace doesn't show its faults.
2. **Ten packages on PyPI.** The workspace builds them already. *Cost:* nine more names to set up and keep, and a publish that stops halfway leaves a version that can't be installed.
3. **Install from GitHub.** No PyPI. *Cost:* the student needs git and the workspace, and v1's users have `groundly` from PyPI.

## Packaging

*`install-macos`.*

- **One wheel `groundly`** holds all packages, the built page and the skills. The workspace stays as it is: nine members, each installed and tested alone, with their import rules.
- **Its requirements name no `groundly-*` package.** They list every third-party package `uv.lock` installs for a student, direct or not, at the locked version and with its platform and Python markers, and `opencv-python` at the version of `opencv-python-headless`. A test compares the wheel with the lockfile. *Cost:* a security fix in a dependency reaches students only with a Groundly release. *Alternative:* version ranges, which install combinations nobody has tested.
- **Extras.** `groundly[research]` becomes an extra of this wheel when `mineru-engine` lands, pinned the same way. Until then there is none.
- **The version** is looked up so that it works in the wheel, in the workspace and in a member installed alone.
- **Supported:** Macs with Apple Silicon and macOS 14 or later, Python 3.11 to 3.14. The wheel isn't blocked elsewhere. The README says that Linux and Windows aren't supported yet, although parts are built and tested there. The Linux and Windows jobs of CI stay.

## Publishing

*`install-macos`.*

- A tag `v<version>` on a commit of `main` starts `publish.yml` in the environment `pypi`. It refuses a tag that differs from the version in the package, or a commit that isn't on `main`.
- It builds the wheel once, runs the [clean install](#the-clean-install) on that file, and uploads the same file. Only the upload step's job may ask for the identity PyPI checks.
- `2.0.0rc1` goes first. An ordinary install skips it. `install-macos` sets that version in every package, and `release-2-0` sets 2.0.0.
- **Paul decides on every release and pushes every tag.** The head bot may suggest one when merged work is worth it. It never tags.
- **Numbers after 2.0.0:** 2.1, 2.2 and so on when a student gets something new, and 2.0.1 for fixes alone.

### The clean install

A macOS job of CI builds the wheel and installs it with `uv tool install`, in an environment that has neither the repository nor its packages. It checks that the version that answers is the one built. Then it starts Groundly, indexes the test course, searches, reads a page through `groundly mcp`, installs the skills, opens the local page and stops, and looks for processes left over. The whole run uses one Python version. On 3.11, the oldest one supported, the wheel is also installed and started. It runs on `main`, before a publish, and on a PR that changes packaging, a dependency or how a process starts. On a PR the models come from CI's cache.

## Browsers

*`install-macos`.* The page's critical tests run in Firefox and WebKit on a PR that changes `apps/ui` or `tests/browser`, on `main`, and before a publish. That needs a CI job of its own, because today's `browser` job also runs for every package. Chromium stays as it is. A first trial decides: if the page itself needs fixes, they become a card, that browser waits for it, and the README names it.

Critical are: opening a course, adding one, reading a cited page, taking a test and seeing its result.

## The release

*`release-2-0`.*

**Parity.** 2.0 no longer waits for every v1 capability. A row stays `pending` until its card lands, and the test allows it. The release notes list what 1.9 had and 2.0 doesn't, taken from those rows. *Why:* backup, pairing and sharing on the page don't belong to the study loop, and waiting for them keeps everything else from being used. *Cost:* whoever updates from 1.9 loses them for a while. *Alternative:* full parity first, as decided until now. It stays the goal before the thesis is submitted.

**v1's data.** 2.0 doesn't read it and doesn't change or delete it. The notes say so, and how to stay on 1.9.

**Leftovers.** Of the open `later` and `bug` issues, 2.0 waits only for what breaks the main path, study data, citations, privacy or security on a Mac. Each other item stays open. Paul gets one list with that split, and can move an item.

**Security review.** It covers every HTTP route, MCP tool, worker route and process that 2.0 contains, and the wheel and its publishing. It starts from the points that earlier phases kept out of the public issues, which Paul has. Findings go to Paul first, not into a public issue. Later cards that open something new, above all `remote-pairing` and `backup-restore`, get a review of their own before they ship.

**Compared with v1.** The [baseline's](../../v2/baseline.md) 200 files and 50 queries, on the same Mac: median of three index runs from nothing, and one retrieval run. Each metric gets a verdict: better, the same (inside v1's range, where there is one) or worse. If a hit rate is worse, Paul decides whether to release. Anything else that is worse goes into the notes.

**For students.** The README is an install page and the guide shows how to connect an agent. The website gives the version, says which systems are supported, and marks what isn't built as planned.

## Thesis results

*`thesis-results`.*

### What is compared

One thing changes at a time, from the default index:

| Index | Engine | Chunker | Courses |
| --- | --- | --- | --- |
| Default | Docling | structural | all five |
| Fixed | Docling | fixed | all five |
| Semantic | Docling | [semantic](2027-01-01-semantic-chunking-design.md) | all five |
| Granite | Granite | structural | `apd`, `pm` |
| MinerU | MinerU | structural | `apd`, `pm` |

- Both fusion methods, `rrf` and `score-sum`, search every index. That costs searches, not indexing.
- The other combinations of engine and chunker aren't run. So nothing is said about how the two affect each other, and the record says that.
- Semantic is also compared with Fixed, because the two split most slides the same way. Its settings were fixed before the new questions existed, and no result changes them. Decided on 1 January 2027; until then it was to be added in a later session.

### Courses and queries

The courses are `apd`, `pm`, `lftc`, `pdss` and `bia`. Each gets 50 new questions, made the same way:

1. A script draws pages at random, with a fixed seed, from the original PDFs and images. It doesn't look at any index, so no chunker or engine is favored.
2. Claude reads the picture of that page and writes one question a student could ask, in the page's language and not in its wording. It sees no search result. A page nobody would ask about, such as a title or an empty one, is skipped and counted, and the next one drawn.
3. The label is the file and page. Paul checks 10 of each course, drawn at random. If more than 2 of the 10 are bad, that course's set is made again.

The sets are frozen before the first measurement. The older ones, 50 queries for `apd` and 30 for `pm`, are reported apart, because today's chunker was accepted on the `apd` set.

**Paul agreed** that these pages are sent to Claude. They go nowhere else.

### Measures, fixed now

- **Chunkers and engines:** for each query, 1 divided by the place of the first passage from the right file within one page of the label, among the 8 results of a normal search (`rrf`, reranked), or 0.
- **Fusion:** the same among the 50 fused passages without reranking, as `search-fusion` did, because reranking hides the fused order.
- **Difference** to the default index or to `rrf`: the mean, its 95% interval from 10,000 resamples of the queries with a fixed seed, how many got better, worse or stayed equal, and a two-sided sign test. For each course, and over all its courses together, resampled within each course.
- **Reading it:** the intervals and tests aren't corrected for the number of comparisons, and the record gives that number. At or above 0.05 the result is "not distinguishable on these queries", never "equal".
- **Also:** exact page and page within one in the first 8, time and peak memory of the first reading, search time, size of the index, and failed files. A page that wasn't read counts as not found.
- **Reading accuracy** on the 100 rendered pages, for the three engines, as the [Extraction spec](2026-12-27-v2-extraction-design.md#reading-accuracy) defines it.

A page can have more than one right answer in a course, and only one is labelled. That lowers every score, for all alike.

### One session

- Everything is measured again, on one commit with a clean checkout, on the Mac, on AC power, one run at a time with nothing else using the GPU. Older figures stay in the baseline as history.
- With Docling, `apd` took about 5 minutes to read, and with Granite about 30. The times for `pm` and for MinerU aren't known. The card reads one course with each engine first, and gives Paul the expected total before the rest starts.
- The benchmarks take the course, its files and its queries as arguments. The fusion comparison names `apd` in the code today and takes neither that nor a preset.
- The three Colab runs on a T4 go into a hardware table of their own. Their times aren't compared with the Mac's.

### The record

One document holds the inputs, models, hardware and commit of every run, the results, which combinations were run and why, and the changed files of each extension with packaging and tests counted apart, from [What one more engine costs](../../v2/engine-costs.md), the [fusion spec](2026-12-25-v2-search-fusion-design.md#proving-the-extension) and the baseline.

The website's Research page shows the same numbers. It drops the promise of energy per page, and says what was measured of what it calls planned.

Counts and scores are public. Questions, file names, paths and course text never enter this repository.

### Where the thesis data lives

**Decided by Paul on 31 December 2026**, in the [repo split](2026-12-31-repo-split-design.md). This repository is public, so the data goes to a private one, `groundly-thesis`:

- **There:** the record, the question sets and topic maps, the raw results, the tables and the scripts that make them, and the thesis text. GitHub holds the second copy.
- **Here:** the benchmarks' code, and in `docs/v2/baseline.md` the numbers the Research page shows, since a public page can't link to a private record.
- **Only on the Mac:** the courses' original files, in `bench/reference/`. The record gives their digests.

## Acceptance: Must

**Thesis results**

1. `thesis-results`: The data's place is decided and written into this spec before the card starts.
2. `thesis-results`: The question sets are made as [described](#courses-and-queries), frozen before the first measurement, and the record gives the seed, the skipped pages and the result of Paul's check for each course.
3. `thesis-results`: Every row of [the table](#what-is-compared) has run with both fusion methods, on one commit in one session, and each comparison is reported with the measures above, whatever they say.
4. `thesis-results`: The benchmarks take course, files, queries and preset as arguments. Made-up data tests the new resampling within courses and a query without a hit.
5. `thesis-results`: The record holds everything [it should](#the-record), names what wasn't run and why, and reports the older question sets and the Colab runs apart.
6. `thesis-results`: Every number on the Research page is in the record, and nothing there is still called planned that was measured.
7. `thesis-results`: No question, course text, file name of a course or private path is in this repository, its issues or the website.

**Install**

8. `install-macos`: The build gives one wheel, `groundly`, that holds every package, the page and the skills. Its requirements name no `groundly-*` package, it carries every extra the root package declares by then, and a test fails when either differs from `uv.lock`. Every package has the version `2.0.0rc1`.
9. `install-macos`: The [clean install](#the-clean-install) passes in CI on a Mac, with the pinned wheel, and fails if another version answers.
10. `install-macos`: The version is right in the wheel, in the workspace and in each member installed alone.
11. `install-macos`: On the Mac, from the installed wheel and an empty home: `groundly models install` downloads the models, and one real Claude run from the page builds a map in the sandbox.
12. `install-macos`: `publish.yml` refuses a tag that isn't the package's version and a commit that isn't on `main`, uploads the file that was tested, and gives only the upload's job the right to identify itself. A test covers both refusals without publishing.
13. `install-macos`: The critical tests run in Firefox and WebKit [as described](#browsers), or a card and the README name what a browser still lacks.
14. `install-macos`: The README installs Groundly with one command, and says that Apple Silicon is supported and what is missing on Linux, WSL, Windows and Intel Macs. The development notes stay reachable.
15. `install-macos`: `.claude/rules/architecture.md` says one wheel with pinned requirements, `.claude/rules/conventions.md` says when each browser runs, and `AGENTS.md` names any new check.

**Release**

16. `release-2-0`: Everything [2.0 waits for](#intent-and-scope) is merged, and every open `later` and `bug` issue is on one list, split into what holds up 2.0 and what stays open.
17. `release-2-0`: The security review is done and covers [everything named](#the-release). Each finding is fixed or given to Paul with what it would cost.
18. `release-2-0`: The comparison with v1 is in the baseline, with a verdict for each metric.
19. `release-2-0`: Each high-risk row of the parity matrix whose feature is in 2.0 names its v2 test, and the parity test checks it.
20. `release-2-0`: On a copy of a v1 home, 2.0 starts and indexes a course, and every file v1 left for its courses is unchanged.
21. `release-2-0`: The guide connects an agent over HTTP and over `groundly mcp`, and each command in it was run on an installed Groundly.
22. `release-2-0`: The release notes name what is new, what 1.9 had and 2.0 doesn't, that v1's data isn't read, and the supported systems. The website agrees with them.
23. `release-2-0`: The slowest reading of a course's test history is measured. Above half a second it is made lighter.
24. `release-2-0`: Every package has the version 2.0.0.

## Acceptance: Later

25. `install-macos`: A bot that suggests a release. Until then Paul decides from the board.
26. `release-2-0`: The open points about tools and tests in 8a's retrospective. Until then they stand there.
27. `release-2-0`: One event stream across tabs, and updating a map from the page. Until then each tab has its own stream, and a map is updated through the student's agent.

## Acceptance: Paul

28. `install-macos`: Push `v2.0.0rc1` after the card's merge, and set up the publisher on PyPI if it refuses. *Access.* After the merge. An agent then installs it by name with its version and repeats the clean install.
29. `thesis-results`: Put the original files of the five courses in `bench/reference/` on the Mac. *Access.* Before the card starts. The record then gives each course's digest.
30. `thesis-results`: Check 10 questions of each course. *Judgment.* Before the measuring starts.
31. `release-2-0`: Look through the list of leftovers, any security finding left open, and a hit rate that is worse than v1's, and say whether 2.0 can ship with them. *Judgment.* Before the merge.
32. `release-2-0`: Go through [#193](https://github.com/paulhondola/groundly/issues/193). *Judgment and access.* After the merge, before the tag.
33. `release-2-0`: Push `v2.0.0`, once `2.0.0rc1` was installed by name and passed. *Access.* After the merge. PyPI never takes a version twice, so a fault after that means 2.0.1.

## Risks accepted

- **Pinned packages age.** Someone has to notice a security fix and release. On its own `uv tool upgrade` brings nothing.
- **Python packages that share files.** Both OpenCV packages install the same folder. At the same version that worked in the trial.
- **1.9 users lose features** with an update, until 2.x brings them back.
- **Questions written by Claude** may be easier or odder than a student's. All indexes and methods get the same ones.
- **Five courses of one student** say nothing about other subjects or universities.

## Left to the builder

- How the wheel is put together, and where that script lies.
- Whether the version is looked up or written in at build time.
- Names of jobs and scripts, and how the record is laid out.
