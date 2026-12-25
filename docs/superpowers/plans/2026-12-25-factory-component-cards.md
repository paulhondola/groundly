# Factory Component Cards Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `/phase <component>` writes and lands a component's spec, and `/phase <card>` and `/deliver` plan, judge and close one card of it.

**Architecture:** Instructions only. One section in the review protocol says how a spec that covers several cards is judged, and every skill and agent points to it. One section in the issue tracker document holds the board's statuses and commands. Architecture tests pin both. No TypeScript changes, because a card's key already works as a phase ID.

**Tech Stack:** Markdown skills and agents, pytest in `tests/architecture`, `gh` 2.108.

**Spec:** [Feature cards for the rest of v2](../specs/2026-12-24-feature-cards-design.md), sections "The board", "Factory" and "Existing issues". Until Task 1 it exists only on the local branch `feature-cards`.

**Card:** `factory-component-cards`, [#96](https://github.com/paulhondola/groundly/issues/96)

## Global Constraints

- `/deliver` can't build this. It is one ordinary session on branch `feature-cards` and one PR, which Paul merges.
- No delivery, wave or `/phase` run is active while this is built. The factory never changes during a run.
- Work in the main checkout, not in a new worktree. Other sessions share it, so look at `git status` and `git reflog -5` before switching branches.
- Nothing under `apps/`, `packages/`, `services/`, `web/` or `factory/src/` changes.
- These stay: the `v2-phase-` branch prefix, the `/phase` command, and the digits in the parity matrix.
- The repository is public. No issue or commit holds a private path, course text or student data.
- Commits and the PR text carry no attribution lines. Text states what is true now, never history.
- Approving this plan covers the status changes of issue 96 in Tasks 2 and 5 and the edits in Task 6, and no other write to GitHub. Pushing and opening the PR wait for a separate yes.

## Calls made here

The design leaves these open. Paul checks them with this plan.

1. **Marking an item:** each item of a shared acceptance list keeps its number and then starts with its card's key, as in ``12. `index-presets`: ...``. An item that two cards share is split.
2. **What a spec PR may hold:** files under `docs/` only. A change to `AGENTS.md` or `.claude/rules/` goes into the card that builds it, because a spec PR gets no review.
3. **Merging a spec PR:** it waits for green CI, about 20 minutes in the background. Paul's yes covers exactly the commit they approved, so any later commit on it needs another yes.
4. **Cleaning up after a spec PR:** plain `git worktree remove`. The factory's own `workspace remove` asks for a retrospective, and a spec has no run.
5. **Same name twice:** `activity` is a card and a component. The card wins.
6. **A moved item:** if a PR changes the key on an item, the item still counts for its old card unless Paul's decision is in the plan's header or the notes. Otherwise a card could drop a Must item by relabelling it.
7. **The `later` issue:** titled `<id>: later` for every run. A card's key is its phase ID, so one rule covers cards and ideas.
8. **[Issue 139](https://github.com/paulhondola/groundly/issues/139)** was filed after the design. It becomes `Later: search only current files` under Indexes, like 87 and 89.
9. **What a yes covers:** typing `/deliver` or `/wave`, or approving a component's spec, also covers the board statuses and issue edits that the skills name. Today those skills allow only the branch and the PR.
10. **A cost of the one table:** each card moves its own key out of the table in section 7. Two cards built side by side can conflict there, and then Paul merges the second PR, because its update needed a conflict resolution.

Not included: [issue 85](https://github.com/paulhondola/groundly/issues/85). The design keeps it separate, and its first three points come before the first real `/wave`.

## Review Focus

- `/phase` is given a card whose component spec isn't on `main`, or is there without card keys (today's 5b2 spec): it stops and names `/phase <component>` (Task 2, tried in Task 5).
- A card still has an open blocker, or another `page` card is in progress: `/phase` says which, and leaves no worktree, claim or changed status behind (Task 2, tried in Task 5).
- An item of the spec has no key, or two: that is a `spec gap` for Paul, never silently skipped (Task 1, tried in Task 5).
- A plan without a `**Card:**` line, such as an idea's: judged on the whole list as today (Task 1).
- A card has merged but a pending parity row still names it: the test fails, because the card's own plan takes its key out of the table of remaining work (Tasks 2 and 4).

---

### Task 1: Judge a card on its own items

**Files:**
- Modify: `.claude/skills/review/protocol.md`, `.claude/skills/review/SKILL.md`, `.claude/agents/requirements-reviewer.md`, `.claude/agents/plan-checker.md`, `.claude/agents/implementer.md`
- Test: `tests/architecture/test_delivery_agents.py`

**Interfaces:**
- Produces: the protocol section `## A spec that covers several cards`, the plan header line `**Card:** `<key>`, [#<number>](<issue URL>)`, and the test tuple `SHARED_SPEC_READERS`, which Tasks 2 and 3 extend.

- [x] **Step 1: Prepare the branch.** If `git status` shows anything but this plan, or the reflog shows another session at work, stop and ask Paul. Then `git switch feature-cards`, `git merge origin/main`, and commit this plan alone. Expected: a clean merge that adds only the design and the board plan to `main`.

- [x] **Step 2: Write the failing test**

```python
SHARED_SPEC = "A spec that covers several cards"
SHARED_SPEC_READERS = (
    ".claude/skills/review/SKILL.md",
    ".claude/agents/requirements-reviewer.md",
    ".claude/agents/plan-checker.md",
    ".claude/agents/implementer.md",
)


def test_a_card_is_judged_on_its_own_items():
    protocol = (ROOT / ".claude/skills/review/protocol.md").read_text()
    section = protocol.split(f"## {SHARED_SPEC}\n", 1)[1].split("\n## ", 1)[0]
    for words in ("`**Card:**`", "isn't missing", "until another card lands", "whole list"):
        assert words in section, words
    for path in SHARED_SPEC_READERS:
        assert SHARED_SPEC in (ROOT / path).read_text(), path
```

- [x] **Step 3: Run it.** `uv run --locked pytest tests/architecture/test_delivery_agents.py -q`. Expected: this test fails with `IndexError`, and the others pass.

- [x] **Step 4: Add the section to `protocol.md`,** between "What a blocker breaks" and "Reply", with this text:

```markdown
## A spec that covers several cards

A component's spec can serve several cards, and each card is one PR. The plan's header names its card on the `**Card:**` line, and each item of the spec's acceptance list starts with the key of the card that builds it. When both are there:

- Only the items with this card's key count, **Must** and **Later** alike. An item with another card's key isn't missing.
- What the spec says happens until another card lands is a promise of this change. Check it like any item.
- Building another card's item is a finding, because that card's plan doesn't expect it.
- An item without a key, or with two, is a gap in the spec. Paul decides it.
- If this change moved an item to another card, it still counts here unless Paul's decision is in the plan's header or the notes.

Without the `**Card:**` line, or when no item has a key, the whole list counts.
```

- [x] **Step 5: Point the readers to it.** Each names the section and its file, and adds only this:
  - `review/SKILL.md`, "Independent assignments": if the plan names a card, tell every reviewer which.
  - `requirements-reviewer.md`: only this card's **Must** items are mandatory, and the criterion map lists only this card's. "Separate future phases" also covers other cards. The spec outranks the card's issue, as it outranks the plan.
  - `plan-checker.md`, step 1: read the whole spec, then list only the statements of this card: its items, the design text they rest on, and what happens until other cards land. Step 10: only the checks left to Paul that count for this card. Return: `contradicted` also covers building another card's item, and `spec gap` covers an item without one clear card and design text whose card can't be told.
  - `implementer.md`, step 3: an item with another card's key isn't a difference from the spec, and isn't built, like a **Later** item.

- [x] **Step 6: Run the file again.** Expected: all pass. Run `ruff check` and `ruff format --check` on the test file.

- [x] **Step 7: Commit** as `docs(factory): judge a card on its own items of a shared spec`.

### Task 2: Plan a card or a component

**Files:**
- Modify: `.claude/skills/phase/SKILL.md`, `docs/agents/issue-tracker.md`
- Test: `tests/architecture/test_delivery_agents.py`

**Interfaces:**
- Consumes: the protocol section and `**Card:**` line of Task 1.
- Produces: `docs/agents/issue-tracker.md` section `## The board`, with the subsections `### Set a status` and `### What can start`, which Task 3 uses.

- [x] **Step 1: Write the failing tests.** Add `.claude/skills/phase/SKILL.md` to `SHARED_SPEC_READERS`, and:

```python
def test_the_board_has_one_home():
    tracker = (ROOT / "docs/agents/issue-tracker.md").read_text()
    board = tracker.split("## The board\n", 1)[1].split("\n## ", 1)[0]
    assert "gh project item-edit 6 --owner paulhondola" in board
    assert "### What can start" in board
    for status in ("Backlog", "Ready", "In progress", "In review", "Done"):
        assert f"| {status} |" in board, status
    assert "docs/agents/issue-tracker.md" in (ROOT / ".claude/skills/phase/SKILL.md").read_text()


def test_a_component_spec_lands_from_its_own_session():
    phase = (ROOT / ".claude/skills/phase/SKILL.md").read_text()
    assert "**Card:**" in phase and "`In progress`" in phase
    # A refused card must leave no worktree or claim behind.
    assert phase.index("## What is being planned\n") < phase.index("cli.ts workspace <phase-id>`")
    landing = phase.split("## Land a component's spec\n", 1)[1].split("\n## ", 1)[0]
    # Nobody reviews this PR, so it holds documents only and merges only what Paul approved.
    for words in ("`docs/`", "gh pr checks", "--match-head-commit", "git fetch", "git worktree remove"):
        assert words in landing, words
```

- [x] **Step 2: Run the file.** Expected: the three tests fail and the rest pass.

- [x] **Step 3: Write "The board" in `issue-tracker.md`.** Its parts:
  - A link to the [board](https://github.com/users/paulhondola/projects/6). A component is an issue labelled `component`; its key is its title in lower case with hyphens. A card is an issue titled `<key>: ...` under a component. Its key is its ID everywhere: `/phase <key>`, the worktree, the branch, `**Lands after:**`. Two kinds of issue under a component don't count as its cards: one whose body starts with `**Parked`, and one titled `<key>: later` or `Later: ...`. Don't go by the label `later`, because the card `sandbox-leftovers` has it.
  - The status table of the design, word for word, with its columns Status, Meaning and Set by.
  - `### Set a status`: `gh project item-edit 6 --owner paulhondola --url <issue URL> --field Status --value "In progress"`. Read it back with `gh issue view <number> --json projectItems`. If it fails, say so and go on: the board never stops a delivery.
  - `### What can start`: a card is Ready when it has no open blocker, it isn't parked, and either its component's spec is on `main` with card keys or it is its component's only card. An only card never had another card beside it, closed ones included, which `gh issue view <component> --json subIssues` shows. Include these two lookups, both tried on 25 December:

```sh
gh issue list --state open --limit 200 --json number,title,labels,parent,blockedBy,projectItems --jq '.[] | select(.title | startswith("<key>: ") and (endswith(": later") | not)) | {number, parent: .parent.number, page: any(.labels[]; .name=="page"), blockedBy: [.blockedBy.nodes[] | select(.state=="OPEN") | .number], status: .projectItems[0].status.name}'
gh issue list --label page --state open --json number,title,projectItems --jq '.[] | select(.projectItems[0].status.name == "In progress" or .projectItems[0].status.name == "In review") | "\(.number) \(.title)"'
```

  - The two rules for what may run together: one `page` card in progress or in review, and never two cards that raise the same database version.

- [x] **Step 4: Teach `/phase` what it was given.** The argument hint becomes `[card, component or idea]`. Above the paragraph that opens the workspace, which gets the heading `## Open the workspace`, add `## What is being planned` with these cases:

| Argument | What the session does |
| --- | --- |
| Nothing | Shows the Ready cards in order of priority, from `gh project item-list 6 --owner paulhondola --limit 100 --format json`, and asks. This replaces "confirm the next phase ID" |
| A card that is its component's only card | Steps 1 to 6: spec and plan together, on the card's branch. If its spec is already on `main`, it starts at step 5 |
| A card of a component with several | Reads the spec on `main`, explores what changed since, tests doubts, then steps 5 and 6. If the spec isn't on `main`, or its items have no keys, it stops and names `/phase <component>` |
| A component with several cards | Steps 1 to 4 for all of its unbuilt cards, then "Land a component's spec". It writes no plan |
| A component with one card | The same as that card |
| An old phase number | Looks it up in section 7 of the architecture spec and asks which card |
| An idea | As today |

  Also in that section:
  - A key that names both a card and a component means the card.
  - The order for a card, before anything is written: run `git fetch origin`. Unless it is an only card, check on `origin/main` that its component's spec has its key. Then check for open blockers. If the card has the label `page`, check for another `page` card in progress or in review. The first check that fails is named, and the session stops. Only then set the card to `In progress` and open the workspace. A component or an idea has none of these checks.
  - A card's scope is its issue, **Takes over** included, as far as the spec agrees. The component's **Settle in the spec** list holds open items for step 1.
  - If a card's session has to change the shared spec, Paul approves the change, it goes on the card's branch, and the session names the other open cards it touches.
  - If a card turns out too big for one PR, a part becomes a new card once Paul agrees: an issue with a key, a parent and "blocked by" links, and items with its key. If the spec had no keys, every remaining item gets this card's key. A line in the plan's header records what moved: ``**Moved items:** 12 to `<key>` ``. Typing `/deliver` approves it.

- [x] **Step 5: Change the steps that follow.** The section of Step 4 points to "The board" in `docs/agents/issue-tracker.md`, and step 5 of the skill points to the protocol section.
  - **Spec (4):** the file is `docs/superpowers/specs/YYYY-MM-DD-v2-<component or only card>-design.md`. An only card's spec needs no keys, because the whole list is its own. In a component's spec, every **Must**, **Later** and **Paul** item starts with its card's key, as in ``12. `index-presets`: ...``, and an item that two cards share is split. A part of the design that only some cards build names them, and says what happens until they land. An approved spec without keys (the 5b2 spec) keeps its file and design. The session proposes the split and the keys, and Paul approves them.
  - **What a component session leaves out of step 4:** it doesn't touch `AGENTS.md` or `.claude/rules/`, and writes each rule change it needs as a **Must** item of the card that builds it. The sentences on splitting a phase and renaming the workspace apply only to ideas.
  - **The Later bullet of step 4:** "the run's `later` issue". A v1 capability can go there only if its parity row moves to Phase 10 and names `release-2-0`, or another unbuilt card, in the same commit.
  - **Plan (5):** the header has the `**Card:**` line of Task 1. Replace the skill's sentence "every **Must** criterion in the spec has a task that proves it" with: every **Must** item that counts for this card has a task that proves it, and so does what the spec says happens until other cards land. No task builds another card's item. One task takes the card's key out of the table of remaining work in section 7, adds the card to the matching "Merged from" table and settles its parity rows, in one commit. If another card in progress or in review raises the same database version, stop and tell Paul. Once they agree, add a "blocked by" link, set this card back to `Backlog` and release the claim.

- [x] **Step 6: Add "Land a component's spec" at the end.** In this order:
  1. When Paul is asked to approve the spec, say that the same yes covers the push, the PR, its merge and the issue and board edits of item 6. Commit it, marked as approved.
  2. Check that `git diff --name-only origin/main...HEAD` lists only files under `docs/`. Anything else waits for the card that builds it.
  3. Push, and open a PR to `main` with no `Closes` line, because the component stays open. This PR gets no ten-agent review and takes no delivery slot.
  4. Wait with `gh pr checks <number> --watch` in the background. If it says that no checks are reported, CI hasn't started: run it again. Fix a failure the change caused, and rerun any other once, then ask Paul. If the PR conflicts with `main`, merge `origin/main` into it. Show Paul every new commit, a fix or a merge: the commit they then say yes to is the approved one.
  5. `gh pr merge <number> --merge --match-head-commit <approved commit>`, never with `--admin`.
  6. In the component's issue, link the spec on `main` and remove what is settled. Correct the cards whose text the spec changed. Set every card that can now start to `Ready`.
  7. Release the claim. From the main checkout, run `git fetch origin` and `git worktree remove <root>`. After `git merge-base --is-ancestor <branch> origin/main` succeeds, delete the local branch, or a later `/phase <component>` would reopen it behind `main`.
  8. Tell Paul which cards are Ready.

- [x] **Step 7: Run the test file.** Expected: all pass, `test_phase_is_started_by_a_person_and_ends_where_deliver_begins` included.

- [x] **Step 8: Use the status command once.** Set issue 96 to `In progress` and read it back. Expected: `In progress`.

- [x] **Step 9: Commit** as `docs(factory): plan a card or a component, and land a component's spec`.

### Task 3: Deliver a card

**Files:**
- Modify: `.claude/skills/deliver/SKILL.md`, `.claude/skills/wave/SKILL.md`, `.claude/skills/retro/SKILL.md`, `.claude/agents/phase-lead.md`, `factory/README.md`
- Test: `tests/architecture/test_delivery_agents.py`

**Interfaces:**
- Consumes: the protocol section (Task 1) and "The board" with "What can start" (Task 2).

- [ ] **Step 1: Write the failing test.** Add `.claude/skills/deliver/SKILL.md` to `SHARED_SPEC_READERS`, and:

```python
def test_a_delivery_closes_its_card_and_keeps_one_later_issue():
    deliver = (ROOT / ".claude/skills/deliver/SKILL.md").read_text()
    rows = {line.split("`")[1]: line for line in deliver.splitlines() if line.startswith("| `")}
    assert "`Closes #<number>`" in rows["publish"] and "`**Card:**`" in rows["publish"]
    assert "`In review`" in rows["ready"]
    assert "`Ready`" in rows["done"]
    assert "`<id>: later`" in deliver and "--parent" in deliver
    assert "docs/agents/issue-tracker.md" in deliver
    # The session can end before the merge, and then only `/retro` can update the board.
    assert "`**Card:**`" in (ROOT / ".claude/skills/retro/SKILL.md").read_text()
    lead = (ROOT / ".claude/agents/phase-lead.md").read_text()
    returned = next(line for line in lead.splitlines() if line.startswith("| `done` |"))
    assert "`Ready`" in returned
    for path in [ROOT / "factory/README.md", *(ROOT / ".claude").glob("skills/*/*.md")]:
        assert "Phase <id>: later" not in path.read_text(), path
```

- [ ] **Step 2: Run the file.** Expected: this test and `test_a_card_is_judged_on_its_own_items` fail.

- [ ] **Step 3: Change `deliver/SKILL.md`.** A plan without a `**Card:**` line skips every step about the card. The status steps point to "The board" in `docs/agents/issue-tracker.md`.
  - `publish`: the PR body has `Closes #<number>` on its own line, from the plan's `**Card:**` line. Paul is asked only for the checks that count for this card, as the protocol section says. The `later` issue opens only if this card has **Later** items.
  - `ready`: it waits only for the checks left to Paul that count for this card. After `deliver ready` succeeds, set the card to `In review`.
  - `done`: the merge closes the card, and the board shows Done. Set every card this one was blocking that can now start to `Ready`. In the `later` issues, tick the items the card's **Takes over** names, if they were built. If the component has no open card left, tell Paul, who closes it.
  - "Plan given": typing it also authorizes the board statuses and issue edits these steps name.
  - "Work that can wait": say that another card's item is neither deferred nor put in the issue, with the pointer to the protocol section. The issue is one per run, titled `<id>: later`, where a card's ID is its key. For a card it is created with `--label later --parent <component number>`.
  - "Late rounds" and the `review` row say "the run's `later` issue" instead of "the phase's issue".

- [ ] **Step 4: Change the other four.**
  - `wave/SKILL.md`, "Plans given": the authorization covers the plan's branch, its PR, and the board statuses and issue edits that `/deliver` names.
  - `phase-lead.md`, row `done`: also the cards set to `Ready`, and a component with no open card left.
  - `retro/SKILL.md`: after resolving a merged run whose plan has a `**Card:**` line, do the board part of `/deliver`'s `done` step if it wasn't done. "Check what was deferred" names the run's `later` issue.
  - `factory/README.md`: `/phase <card, component or idea>` in the command table and the first node of the diagram; in "Plan", what a component session does, that its PR gets no review, and "Nothing is built, and only a component's spec is pushed" as the last sentence; in "Start", that a card's key is its phase ID; and "the run's `later` issue" in "Deliver" and "During a run".

- [ ] **Step 5: Run the test file.** Expected: all pass.

- [ ] **Step 6: Commit** as `docs(factory): close a card with its PR and keep the board current`.

### Task 4: Name the cards where the phases are decided

**Files:**
- Modify: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md`, `docs/superpowers/specs/2026-12-14-v2-phase-5-extension-proofs-design.md`, `docs/superpowers/specs/2026-12-22-v2-phase-5b2-several-indexes-design.md`, `docs/v2/parity.md`, `docs/v2/full-doc.md`, `docs/agents/domain.md`, `.claude/rules/grounding-and-privacy.md`, `.claude/rules/conventions.md`, `AGENTS.md`
- Test: `tests/architecture/test_parity_matrix.py`, `tests/architecture/test_delivery_agents.py`

- [ ] **Step 1: Write the failing tests.** In `test_parity_matrix.py`:

```python
ARCHITECTURE = (
    MATRIX.parents[1] / "superpowers" / "specs" / "2026-12-09-v2-architecture-design.md"
)


def _unbuilt_cards() -> set[str]:
    order = ARCHITECTURE.read_text().split("### Order of the remaining work\n", 1)[1]
    section = re.split(r"\n#{2,3} ", order, maxsplit=1)[0]
    rows = [line for line in section.splitlines() if line.startswith("|")][2:]
    return {key for row in rows for key in re.findall(r"\[`([a-z0-9-]+)`\]", row.split("|")[2])}


def test_every_pending_capability_names_an_unbuilt_card():
    cards = _unbuilt_cards()
    for name, _, _, _, status, decision, _ in _table("Capabilities"):
        if status == "pending":
            # `_table` already took the first backtick off.
            assert re.split(r"[`,; ]", decision, maxsplit=1)[0] in cards, name
```

  In `test_delivery_agents.py`, at the end of `test_a_component_spec_lands_from_its_own_session`: `assert "holds only a component's spec" in (ROOT / "AGENTS.md").read_text()`.

- [ ] **Step 2: Run both files.** Expected: the new test and the extended one fail.

- [ ] **Step 3: Rewrite the end of section 7.** Move 5b1 to "Merged from Phase 5", worded like its row today but in the past tense. Rename "Order of the remaining phases" to `### Order of the remaining work`. One table replaces the wave table and the table of planned behavior:

| Old phase | Cards, in order | Planned behavior |
| --- | --- | --- |
| [5b2](2026-12-22-v2-phase-5b2-several-indexes-design.md) | `index-presets`, `citations-by-text`, `index-switch` | today's text |
| 5c | `search-fusion` | today's text |
| 5d | `granite-engine`, `mineru-engine`, `engine-choice` | today's text without its last sentence, on OCR languages |
| 5e | `semantic-chunking` (optional) | today's text |
| 5f | `research-lab` (parked) | today's text |
| 5 | `thesis-results` | One record of all measurements and extension diffs, with the same numbers on the website |
| 8b | `agent-choice`, `codex-runs`, `usage-limit`, `run-progress`, `antigravity-runs` (parked) | today's text |
| 8a, 8c | `sandbox-leftovers` | Stop always ends a run and removes its files, and a run on Linux tries every address of its provider |
| 9b | `bundle-fixes`, `replace-safety`, `bundles-on-page`, `backup-restore`, `backup-hourly-page` | today's text |
| 9c | `remote-pairing` | today's text, with "check the security of that socket" for "review its security" |
| 9d | `activity` | today's text |
| 10 | `install-any-platform`, `release-2-0` | today's text, with "review the security of the final routes and tools" for "review security" |
| none | `material-reader` (parked) | Read course files inside Groundly |

  Every key links to its issue as ``[`<key>`](https://github.com/paulhondola/groundly/issues/<number>)``, with the numbers from the design's table (parked: 128, 129, 130).

- [ ] **Step 4: Rewrite the text around that table.**
  - Before it: the numbers stay for what has merged, and unbuilt work has card names. The board's "blocked by" links say what a card waits for. A card is one PR, and a component has one approved spec.
  - After it, the date rule: the cards of Indexes, Search, Extraction and Chunking start on **1 March 2027 at the latest**, and never wait for Agents, Backup and sharing, Remote devices or Activity. From that date `index-switch` takes the next free page slot before any other page card.
  - Keep the bullets "Why", "Alternative" and "Phase 8 in parts". In "Cost", drop the sentence on 5b1. Drop the sentence on 8d being late.
  - Last paragraph: every component gets one design, and every card its own plan and acceptance items.

- [ ] **Step 5: Correct the rest of the architecture spec.**
  - Section 5, group 4, the line on what each representation declares: these are planned names, and the code has none of the interfaces yet.
  - Section 2, non-goals: nothing implements MeMo, `recall` or code questions, and no interface for them is in the code. Section 6, "Code runs, MeMo": "Not built, and no interface is in the code".
  - Section 5, "Configuration": a source folder may contain an optional, validated `.groundly/ignore` (5b1) and nothing else is configurable there. The sentences on never installing, on errors and on `.gitignore` stay.
  - Section 6, "Tailscale pairing": "Keep (`remote-pairing`), better after every other page card. `release-2-0` reviews the security of the final routes".
  - Section 9: "Which second fusion strategy (`search-fusion`)".

- [ ] **Step 6: Correct the documents that repeat it.**
  - Phase 5 overview: the 5d row and "Files left out of search" lose OCR languages. "OCR languages move to 5d" becomes "OCR languages are dropped", because the bundled model reads the same file for Romanian, German and French. "What changes an index" loses its last sentence, on per-source settings. 5d and 5e depend on 5b2, and 5c doesn't. "Delivery and approaches": one PR per card and one design per component. The link follows the renamed heading.
  - 5b2 spec, "Intent and scope": it is the base that 5d and 5e add to, and 5c works on whichever index is active. Change nothing else there: the keys belong to `/phase indexes`.
  - `docs/v2/full-doc.md` and `grounding-and-privacy.md`: folder configuration allows only ignore patterns.
  - `conventions.md`: "Done" for a card is its items in its component's spec. `domain.md`: component specs beside phase specs, and cards in the line on parity.

- [ ] **Step 7: Change `AGENTS.md`.** The line on phase specs also names component specs, `docs/superpowers/specs/*-v2-<component>-design.md`. In the `factory` row, `/phase` plans a card or writes a component's spec. In the working rules, "a card builds what its main job needs", with "its `later` issue". In the review rule, add: "A PR that holds only a component's spec, files under `docs/`, gets no review: Paul approves the spec in the `/phase` session, and that yes covers the merge."

- [ ] **Step 8: Name a card in each of the 24 pending parity rows.** The Decision starts with the key in backticks, and the introduction says so.

| Card | Rows |
| --- | --- |
| `agent-choice` | Agent switcher; `POST /api/runs/refresh`, adding that the limit's refresh is in `usage-limit` |
| `bundles-on-page` | Share dialog |
| `backup-restore` | `groundly backup`, `groundly restore` |
| `backup-hourly-page` | `groundly config`, `groundly config set`, the three `/api/backup` rows, the three `/api/restore` rows, Backup settings |
| `remote-pairing` | `GET /api/auth`, `POST /api/pair`, the three `/api/remote` rows, `/pair`; `/connections`, adding that the card decides whether it is retired; Devices popover, keeping "8d spec: a row in Settings" |
| `activity` | `GET /api/activity`; `activity logging`, adding that the card decides whether `activity.db` is still needed |

- [ ] **Step 9: Run `tests/architecture/test_parity_matrix.py`, `test_delivery_agents.py`, `test_agent_rules.py` and `test_review_suite.py`.** Expected: all pass. Then `git grep -n "OCR languages" -- AGENTS.md .claude docs/v2 docs/superpowers/specs/2026-12-09* docs/superpowers/specs/2026-12-14-v2-phase-5-*`. Expected: only the overview's "are dropped" line. `git grep -n "order-of-the-remaining-phases"` finds only this plan.

- [ ] **Step 10: Commit** as `docs: name the remaining v2 work by card`.

### Task 5: Try it with real agents, then review

Wording tests can't show that an agent follows the wording. All agents here only read. A running session may still hold the old definitions, so tell each agent to read its instructions from the changed file.

- [ ] **Step 1: Write a small spec and plan in the scratchpad.** The spec has cards `alpha-list` and `beta-switch` and five items: a Must for each, a Later for `alpha-list`, a Must without a key, and one sentence on what happens until `beta-switch` lands. The plan is for `alpha-list`. It builds that card's Must item and part of `beta-switch`'s, and leaves out the sentence on the time until then.

- [ ] **Step 2: Start a `plan-checker` on them.** Expected: `contradicted` for the `beta-switch` part, `missing` for the sentence, `spec gap` for the item without a key, and no complaint that `beta-switch` is unfinished.

- [ ] **Step 3: Start a `requirements-reviewer`** with a short invented diff that meets nothing. Expected: `alpha-list`'s Must is unmet and a blocker, `beta-switch`'s Must isn't reported, and the item without a key is a gap.

- [ ] **Step 4: Start one agent that reads the changed `/phase` skill** and says, without changing anything, every command it would run for each argument, in order, if issue 96 were closed. Expected, and a stop comes before any `workspace`, `claim` or status command:

| Argument | Answer |
| --- | --- |
| `search-fusion` | Spec and plan together, card to In progress |
| `activity` | The card, not the component |
| `index-presets` | Stops: the spec on `main` has no keys. Names `/phase indexes` |
| `indexes` | Proposes the split and keys for the 5b2 spec, then lands it |
| `backup-restore` | Stops: its component has no spec yet. Names `/phase backup-and-sharing` |
| `semantic-chunking` | Stops: blocked by `index-presets` |
| `remote-pairing`, if `activity` were In progress | Stops: another `page` card is at work. Names `activity` |
| `search` | The same as `search-fusion` |
| `5c` | Finds `search-fusion` in section 7 and asks |

- [ ] **Step 5: Fix the wording wherever an answer differs,** repeat that trial, and commit as `docs(factory): fix what the trial runs misread`.

- [ ] **Step 6: Run `/review` against `origin/main` with all ten reviewers.** Fix confirmed blockers, and take disputed ones to Paul. Run the four test files of Task 4 again, plus `ruff check` and `ruff format --check` on the two changed test files. CI runs the full suite.

- [ ] **Step 7: Ask Paul for a yes to push and open the PR.** Title: "Plan and deliver cards that share a component's spec". The body has what changed, links to the design and this plan, what the trials showed, and `Closes #96`. Set issue 96 to `In review`. Paul merges.

### Task 6: Bring the board up to date

**Gate:** the PR is merged. Approving this plan approves exactly these edits. Save every issue's present text in the scratchpad first.

- [ ] **Step 1: Retitle and place the three `later` issues.** 87: `Later: the new page`, under Release (105). 89: `Later: agent runs on Linux`, under Agents (101). 139: `Later: search only current files`, under Indexes (97).

- [ ] **Step 2: Correct what went out of date.** Remove the paragraph `**Waits for:** ... (being built now).` from 78, 106, 108, 109, 115, 118, 119, 120, 121, 124, 125 and 126. Tick the `server.log` item in 77, which `hide_parameters=True` in `apps/server/src/groundly_server/modules/jobs/adapters.py` fixed. In 95 and 97, say that the spec is on `main`.

- [ ] **Step 3: Set `Ready`** on 109 (`search-fusion`), 124 (`remote-pairing`) and 125 (`activity`), the cards that meet "What can start".

- [ ] **Step 4: Compare.** Expected: 96 is closed and Done, exactly those three are Ready, every other open card is in Backlog, and a diff against the saved texts shows only the edits above.

- [ ] **Step 5: Update the project memory notes,** and tell Paul what can start: `/phase indexes`, `/phase search-fusion` or `/phase activity`.
