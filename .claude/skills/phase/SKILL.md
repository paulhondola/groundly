---
name: phase
description: Plan the next Groundly development phase with Paul, from exploration and grilling to an approved spec and a committed plan ready for /deliver.
argument-hint: "[phase or idea]"
disable-model-invocation: true
---

Plan this with Paul: $ARGUMENTS

If the argument is empty, inspect the roadmap and confirm the next phase ID before opening a workspace. For an unnumbered idea, choose a stable lowercase slug. Check `node factory/src/cli.ts workspace current` first. When resuming inside a registered phase workspace, reuse its ID.

Run `node factory/src/cli.ts workspace <phase-id>` from the trusted repository. It creates or reopens the phase worktree and prints its absolute root and branch. Use that root for every command and agent from this point. If an existing phase branch predates these factory commands, invoke the absolute trusted `factoryCli` path from the workspace output with that root as cwd. Carry both paths into the next session. When direct reopening would load an older skill, explicitly resume using the current skill from the trusted checkout that provided the CLI. If you can't launch a session or scope an agent to that checkout, give Paul the exact path and `/phase <id>` to resume from it. Verify the Git root and branch before writes. An existing phase in a legacy checkout stays there unless explicitly moved with its work preserved.

Acquire `node factory/src/cli.ts claim acquire phase <session-label>` in the workspace. Keep its token local to the orchestrator and pass it in `GROUNDLY_FACTORY_CLAIM` for guarded commands. Use the actual host session ID when available, or a unique label. If resuming with a recovered token, pass it to the same acquire command to reuse the claim. If claimed already, use the recovery instructions in [the factory README](../../../factory/README.md). If there is already a spec or plan, resume from its current stage. This session produces documents only. Product code starts with delivery.

## 1. Explore

Read these before asking anything:

- the architecture spec and the other documents listed in `docs/agents/domain.md`
- the parity entries assigned to this phase
- the previous phase's spec: what it deferred, and what its acceptance measured
- every retrospective in `factory/retros/` written since the previous phase's spec: each point left for this phase's design is an open item below, and each "Watch" or "Check next time" line about planning applies to this session
- the code this phase would touch, and its open GitHub issues. Show Paul the open items in `later` issues (`gh issue list --label later`) that sit in that code, and let them choose whether this phase takes any

Then give Paul one page: what exists today, what the phase must deliver, what earlier decisions already settle, and what is open. Done when every open item is a decision only Paul can make, or a doubt to test in step 3.

## 2. Grill

Use the `mattpocock-skills:grilling` skill on the open decisions. It is the only interview, so leave out `superpowers:brainstorming` unless Paul asks for it. Treat the architecture spec's decisions as settled. When an answer contradicts one, say so and ask whether Paul is changing it.

Done when Paul confirms that you both understand the phase the same way.

## 3. Test doubts

List what the design relies on but nobody has shown to be true, such as a library's behavior, a speed or a quality. For each, suggest the cheapest way to find out: the documentation, a measurement or a throwaway prototype. Paul picks what to run and with which skills. A probe of a security control observes its effect where it is received, never the value that was meant to be sent. Keep prototypes in the scratchpad. Take surprises back to step 2.

Done when each doubt is answered, or Paul accepts it as a risk to name in the spec.

## 4. Spec

In the phase worktree, write `docs/superpowers/specs/YYYY-MM-DD-v2-phase-<id>-design.md` in the shape of the previous phase's spec: intent and scope, approaches considered, the design, and acceptance criteria that can each be checked.

Split the acceptance list in two, so the phase builds only what its main job needs:

- **Must:** everything that breaks one of the words in "What a blocker breaks" in `.claude/skills/review/protocol.md` when it is missing. When in doubt, it goes here.
- **Later:** the rest. Each item says in a few words what happens until it is built, such as a plain error. `/deliver` puts these in the phase's issue. A v1 capability can go here only if its parity row moves to Phase 10 in the same commit.

An agent runs every check, live ones on the page with the real Claude included, unless it is one of these:

- **Judgment:** whether something reads well, looks right or helps in a real study session. An agent still checks everything around it that can be observed, such as the layout at phone width.
- **Access:** a sign-in, a password, a system dialog, a device the agent can't reach, or a command only a person can type, such as `/wave`.
- **Consequences:** anything that costs money, publishes something or can't be undone.

"It uses the page", "it uses the real Claude" and "it is a manual check" aren't reasons. A check an agent can run is an ordinary criterion. Only the others stand under "Paul", each with its reason beside it.

Put any changed decision in the architecture spec, and in `.claude/rules/` where a rule follows from it, in the same commit. If the phase is too big for one PR, propose the split. Give each separately delivered part its own phase ID. Keep the current checkout and drafts for the first part using the guarded `workspace rename <first-id>` command before delivery.

Read it once as a builder who wasn't in this conversation, and close the gaps. Show Paul the spec, the split and the decisions you filled in yourself. Commit it once Paul approves it, marked as approved.

## 5. Plan

If the spec was approved without a **Must** and **Later** split, propose one first and have Paul approve it. The same goes for a finished plan you are asked to recheck.

Use the `superpowers:writing-plans` skill, with these differences because `/deliver` will run the plan:

- Each `### Task N: Title` goes to a new agent that sees only the plan, the spec, the commits and short notes. State everything it needs.
- Every checkbox belongs to a numbered task, and an agent can finish it without Paul. Put Paul's decisions and inputs before the first task. If one has to come later, write it as a gate that stops the task.
- Each task names the tests it needs, and "watch it fail" names only the new ones. CI runs the full suite, so no task orders one, the last one included.
- If the phase talks to an outside program, such as an agent, its first real run is the first step of the next task, as soon as the path works from end to end. Fakes record what they are sent, and a test of a security control reads that record.
- The remaining checks an agent can run form the last task, "Check it for real", which comes before the review. Every live check step, there or earlier, says what to prepare (a temporary home has no models, so also where those come from), what to do, what to look for, and the most real runs it may use. A behavior that a test can cover still gets its test: a live check is for what tests with fakes can't show.
- Set the limit on real runs of Claude yourself, without asking: what each check needs, plus one repeat. Put it on one line in the plan's header: ``**Approved runs:** Task 8: Create topic map, at most 2 runs``.
- If the phase changes a database, its task says "the next version after `main`'s", not a fixed number, and names any open phase that changes the same database.
- Publishing, CI, the review and the merge belong to `/deliver`, so they aren't tasks.
- If other phases must be merged before this one lands, the plan's header names them on one line: ``**Lands after:** `<phase>`, `<phase>` ``. A task that needs another phase's code comes last, behind a gate that names the phase and says that `main` is taken in there. That phase is also on the header line. Approving the plan approves taking `main` in there.
- No task builds a **Later** item. What the spec says happens until then is built and tested like any criterion.
- If the branch changes `AGENTS.md`, `CLAUDE.md`, `.claude/rules/` or `.github/`, the plan's header has one line listing each file, including those already changed with the spec: ``**Rule files changed:** `<path>`, `<path>` ``. Changes to the files that control a run, listed in `factory/README.md`, can't be part of a plan.
- In the plan's header, replace the line about sub-skills with: "Run with `/deliver`." Skip the choice of execution method.

Then check the plan against the checkout. Every path, name, signature and command it mentions exists or is created by an earlier task, and every **Must** criterion in the spec has a task that proves it. Run `node factory/src/cli.ts plan <plan>` and fix what it refuses.

Compare the plan's files with every other open plan and phase branch (`git worktree list`, `gh pr list`, `git diff origin/main...<branch>`). Name each function that both change, and which phase lands second, on one line in the plan's header: ``**Shared code:** `<path>` `<function>` with `<phase>`; `<phase>` lands second``. The second can be this phase. Generated files don't count.

Last, commit the plan and start two `plan-checker` agents on that commit, separately, because each finds problems the other misses. Give each the plan path and the expected absolute worktree root, branch and commit. Require it to verify all three before reading the plan. You wrote the plan, so you would read it the way you meant it. Check each problem they report against both texts. Correct the plan where they are right, and take every `spec gap` to Paul.

After any later edit to the plan, the spec or a rule, however small, commit it and run one `plan-checker` on the new commit. The handover refuses a plan that changed after its last check. Done when the last check covers the committed text and every problem is corrected, decided by Paul or shown to be wrong.

## 6. Hand over

Run guarded `node factory/src/cli.ts workspace plan <plan-path> <checked-commit>` with the commit the last `plan-checker` read, to bind the plan to this phase. Check that the branch contains the current `origin/main` and has nothing uncommitted. Give Paul the link to the plan, its task list, the rule files it declares, the approved runs, the checks left to them with each reason, the shared code, what you and the `plan-checker` agents corrected in step 5 and the remaining risks. Release the writing claim with `claim release`, using its token. End with the workspace path to open and, in a code block of its own, only the `/deliver <plan>` line. Say that it has to be typed in a new session started in that folder, because pasted text doesn't run a command. Keep notes for the run out of that block, to be sent once it has started. Several plans can also run at once: `/wave <plan>`, typed in a session started in the main checkout, takes one or more plans and does the same for each. Typing either line approves the plan and its approved runs. Pushing and starting the run are up to Paul.
