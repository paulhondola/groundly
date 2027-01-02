# Feature cards for the rest of v2

**Status:** approved by Paul on 24 December 2026, and set up on the board the same day. Development tooling and planning only. Nothing here ships with Groundly.

The remaining v2 work moves from numbered phases to named components on the [groundly board](https://github.com/users/paulhondola/projects/6). Each component splits into cards, and each card is one PR.

## Why

Paul wants several agents to build v2 side by side. The phase numbers hide what a piece of work is, and the phase order makes work wait that doesn't need to. Search fusion (5c), for example, waits for several indexes (5b2) in the architecture spec, but nothing in the code needs that.

**Success:** Paul or an agent opens the board, sees which cards can start now, and starts one with `/phase <card>` without reading the architecture spec first.

**It has failed if**

- the board says a card can start and it can't, or the other way round;
- cards make Paul approve more specs than the nine unstarted phases would have;
- work that a document promises is on no card and in no list of decisions.

## Decided by Paul on 24 December

- One card is one PR, built by one agent. One approved spec covers a component.
- The split below: 24 cards in 10 components.
- One parent issue per component, its cards as sub-issues, and GitHub's own "blocked by" links.

## Goals and non-goals

**Goals:** name the remaining work by feature, show what can run side by side, and give every open item an owner.

**Non-goals**

- Renaming finished phases, or the three being built (8c, 8d and 5b1). They keep their numbers until they merge and afterwards as history.
- Designing any component. Each still gets its own spec.
- Automation around the board beyond what GitHub already does.
- More than three deliveries at a time. That stays the factory's limit.

## What was checked

Seven readers went through the specs, the code and the three running branches, and two more tried to refute the result. They read only and ran no tests.

| Question | Answer |
| --- | --- |
| Does search fusion need several indexes? | No. Fusion is one call in `services/rag/src/groundly_rag/retrieval.py`, on whichever index is open. |
| Do the OCR engines need them? | The adapters don't. Measuring their search quality needs `index-presets`, and choosing one needs `index-switch`. |
| Does backup need them? | No. It uses the 9a reader and writer. |
| Can two cards that change the page land together? | No. In a simulated merge two page builds conflicted, and a conflict means Paul merges by hand. |
| Do names work as factory IDs? | Yes. `search-fusion` passes the check in `factory/src/workspace.ts`, and the branch becomes `v2-phase-search-fusion`. |
| Can several cards share one spec today? | No. `requirements-reviewer` treats every **Must** item as required, so the other cards' items would block each PR. |

## Approaches

| Approach | Trade-off |
| --- | --- |
| **A. All cards now, as sub-issues with "blocked by" links (Paul's pick)** | The board shows what can start. Some cards need rewording once their spec is written. |
| B. Component issues now, cards when a spec is approved | Less goes out of date, but the board can't show what runs side by side. |

Draft cards that exist only on the board were ruled out, because they can't hold sub-issues or "blocked by" links.

## The board

**Issues**

| Issue | Title | Label | Parent |
| --- | --- | --- | --- |
| Component | `Indexes` | `component` | none |
| Card | `index-presets: Build an index from a preset and list a course's indexes` | `page` if it changes the page | its component |

The key in front of a card's title is its ID everywhere: `/phase <key>`, the worktree, the branch and `**Lands after:**`. No issue uses a phase number in its title, except the open `later` issues of the phases still being built. The body names the old phase once.

A card's body has these parts, and the last three only when there is something to say:

1. **Outcome**
2. **Includes**
3. **Waits for:** running phases, which have no issue. Cards are "blocked by" links.
4. **Better after:** an order that saves conflicts but isn't needed
5. **Takes over:** items of `later` issues
6. **Needs Paul**

A component's body has a sentence on what it is for, the old phase, a link to its spec once that is on `main`, and **Settle in the spec**.

The repository is public, so no issue holds a private path, course text or student data.

**Status**

| Status | Meaning | Set by |
| --- | --- | --- |
| Backlog | Blocked, or its component's spec isn't on `main` yet | The board, when the issue is added |
| Ready | Nothing blocks it, what it waits for has merged, and its component's spec is on `main`. A component's only card needs no spec first, because `/phase` writes it | The session that merged the spec or the last blocker |
| In progress | An agent plans or builds it | `/phase`, when it starts the card |
| In review | Its PR is ready or held for Paul | `/deliver` |
| Done | Its PR is merged | The board, when the issue closes |

A PR closes its card with `Closes #<number>`. A component is closed by hand when its last card is.

**How a spec gets approved**

- **A component with several cards:** `/phase <component>`, such as `/phase agents`, writes the spec in a worktree of its own. It opens a PR that holds only the spec. Paul approves the spec in the session, and that yes covers merging the PR. It merges before the component's first card is delivered. It takes no delivery slot and gets no ten-agent review, because it holds no code. This is an exception to the review rule in `AGENTS.md`.
- **A component with one card:** `/phase <card>` writes spec and plan together on the card's branch, as today.
- A card's plan is still checked by two `plan-checker` agents, and Paul starts its delivery.

**Priority:** P0 is the thesis experiments and the factory card, P1 is everything else that 2.0 or a 2.x needs, and P2 is optional or parked. **Size** is a guess from reading.

**Two rules for what may run together**

- At most one card labelled `page` is in progress or in review. This isn't a "blocked by" link, because the order among them is free.
- Two cards that raise the same database version never run together. Today these are only `index-presets` and `citations-by-text`, and a link orders them.

**The date rule, in card names:** the cards of Indexes, Search, Extraction and Chunking start on **1 March 2027 at the latest**, and never wait for Agents, Backup and sharing, Remote devices or Activity.

- **If `factory-component-cards` isn't on `main` by then,** for example because 8c or 8d is late, the experiments start without it. Each card gets a short spec of its own, which works with today's factory, and its "blocked by" link to the factory card is removed.
- From that date `index-switch` takes the next free page slot before any other page card.

## The cards

"Waits for" names cards, and the running phases in *italics*. Every card waits for `factory-component-cards`, which is left out where another card already implies it.

| Card | Component | Old | Waits for | Page | Priority | Size |
| --- | --- | --- | --- | --- | --- | --- |
| [`factory-component-cards`](https://github.com/paulhondola/groundly/issues/96) | Factory | none | *8c, 8d, 5b1* | | P0 | M |
| [`index-presets`](https://github.com/paulhondola/groundly/issues/106) | Indexes | 5b2 | `factory-component-cards`, *5b1* | | P0 | L |
| [`citations-by-text`](https://github.com/paulhondola/groundly/issues/107) | Indexes | 5b2 | `index-presets` | | P0 | L |
| [`index-switch`](https://github.com/paulhondola/groundly/issues/108) | Indexes | 5b2 | `citations-by-text`, *8d* | yes | P0 | M |
| [`search-fusion`](https://github.com/paulhondola/groundly/issues/109) | Search | 5c | `factory-component-cards`, *5b1* | | P0 | M |
| [`granite-engine`](https://github.com/paulhondola/groundly/issues/110) | Extraction | 5d | `index-presets` | | P0 | L |
| [`mineru-engine`](https://github.com/paulhondola/groundly/issues/111) | Extraction | 5d | `granite-engine` | | P0 | M |
| [`engine-choice`](https://github.com/paulhondola/groundly/issues/112) | Extraction | 5d | `mineru-engine`, `index-switch` | | P0 | M |
| [`semantic-chunking`](https://github.com/paulhondola/groundly/issues/113) | Chunking | 5e | `index-presets` | | P2 | M |
| [`thesis-results`](https://github.com/paulhondola/groundly/issues/114) | Release | 5 | `search-fusion`, `mineru-engine`, the decision where its data lives | | P0 | M |
| [`agent-choice`](https://github.com/paulhondola/groundly/issues/115) | Agents | 8b | `factory-component-cards`, *8c, 8d* | yes | P1 | L |
| [`codex-runs`](https://github.com/paulhondola/groundly/issues/116) | Agents | 8b | `agent-choice` | | P1 | L |
| [`usage-limit`](https://github.com/paulhondola/groundly/issues/117) | Agents | 8b | `agent-choice` | yes | P1 | M |
| [`run-progress`](https://github.com/paulhondola/groundly/issues/118) | Agents | 8b | `factory-component-cards`, *8d* | yes | P1 | M |
| [`sandbox-leftovers`](https://github.com/paulhondola/groundly/issues/78) | Agents | 8a, 8c | `factory-component-cards`, *8c* | | P1 | S |
| [`bundle-fixes`](https://github.com/paulhondola/groundly/issues/119) | Backup and sharing | 9b | `factory-component-cards`, *5b1* | | P1 | M |
| [`replace-safety`](https://github.com/paulhondola/groundly/issues/120) | Backup and sharing | 9b | `factory-component-cards`, *5b1, 8d* | | P1 | M |
| [`bundles-on-page`](https://github.com/paulhondola/groundly/issues/121) | Backup and sharing | 9b | `bundle-fixes`, *5b1, 8d* | yes | P1 | M |
| [`backup-restore`](https://github.com/paulhondola/groundly/issues/122) | Backup and sharing | 9b | `bundle-fixes`, `replace-safety` | | P1 | L |
| [`backup-hourly-page`](https://github.com/paulhondola/groundly/issues/123) | Backup and sharing | 9b | `bundles-on-page`, `backup-restore` | yes | P1 | M |
| [`remote-pairing`](https://github.com/paulhondola/groundly/issues/124) | Remote devices | 9c | `factory-component-cards`, *8d* | yes | P1 | L |
| [`activity`](https://github.com/paulhondola/groundly/issues/125) | Activity | 9d | `factory-component-cards`, *8d* | yes | P1 | M |
| [`install-macos`](https://github.com/paulhondola/groundly/issues/126) | Release | 10 | `factory-component-cards`, *8c, 8d* | | P1 | L |
| [`release-2-0`](https://github.com/paulhondola/groundly/issues/127) | Release | 10 | `install-macos`, `replace-safety`, `sandbox-leftovers`, bugs 182, 185 and 186 | | P1 | L |

### Factory

**`factory-component-cards`: Plan and deliver cards that share a component's spec.** `/phase <component>` writes and lands a component's spec, and `/phase <card>` and `/deliver` work from it.

- Every **Must** and **Later** item of a component spec names its card. `/phase`, `/deliver`, `plan-checker` and `requirements-reviewer` plan, judge and defer only the items of the card at hand. `/phase <card>` skips writing a spec that already exists.
- The plan's header names the card's issue. The PR says `Closes #<number>`. The skills set the board's status as [above](#the-board).
- Section 7 of the architecture spec gets one table from old phase to card, in place of the wave table, with the date rule in card names. It drops OCR languages from the scope, moves the review of the final routes from remote pairing (section 6, "last, with its own security review") to the release, and corrects "their interfaces exist" for MeMo and code runs, because no such interface is in the code. The Phase 5 overview no longer says that 5c depends on 5b2.
- `.claude/rules/grounding-and-privacy.md` no longer allows OCR languages in `.groundly/`, and `AGENTS.md` names the exception for spec PRs.
- `/deliver` keeps one issue for what a card put off, titled `<card>: later`, with the label `later`, under the card's component.
- The `v2-phase-` branch prefix, the `/phase` command and the digits in the parity matrix stay. A pending parity row names its card in the Decision column.
- **When:** right after 8c, 8d and 5b1 merge, and before the next delivery starts. The factory's own rule is that it never changes while a delivery runs. Planning can go on meanwhile.
- **Needs Paul:** they merge this PR. A plan may not change the files that control a run, so `/deliver` can't build it.
- Issue 85 stays a separate issue under this component. Its first three points should be done before the first real `/wave`.

### Indexes

The 5b2 spec, `2026-12-22-v2-phase-5b2-several-indexes-design.md`, is approved and stays the design. It reaches `main` with 5b1. Before `index-presets` is planned, it needs a Must and Later split and a card for each criterion, which Paul approves once as this component's spec PR. One thing differs until the third card lands: `--index` is refused where the spec builds a second index.

**`index-presets`: Build an index from a preset and list a course's indexes.** A new course can be built with `groundly index <course> --index fixed`, and search, page reads, both gates, export and import work on that index.

- The preset registry in RAG with `default` and `fixed`, the settings recorded with each index, and the table of a course's indexes with at most one active.
- Core uses the active index in place of the fixed name `default`. The CLI gains `--index` and `groundly indexes <course>`.
- Until `index-switch` lands, `--index` is refused on a course that already has another active index, so `main` never holds an index that nothing can activate.
- A preset can receive the shared embedder, and the test-only third chunker uses it. Otherwise `semantic-chunking` would have to change shared pipeline code, which fails the thesis's extension claim.
- A preset that failed a gate benchmark stays usable by benchmarks and isn't offered to students.
- **Takes over:** from 5b1's Later list, `ignored` as its own word and the number of files still waiting in a job's output.
- **Needs Paul:** the gate benchmarks and the 50-query run, whose course material is only on their Mac.

**`citations-by-text`: Keep saved citations valid by their text.** After a file is edited, a citation stays current while its exact text is still in the file.

- The text lookup in RAG, a handle per citation and index, and the check of what RAG returns. The import check becomes the same lookup.
- **Takes over:** issue 77's crafted bundle that blocks a real passage, and the grounding cleanups the Phase 7 spec left for the next change there.

**`index-switch`: Switch between a course's indexes and delete one.** A student switches on the Material tab or in the CLI and keeps the map, questions, citations and test history.

- Building a second index beside the active one, the switch, the three-step deletion and the choice on the Material tab. A handle that is unknown after a switch says that the index may have changed.
- **Takes over:** the switching half of the third-chunker test, and from 5b1's Later list the sidebar line for files not read yet.
- **Needs Paul:** acceptance 23 of the 5b2 spec, on a copy of a real course.

### Search

**`search-fusion`: Choose how search combines its rankings.** A search runs under a named profile that picks RRF or a second method on the same index, and `--explain` shows how each ranked the passages.

- First commit: both gates send their own channels, fusion and depth. Today they inherit RAG's constants. Their results don't change.
- Then the fusion interface with RRF, and the second method in a commit of its own, whose diff is thesis evidence. Channels hand over their scores if the method needs them.
- The comparison on 50 queries, and both gate benchmarks unchanged under another profile.
- **Needs Paul:** the benchmarks, whose course material is only on their Mac.
- **Settle in the spec:** the second method, whether profiles are built in or editable, where one is chosen, whether it changes what agents get, and whether the resolved profile goes into the evidence record.

### Extraction

**`granite-engine`: Read PDFs and images with Granite-Docling.** Granite runs through the real pipeline, installs as an optional pinned model and works offline. Only benchmarks use it until `engine-choice` lands.

- The extraction step becomes replaceable in commits before the adapter. Existing cache entries stay valid.
- An optional model is fetched only when asked for, never by today's `groundly models install`.
- **Needs Paul:** the license check, and the benchmark on the local course.

**`mineru-engine`: Read PDFs and images with MinerU2.5.** With `groundly[research]` installed, MinerU runs through the same pipeline and benchmarks. Without it, choosing MinerU fails with its cause.

- Its diff is the evidence that one more engine is cheap, so it changes only RAG and packaging.
- **Needs Paul:** the license check, and the benchmark on the local course.

**`engine-choice`: Build and switch to an index made with another OCR engine.** A student installs an engine's model, builds an index with it, switches and switches back.

- Presets for both engines, each offered only after both gate benchmarks pass on it, with [one exception, MinerU as experimental](2026-12-27-v2-extraction-design.md#choosing-an-engine). Installing one optional model by name.
- It waits for `mineru-engine`, so that one card registers both engines and runs their gate benchmarks. It needs no page change, because the choice on Material lists every index that was built.
- **Settle in the spec:** whether an engine reads every page or only those that need OCR, what a valid citation is when another engine's text lacks it, and what happens when an engine fails the gate benchmarks.
- **Needs Paul:** both gate benchmarks, and a check on a copy of a real course.

### Chunking

**`semantic-chunking`: Split passages where the topic changes, as an experiment.** A third chunker uses the installed BGE-M3 model, and is compared with the other two on the same extractions. It is optional and never the default.

- **Needs Paul:** deciding whether to build it at all, and the benchmarks on the local course.

### Agents

**`agent-choice`: Choose the model and effort of a page run.** The student sees and changes the agent, model and effort before starting a run. It works with Claude alone.

- The choice travels with the queued run and is checked again before the start. The page gets the model list and a refresh.
- **Needs Paul:** one real run with a model other than the default.

**`codex-runs`: Run the page's chores with Codex,** on macOS and Linux, with the same sandbox, token and gates as Claude.

- The bridge's session code no longer assumes Claude. Codex's shell, web search and other tools are off, and a foreign call ends the run.
- **Takes over:** issue 89's Node.js name.
- **Needs Paul:** real runs with a Codex sign-in, and accepting what Codex may write to stay signed in.

**`usage-limit`: See the agent's usage limit, and don't start a run without it.** If the limit can't be read, runs still start.

- **Try first:** whether Claude's limit can be read over ACP v2 without spending tokens. If not, this card shrinks to Codex and joins `codex-runs`.
- Both cards need the same usage shape, so the component spec fixes it. Whichever lands second adds Codex's reader.
- **Needs Paul:** comparing the numbers with Claude's own usage page.

**`run-progress`: See what a run is doing, and why it waits or fails.** Mapping and grading runs show the agent's text. Runs that write questions don't, because it could give away answers.

- **Takes over:** issue 87's missing counts, and the 8a retrospective's open points about runs, the page and cost. Check each against the code first, since 8c and 8d fixed some.
- **Needs Paul:** watching one real mapping run.

**`sandbox-leftovers`: Stop always ends a run and removes its files.** This is [issue 78](https://github.com/paulhondola/groundly/issues/78), retitled and kept as the card.

- **Takes over:** issue 89's proxy that stops before it tried every address, and the 8a retrospective's open points about the sandbox.
- **Needs Paul:** one real Claude run on the Mac.

### Backup and sharing

The [approved design](2026-12-26-v2-backup-and-sharing-design.md) replaces what this section says about the content of these cards. All five land after `safe-files`.

**`bundle-fixes`: Make export, import and copies quick and clear.** Failures name the real cause, and long work shows progress.

- **Takes over:** issue 77, except the items named under other cards here, the paths in `server.log`, which 8d fixes, and what [`safe-files`](2026-12-25-v2-phase-safe-files-design.md) builds: an export that never overwrites a file that appeared meanwhile, the wording of a failed first copy, `--to` with a folder that isn't there, and an export that stops when Core stops.
- **Better after:** `citations-by-text`, which rewrites the same import check, and `engine-choice`.

**`replace-safety`: Keep a replaced course and its successor apart.** A set-aside course has a recorded owner, and agent tools refuse IDs read before a course was replaced.

- **Takes over:** issue 77's set-aside owner, outdated IDs, the wording of the `topic` tool, the doubled name rule, the port docstrings and the missing sentence in the specs.
- **Better after:** `index-switch`, whose spec pins the tools this card changes.
- **Needs Paul:** approving the changed MCP tools.

**`bundles-on-page`: Share and import a course from the page.**

- **Takes over:** the sidebar row for an import into a new course, from 8d's Later list.
- **Needs Paul:** sharing a real course and importing it under another name.

**`backup-restore`: Back up every course and restore it on another computer.** `groundly backup --to <folder>` and `groundly restore`, with test history and without embedding again.

- A new bank marker for a restored course, so that a test opened before a restore isn't accepted against the restored questions (Phase 7 spec).
- **Settle in the spec:** what a backup does with an unplugged folder, a changed file or a busy course; whether it copies linked folders; and whether each course is a job.
- **Needs Paul:** a real backup to a synced folder, restored into a fresh home.

**`backup-hourly-page`: Back up every hour and manage backups in Settings.** Includes `groundly config` and `groundly config set`, which the hourly backup needs first.

- **Needs Paul:** a day of hourly backups to a real synced folder.

### Remote devices

**`remote-pairing`: Study from a paired phone or tablet over Tailscale.** A student pairs with a QR code and can revoke a device. A route nobody allowed for devices answers 404 there, and a test fails on any unclassified route.

- Includes the body limit, the content security policy, the web manifest and a decision on the v1 `/connections` row. It never adopts a `remote.db` that v1 left behind.
- **Better after:** every other page card, so each route is classified once. The code doesn't need that.
- It ships after 2.0, with a security review of its own routes. `release-2-0` reviews what 2.0 contains.
- **Needs Paul:** what a paired device may do, and a check with a real phone and tablet.

### Activity

**`activity`: See which agents are connected, what they did and where time went.** Settings shows recent agent calls and a minimal view of a trace, without course text.

- It never adopts an `activity.db` that v1 left behind. The header status pill is gone, because 8d replaces it.
- **Takes over:** from 8d's Later list, one message instead of several while Groundly isn't running, and the percentage of a model download.
- **Settle in the spec:** whether the opt-in OTLP export is built or dropped.
- **Needs Paul:** a check that a real agent appears under its own name, over HTTP and over `groundly mcp`.

### Release

The [Release spec](2026-12-31-release-design.md) is the design of these three.

**`install-macos`: Install Groundly with one command on a Mac.** It was `install-any-platform`. One wheel, tested from a clean install in CI and published by a version tag, and the page's critical tests in Firefox and WebKit. The README becomes an install page.

- **Needs Paul:** the first tag, `v2.0.0rc1`, and the PyPI setup if it refuses.

**`thesis-results`: One record of all thesis measurements and extension diffs.** It measures chunkers, engines and fusion methods again in one session, and the website's Research page shows the same numbers.

- **Needs Paul:** where the thesis data lives, before it starts, and a check of 10 questions for each course.

**`release-2-0`: Release Groundly 2.0.** The security review, the comparison with Phase 0, the guide and the notes. It doesn't wait for full parity or for `thesis-results`.

- **Needs Paul:** a look at the leftovers and at the checks in issue 193, and pushing the tag.

### Parked and dropped

| Work | What happens | Why |
| --- | --- | --- |
| `antigravity-runs` | Issue under Agents, P2, Backlog, blocked by `agent-choice` | Waits until Antigravity speaks ACP v2 |
| `research-lab` | Issue under Search, P2, Backlog, `page`, blocked by `index-switch` | "When time allows" (5f on 8d's branch), and its design isn't in the repository |
| `material-reader` | Issue without a parent, P2, Backlog, `page` | "Later, not scheduled" in the architecture spec |
| `install-linux-windows` | Issue under Release, P2, Backlog. It takes issue 142 and the bundle tests on Windows | 2.0 supports Apple Silicon only, and Paul has no such machines |
| OCR language setting (5d) | Dropped | The bundled model reads the same file for Romanian, German and French |

Parked issues say so in their first line. They don't block the release.

## Existing issues and cards on the board

| Item | What happens |
| --- | --- |
| [77](https://github.com/paulhondola/groundly/issues/77) | Retitled `Later: what the bundle work left open`, under Backup and sharing. The `jobs.db` item is ticked, because `main` has that fix. The item about paths in `server.log` is ticked once 8d merges. Each other item is ticked by the card that takes it over. |
| [78](https://github.com/paulhondola/groundly/issues/78) | Becomes the card `sandbox-leftovers`. Its text stays, below the card's parts. |
| [85](https://github.com/paulhondola/groundly/issues/85) | Under Factory, title unchanged |
| [87](https://github.com/paulhondola/groundly/issues/87), [89](https://github.com/paulhondola/groundly/issues/89) | Titles unchanged until 8d and 8c merge, because their deliveries look for them by title. Then `Later: the new page` under Release and `Later: agent runs on Linux` under Agents. |
| PRs [74](https://github.com/paulhondola/groundly/pull/74), [94](https://github.com/paulhondola/groundly/pull/94) | Moved to In progress |

## Left for Paul, on no card

`release-2-0` lists these, so none is lost silently. 2.0 waits only for what breaks the main path, study data, citations, privacy or security on a Mac.

| Item | Suggestion |
| --- | --- |
| Issue 89: WSL2, Fedora and Arch tests, a login of its own for runs | Drop |
| Issue 89: a required proxy, limits on memory and processes, Volta, asdf, mise, Nix and Homebrew, a Console API key, the trial's cause after sleep | Decide when the Agents spec is written |
| 8d's list: a lighter history read | Measure in `release-2-0`, build only above half a second |
| 8d's list: one event stream across tabs, updating a map from the page | Not planned for 2.0 |
| OpenTelemetry metrics | Not planned for 2.0 |
| 8a's retrospective: open points about tools and tests | Check in `release-2-0` which are left, then fix or drop |

## A likely order

Not a schedule. A free slot takes the next Ready card, highest priority first, and at most one page card.

| Round | Cards |
| --- | --- |
| 1 | `factory-component-cards` alone. Meanwhile the specs of Indexes and Agents can be drafted. Their PRs merge after it. |
| 2 | `index-presets`, `search-fusion`, `activity` |
| 3 | `citations-by-text`, `granite-engine`, `agent-choice` |
| 4 | `index-switch`, `mineru-engine`, `codex-runs` |
| 5 | `engine-choice`, `thesis-results`, `bundle-fixes` |
| 6 | `usage-limit`, `bundles-on-page`, `install-macos` |
| 7 | `run-progress`, `replace-safety`, `sandbox-leftovers` |
| 8 | `backup-restore`, then `backup-hourly-page`, `remote-pairing` and `release-2-0` |

`semantic-chunking` fits anywhere after round 2. The longest chain is six cards: `factory-component-cards`, `index-presets`, then either the other two index cards or the two OCR engines, `engine-choice` and `release-2-0`.

`search-fusion`, `activity` and `remote-pairing` would work with today's factory, because each is its component's only card. They wait all the same, because the factory card can't merge while a delivery runs. So when 8c, 8d and 5b1 have merged, only the factory card can start, and the session that merges it moves the next ones to Ready.

## Setting it up

1. Create the labels `component` and `page`.
2. Create one card first and see what the board's own automation does to it, such as adding its PR as a second item or moving it. If that breaks the [status rules](#the-board), Paul changes the automation in the board's settings.
3. Create the rest of the 10 component issues, 23 cards and 3 parked issues, with parents and "blocked by" links, and put them on the board with priority and size.
4. Edit issues 77, 78 and 85 and move the two PRs.
5. Compare the board with this document: every card present once, every link as in the table, nothing Ready.

Creating is safe to repeat: an issue whose title already exists is reused. Paul's own additions to the board are never changed.

This document reaches `main` in the PR of `factory-component-cards`, together with the change to the architecture spec. 8d and 5b1 both edit that section now, so an earlier change would cost each of them a merge by hand. Until then the issues stand on their own.

## Left to the builder

- The wording of issue bodies, within the parts listed above.
- The order in which the issues are created.
- Whether a script or single commands create them. Nothing for it is committed.
