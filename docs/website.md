# Groundly website

Draft for the [website](../website/src/routes/+page.svelte). Product status checked against [v2 through Phase 7](https://github.com/paulhondola/groundly/tree/a7f5a72ac3d3).

## One question, three ways in

Use a single example throughout. A student missed a question about how OpenMP assigns work to threads. They return tomorrow with ten minutes to study. Can they find the gap, check the lecture and try again?

| Page | Visitor’s question | First meaningful action |
| --- | --- | --- |
| Home · Student work | What should I study next? | Try a question and open its source |
| [Research](../website/src/routes/research/+page.svelte) · Thesis notebook | Why did this passage come up? | Change one retrieval setting and compare ranks |
| [Engineering](../website/src/routes/engineering/+page.svelte) · Portfolio | How did the request reach that passage? | Trace a search from the study page through Core and RAG |

Keep Research and Engineering in the header. Each page works as a direct entry point and links back to the same example.

## Home

**Pick up where you left off.** Turn a folder of lectures into a topic map and practice questions you can trace back to the page. Groundly brings local models and the AI agent you already use into one study workspace.

1. **First screen.** Show the promise, the silver orb and **Try a question**. Let visitors skip straight to practice. Offer **Install Groundly**, which leads to the commands.
2. **Follow one course.** Start with scattered slides and a lost chat. As the orb becomes a book, constellation and question, pin the actual Groundly interface. Zoom from the subject library to a weak topic and its practice question. Explain how the saved map and question bank spare the student from rebuilding context.
3. **Hand over to the learner.** Let visitors answer before showing feedback. Reveal the cited passage, then show where the attempt appears in history and on the mastery map. Preview single-choice, multiple-select and written questions. Groundly grades choices on submission. The connected agent reviews written answers later.
4. **Explain the setup.** Local models help find and rank passages. A compatible agent can use an existing subscription to build the map and draft questions through MCP. Groundly checks citations and needs no model API key. A cloud agent may send passages to its provider.
5. **Go deeper.** Beside the cited result, offer a miniature ranking comparison and a playable request trace. Each opens its dedicated page. Close with **Start with one course** and a setup guide. Mention learning an unfamiliar project as a second use case.

## Research work

Frame the notebook around a testable question. Hold the query and candidate passages fixed, change the ranking method and show which passage moved and why. Keep a trial log with settings, metric, input and limitations. Label simulated examples. Report measured results with their dataset, hardware, version and source, including the [v1 baseline](v2/baseline.md).

Extend the notebook to OCR comparisons and chunking experiments as results become available. Treat MeMo recall as an open research question.

## Engineering portfolio

Open on the system overview. Play the same search, then let visitors pan and zoom into connected particle orbs. Selecting a stage reveals its input, output, caller and source link. Show why the boundaries matter by swapping an OCR adapter inside RAG while Core’s contract stays stable.

Distinguish the [experimental v1 ACP driver](superpowers/specs/2026-12-05-acp-agent-driver-design.md) from planned v2 agent controls and sandboxed runs. Running student code is a separate future extension. Code snippets in choice questions work today.

## Publication checks

- Use synthetic course material in demos. Show planned features in context with a visible status label. Check the [architecture roadmap](superpowers/specs/2026-12-09-v2-architecture-design.md) before publishing.
- Keep the dark palette and silver particles. Every interactive example must work by keyboard and touch, with a still alternative for reduced motion.
- Check the tour against the [map](https://github.com/paulhondola/groundly/issues/3) and [practice](https://github.com/paulhondola/groundly/issues/4) stories and the [current grading design](https://github.com/paulhondola/groundly/blob/a7f5a72ac3d3/docs/superpowers/specs/2026-12-18-v2-phase-7-tests-and-mastery-design.md).
