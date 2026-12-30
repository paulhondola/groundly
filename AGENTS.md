# Groundly v2

Groundly is a local-first study app: it indexes course materials, serves cited evidence to AI agents over MCP, verifies the questions they write back, and runs tests on a local page. It is a bachelor thesis project, and the architecture itself is one of the thesis results: every pattern must be justified by an extension or guarantee it carries.

## Where things are decided

- **Architecture and decisions:** [v2 architecture spec](docs/superpowers/specs/2026-12-09-v2-architecture-design.md) — the source of truth.
- **Phase and component specs:** `docs/superpowers/specs/<date>-<component, card or idea>-design.md`; plans in `docs/superpowers/plans/`. Older ones may have `v2-` or `v2-phase-` after the date.
- **v1 parity:** [docs/v2/parity.md](docs/v2/parity.md) — every v1 capability with its v2 phase.
- **Performance baseline:** [docs/v2/baseline.md](docs/v2/baseline.md).
- **v1 reference only:** [docs/v1/](docs/v1/README.md) and commit `d4cc0fb` (`git show d4cc0fb:<path>`). v1 is retired; nothing in v2 reads its data.

## Binding rules

Read these before changing code. Claude Code loads them automatically; other agents must open them.

- [.claude/rules/architecture.md](.claude/rules/architecture.md) — runtime, module layers, services, jobs, packaging.
- [.claude/rules/grounding-and-privacy.md](.claude/rules/grounding-and-privacy.md) — grounding, gates, evidence, trust layers, privacy, no key.
- [.claude/rules/conventions.md](.claude/rules/conventions.md) — contracts, frontend, observability, enforcement, tests, style.

## Workspace

| Path | Responsibility |
| --- | --- |
| `apps/server` | Core: application, HTTP API, `/mcp`, job manager, worker lifecycle |
| `apps/cli` | Terminal commands, an HTTP client of Core |
| `apps/mcp` | Stdio relay to Core's `/mcp` |
| `apps/ui` | SvelteKit static SPA, built output committed into the server package |
| `web` | Public website: a standalone, pre-rendered SvelteKit project, never part of the install |
| `services/rag` | Extraction, indexing, embeddings, retrieval, reranking |
| `services/bridge` | ACP bridge: agent profiles, binary checks, the permission seam, a run's events |
| `services/sandbox` | Sandbox: starts an agent confined, relays its stdio, ends its process tree |
| `packages/contracts` | Core-owned public and worker transport models |
| `packages/client` | Handwritten Python HTTP client |
| `tests` | Cross-package architecture, contract, integration and security tests |
| `bench` | Benchmark inputs |
| `tooling` | Development tooling (fixture generator) |
| `factory` | Standalone TypeScript project behind `/phase` (plan a card, or write a component's spec), `/deliver` (take an approved plan to a reviewed PR), `/wave` (deliver several plans at once) and `/retro` (learn from a finished run) |

Checks, from the repository root:

```sh
uv sync --locked
uv run --locked pytest  # the full suite: CI runs it on main, and on a PR every job the change can affect; agents don't
uv run --locked --all-packages lint-imports --no-cache
uv run --locked --all-packages pyrefly check
uv run --locked --all-packages ruff check src apps packages services tests
uv run --locked ruff format --check .
```

## Working rules

- Develop on phase branches and merge main phases directly into `main`. Commit finished, tested work.
- A delivery merges its own PR when its update from `main` needed no conflict resolution, CI is green, no blocker was waived and Paul typed the command. Otherwise, as in a project thread, Paul merges.
- A card builds what its main job needs. Work that breaks neither its main path, study data, citations, privacy nor security can wait in its `later` issue, and doesn't hold its PR.
- Run the tests a change affects: the ones the plan names, and those of any other module the change touched. CI runs the full suite on `main`, and on a PR every job the change can affect. A change to macOS-specific code also runs its macOS tests that aren't marked `slow`, because CI runs those only on Linux.
- A decision change updates the v2 architecture spec in the same commit. A card of a component with several cards edits neither its component's spec nor the architecture spec: if it has to change a decision, that lands first, in a PR for the component's spec. What the card learned goes into its plan and its PR.
- At PR completion run the [project review skill](.claude/skills/review/SKILL.md) once (`/review`). Dispatch all ten independent reviewers. If a built-in command takes precedence, ask the host to follow `.claude/skills/review/SKILL.md` and dispatch all ten. Inside a delivery, a round after a fix runs fewer reviewers, as the skill says. Skip per-task reviews. A PR that holds only a component's spec, files under `docs/superpowers/specs/` and `docs/v2/`, gets no review: Paul approves the spec in the `/phase` session, and that yes covers the merge.
- New design or development starts in its own worktree and branch, from the current `origin/main`, before anything is written. Name the branch `<kind>/<what it does>`, such as `feat/model-choice`, with the kind `feat`, `fix`, `bug`, `docs`, `design`, `web`, `ci`, `test` or `chore`, and never a `claude/`, `paulhondola/` or `v2` prefix. Name a worktree you create after the feature. `/phase` sets both up. In a project thread, that is the worktree the thread opened in, whose generated folder name stays: switch it to a properly named new branch first. Paul can ask in their own words: follow [phase](.claude/skills/phase/SKILL.md) to plan and [deliver](.claude/skills/deliver/SKILL.md) to build an approved plan.
- Never commit `docs/refactoring-draft.md`, `bench/results/`, `bench/reference/` or course material.

## Skills and agents

Skills and agents live in `.claude/`.

## Issue tracker

Issues live in GitHub Issues (github.com/paulhondola/groundly), via the `gh` CLI. See [docs/agents/issue-tracker.md](docs/agents/issue-tracker.md).
