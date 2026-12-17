---
name: phase
description: Plan the next Groundly development phase with Paul, from exploration and grilling to an approved spec and a committed plan ready for /deliver.
argument-hint: "[phase or idea]"
disable-model-invocation: true
---

Plan this with Paul: $ARGUMENTS

If that's empty, propose the next unbuilt phase from the architecture spec and confirm it with Paul. If the phase already has a spec or a plan, read it, tell Paul which step below it has reached, and continue from there.

This session produces documents only. Product code starts with `/deliver`.

## 1. Explore

Read these before asking anything:

- the architecture spec and the other documents listed in `docs/agents/domain.md`
- the parity entries assigned to this phase
- the previous phase's spec: what it deferred, and what its acceptance measured
- every retrospective in `factory/retros/` written since the previous phase's spec: each point left for this phase's design is an open item below, and each "Watch" or "Check next time" line about planning applies to this session
- the code this phase would touch, and its open GitHub issues

Then give Paul one page: what exists today, what the phase must deliver, what earlier decisions already settle, and what is open. Done when every open item is a decision only Paul can make, or a doubt to test in step 3.

## 2. Grill

Use the `mattpocock-skills:grilling` skill on the open decisions. It is the only interview, so leave out `superpowers:brainstorming` unless Paul asks for it. Treat the architecture spec's decisions as settled. When an answer contradicts one, say so and ask whether Paul is changing it.

Done when Paul confirms that you both understand the phase the same way.

## 3. Test doubts

List what the design relies on but nobody has shown to be true, such as a library's behavior, a speed or a quality. For each, suggest the cheapest way to find out: the documentation, a measurement or a throwaway prototype. Paul picks what to run and with which skills. Keep prototypes in the scratchpad. Take surprises back to step 2.

Done when each doubt is answered, or Paul accepts it as a risk to name in the spec.

## 4. Spec

Create the phase branch from the current `origin/main`, in the main checkout. Write `docs/superpowers/specs/YYYY-MM-DD-v2-phase-<id>-design.md` in the shape of the previous phase's spec: intent and scope, approaches considered, the design, and acceptance criteria that can each be checked. Put any changed decision in the architecture spec, and in `.claude/rules/` where a rule follows from it, in the same commit. If the phase is too big for one PR, propose how to split it and continue with the first part.

Read it once as a builder who wasn't in this conversation, and close the gaps. Show Paul the spec and the decisions you filled in yourself. Commit it once Paul approves it, marked as approved.

## 5. Plan

Use the `superpowers:writing-plans` skill, with these differences because `/deliver` will run the plan:

- Each `### Task N: Title` goes to a new agent that sees only the plan, the spec, the commits and short notes. State everything it needs.
- Every checkbox belongs to a numbered task, and an agent can finish it without Paul. Put Paul's decisions and inputs before the first task. If one has to come later, write it as a gate that stops the task.
- Publishing, CI, the review and the merge belong to `/deliver`, so they aren't tasks.
- If the branch changes `AGENTS.md`, `CLAUDE.md`, `.claude/rules/` or `.github/`, the plan's header has one line listing each file, including those already changed with the spec: ``**Rule files changed:** `<path>`, `<path>` ``. Changes to the files that control a run, listed in `factory/README.md`, can't be part of a plan.
- In the plan's header, replace the line about sub-skills with: "Run with `/deliver`." Skip the choice of execution method.

Then check the plan against the checkout. Every path, name, signature and command it mentions exists or is created by an earlier task, and every acceptance criterion in the spec has a task that proves it. Run `node factory/src/cli.ts plan <plan>` and fix what it refuses.

Last, start the `plan-checker` agent with only the plan's path. You wrote the plan, so you would read it the way you meant it. Check each problem it reports against both texts. Correct the plan where it is right, and take every `spec gap` to Paul. If the corrections change what a step builds, run it once more. Done when every problem is corrected, decided by Paul or shown to be wrong.

## 6. Hand over

Commit the plan. Check that the branch contains the current `origin/main` and has nothing uncommitted. Give Paul the link to the plan, its task list, the rule files it declares, what you and the `plan-checker` corrected in step 5 and the remaining risks. End with the exact `/deliver <plan>` line, and ask Paul to type it in a new session. Typing it approves the plan. Pushing and starting the run are up to Paul.
