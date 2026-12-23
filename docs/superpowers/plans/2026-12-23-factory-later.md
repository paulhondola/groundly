# Work That Can Wait Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** What doesn't break a phase's main path, study data, citations, privacy or security goes into one issue per phase instead of into the PR.

**Architecture:** A review finding says what it breaks. The script lets a blocker that breaks nothing be deferred to an issue, and treats it like a waiver that doesn't hold the landing. The rest is instructions.

**Tech Stack:** TypeScript run directly by Node 26 (`node:test`), Python 3.11+ with pytest, Markdown skills.

**Spec:** [2026-12-23-factory-later-design.md](../specs/2026-12-23-factory-later-design.md)

## Global Constraints

- Build this first on the branch `factory-wave`, then the [`/wave` plan](2026-12-23-factory-wave.md). Paul wants both in one PR. No delivery may run when it merges.
- The words are exactly `main path`, `study data`, `citations`, `privacy`, `security` and `none`.
- Paul's waivers still leave the merge to them.
- Run records written before this must still load.
- Comments state intent, never history.

## Review Focus

- A deferred problem is reported again, now with a break: it blocks again (Task 1).
- A PR has one deferred and one waived blocker: it still waits for Paul (Task 1).
- A blocker is marked `none` together with a real break: refused (Task 1).
- Two reviewers disagree on what the same problem breaks: it blocks (Task 2, instruction).

---

### Task 1: The script knows a blocker that can wait

**Files:**
- Modify: `factory/src/run.ts` (`Finding`, `openBlockers`), `factory/src/github.ts` (`review`, `ready`)
- Test: `factory/test/deliver.test.ts`

**Interfaces:**
- Produces: on `Finding`, `breaks?: string[]` and `deferred?: string`, the issue's URL. `ready` also returns `deferred: Finding[]`.
- Produces: `export const BREAKS = ["main path", "study data", "citations", "privacy", "security"]` in `run.ts`.

- [x] **Step 1: Write the failing tests**

Give both `blocker` constants in the file `breaks: ["security"]`. After "a waived blocker reported again as advice keeps its waiver" add:

```ts
const minor: Finding = { ...blocker, breaks: ["none"], problem: "wrong case in a name" };
const deferred: Finding = { ...minor, deferred: "https://github.com/o/r/issues/9" };

test("a blocker says what it breaks, and only one that breaks nothing can be deferred", async (t) => {
  const refuses = (name: string, pattern: RegExp, finding: object) => t.test(name, (t) => {
    const f = published(t);
    assert.throws(() => review(f.root, reviewReport(f, { findings: [finding as Finding] })), pattern);
    assert.equal(recorded(f.root).review, null);
  });
  await refuses("nothing said", /what it breaks/, { ...blocker, breaks: undefined });
  await refuses("an empty list", /what it breaks/, { ...blocker, breaks: [] });
  await refuses("an unknown word", /what it breaks/, { ...blocker, breaks: ["speed"] });
  await refuses("none beside a break", /what it breaks/, { ...blocker, breaks: ["none", "privacy"] });
  await refuses("deferred without an issue", /issue/, { ...minor, deferred: "later" });
  await refuses("deferred with a break", /can't wait/, { ...deferred, breaks: ["citations"] });
});

test("a deferred blocker needs no fix, stays in later reviews and doesn't hold the landing", async (t) => {
  const f = published(t);
  f.gh.reply("run list", ciRow("completed", "success"));
  await ci(f.root);
  assert.deepEqual(review(f.root, reviewReport(f, { findings: [minor] })).blockers, [minor]);
  assert.deepEqual(review(f.root, reviewReport(f, { findings: [deferred] })).blockers, []);
  assert.equal(nextStep(f.root)?.step, "ready");
  repaired(f);
  review(f.root, reviewReport(f));
  assert.deepEqual(recorded(f.root).review?.findings, [deferred]);
  f.gh.write("pr ready", { "pr list": [pr(f.head(), { isDraft: false })] });
  assert.deepEqual((await ready(f.root, noWait)).deferred, [deferred]);
  merges(f);
  assert.equal(land(f.root).next.step, "done");
});

test("a deferred blocker reported again with a break is open again", (t) => {
  const f = published(t);
  review(f.root, reviewReport(f, { findings: [deferred] }));
  repaired(f);
  const again: Finding = { ...minor, breaks: ["study data"] };
  assert.deepEqual(review(f.root, reviewReport(f, { findings: [again] })).blockers, [again]);
  assert.deepEqual(recorded(f.root).review?.findings, [again]);
});

test("a waived blocker beside a deferred one still holds the landing", async (t) => {
  const f = await readied(t, [deferred, { ...blocker, waived: "Paul: by design" }]);
  assert.deepEqual(land(f.root).next, { step: "held", reason: "a blocker was waived", blockers: [] });
});
```

- [x] **Step 2: Run them.** `node --test test/deliver.test.ts` in `factory`. Expected: FAIL on three of the four. "reported again with a break" already passes and guards the change.
- [x] **Step 3: Implement.** `review` checks only the findings of the report it is given, so old records load. Messages: `A blocker says what it breaks: main path, study data, citations, privacy, security or none`, `A deferred blocker needs the URL of its issue`, `Only a blocker that breaks nothing can be deferred: <breaks> can't wait`. A deferred finding is kept in later reviews by the rule that keeps a waiver.
- [x] **Step 4: Run** `pnpm check` and all tests. Expected: PASS. `deliver.test.ts` runs its tests one after another, so split it into parallel runs with `--test-name-pattern`.
- [x] **Step 5: Commit** as `feat(factory): let a blocker that breaks nothing wait in an issue`.

### Task 2: The instructions sort work by what it breaks

**Files:**
- Modify: `.claude/skills/phase/SKILL.md`, `.claude/skills/deliver/SKILL.md`, `.claude/skills/review/SKILL.md`, `.claude/skills/review/protocol.md`, `.claude/skills/retro/SKILL.md`
- Modify: `.claude/agents/requirements-reviewer.md`, `plan-checker.md`, `implementer.md`, `review-fixer.md`
- Modify: `AGENTS.md`, `factory/README.md`, `docs/superpowers/specs/2026-12-09-v2-architecture-design.md`
- Test: `tests/architecture/test_delivery_agents.py`

- [x] **Step 1: Write the failing test**

```python
def test_what_a_blocker_breaks_has_the_same_words_everywhere():
    script = (ROOT / "factory/src/run.ts").read_text()
    words = re.findall(r'"([^"]+)"', script.split("export const BREAKS = [", 1)[1].split("]", 1)[0])
    assert words == ["main path", "study data", "citations", "privacy", "security"]
    for path in (".claude/skills/review/protocol.md", ".claude/skills/deliver/SKILL.md"):
        text = (ROOT / path).read_text()
        assert all(f"`{word}`" in text for word in [*words, "none"]), path
    phase = (ROOT / ".claude/skills/phase/SKILL.md").read_text()
    assert "**Must**" in phase and "**Later**" in phase
```

- [x] **Step 2: Run** `uv run --locked pytest tests/architecture/test_delivery_agents.py -q`. Expected: FAIL.
- [x] **Step 3: Edit the reviewing side**
  - Protocol: the table under "The line" with its three additions. Each blocker names one or more of the five words, or `none`. This replaces the question whether it touches study data or a citation.
  - Review skill: a blocker that breaks nothing doesn't give the verdict **Block**. It is listed under "Can wait". In a later round the reviewers also get the deferred ones, and report one again only if it breaks something.
  - `requirements-reviewer`: mandatory means the spec's **Must** list, or the whole list if the spec has no split. A **Later** item isn't reported as missing. The sentence "An unmet mandatory criterion is a blocker" stays. A criterion that fails in normal use breaks the `main path`. One that fails only in a rare case is judged by what that case does.
- [x] **Step 4: Edit the building side**
  - Phase skill: the **Must** and **Later** split in the spec step, approved by Paul with the spec, and a spec approved without one gets it before its plan is written or rechecked. No task for a Later item. The parity rule. Open items of `later` issues in the code the phase touches are shown to Paul.
  - `plan-checker`: reports a task that builds a Later item, not a missing one.
  - `implementer` and `review-fixer`: a `Differs from the spec:` line ends with `Breaks: <words>`.
  - Deliver skill: the issue (one per phase, title `Phase <id>: later`, label `later`, opened with the PR or with the first deferred problem, authorized by `/deliver`), its item format, and that a waived blocker goes there only when Paul says so. `review` row: defer blockers marked `none`, unless another reviewer names a break for the same problem. `task` and `ask` rows: a difference that breaks nothing is saved as `Decided <n>: deferred, <issue URL>` without asking. Late rounds: defer first, then as today. Updates and the final report list what was deferred. The report's JSON example shows `breaks` and `deferred`. The rule that every gap is a question for Paul gets this one exception.
  - If Paul says before the merge that an item can't wait, the review is recorded again with the break. After the merge it is an ordinary fix.
  - Retro skill: did anything deferred turn out to break something?
- [x] **Step 5: Edit the project documents**
  - `AGENTS.md`: the line in one sentence, and that a deferred blocker doesn't hold a PR. README: the same under "Deliver" and "Landing".
  - Architecture spec, Phase 10: every item in a `later` issue is fixed or dropped by Paul.
  - Architecture spec, "Order of the remaining phases": the four waves Paul agreed to on 23 December and what each phase waits for. Add 8d and split 5b into 5b1 and 5b2. Move 7 and 9a from the planned to the delivered table. Correct "8b and 8c add agents and Linux without changing Core". This replaces a separate docs PR. The 5b1, 5b2 and 8d specs reach `main` with their own phases.
- [x] **Step 6: Run** `uv run --locked pytest tests/architecture -q`. Expected: PASS.
- [x] **Step 7: Commit** the factory instructions as `docs(factory): sort work by what it breaks`, and the architecture spec alone as `docs: record the waves and clear later issues in Phase 10`.

### Task 3: Try the line on 9a

- [x] **Step 1: Sort.** Take the text of the 15 blockers of PR 72's five reviews from its archived history, without the reviewers' severity notes. Give a fresh `requirements-reviewer` the protocol and the 9a spec and ask only what each one breaks.
- [x] **Step 2: Check.** Everything that touched study data, citations or security must have a break. If one is missing, make the protocol's wording clearer and repeat with a new agent.
- [ ] **Step 3: Show Paul** the sorted list before the PR merges.
- [ ] **Step 4: Create the label** `later` and add it to issues 77 and 78 when the PR merges.
