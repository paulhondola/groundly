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
| `services/rag` | Extraction, indexing, embeddings, retrieval, reranking |
| `services/bridge` | ACP bridge: agent profiles, binary checks, the permission seam, a run's events |
| `services/sandbox` | Sandbox: starts an agent confined, relays its stdio, ends its process tree |
| `packages/contracts` | Core-owned public and worker transport models |
| `packages/client` | Handwritten Python HTTP client |
| `tests` | Cross-package architecture, contract, integration and security tests |
| `bench` | Benchmark inputs |
| `tooling` | Development and release tooling (fixtures, the wheel, the clean install) |

Checks, from the repository root:

```sh
uv sync --locked
uv run --locked pytest  # the full suite: CI runs it on main, and on a PR every job the change can affect; agents don't
uv run --locked --all-packages lint-imports --no-cache
uv run --locked --all-packages pyrefly check
uv run --locked --all-packages ruff check src apps packages services tests
uv run --locked ruff format --check .
uv run --locked pytest tests/bridge -n 4 --dist worksteal  # so too tests/browser and tests/integration, one folder at a time; those two need docling in ~/.cache/groundly-tests first: run one of their tests without -n
uv run --locked pytest tests/packaging  # the wheel, its pins and the publish; CI also installs it on a clean Mac
GROUNDLY_TEST_BROWSER=firefox uv run --locked pytest -m critical  # the critical page tests, or webkit; CI runs both when the page changes
```

## Working rules

- Develop on phase branches and merge main phases directly into `main`. Commit finished, tested work.
- Servo merges a delivery's PR when Paul gave the Green Flag, CI is green and no blocker was waived. If an agent resolved a conflict with `main` or fixed something after the review, the correctness, requirements and testing reviewers must first read that and leave no blocker open. A conflict in a protected or forbidden file, one that a `pre_land` hook reported, or one resolved outside Servo's steps waits for Paul. The Green Flag is Paul's own: `servo greenflag` typed in a terminal, or Paul's answer to Servo's question about a component. Never type the terminal form for Paul: agents run only the `--component` forms, which put the question to Paul and record the answer, and `--chat` once Paul approved in chat. Servo also merges the small fixes that `[fixes]` in `.servo/config.toml` allows. Otherwise, as with a `--chat` approval or in a project thread, Paul merges, or answers Servo's question about the held PR and Servo merges that commit.
- A card builds what its main job needs. Work that breaks neither its main path, study data, citations, privacy nor security can wait in its `later` issue, and doesn't hold its PR.
- Run the tests a change affects: the ones the plan names, and those of any other module the change touched. CI runs the full suite on `main`, and on a PR every job the change can affect. A change to macOS-specific code also runs its macOS tests that aren't marked `slow`, because CI runs those only on Linux.
- A decision change updates the v2 architecture spec in the same commit. A card of a component with several cards edits neither its component's spec nor the architecture spec: if it has to change a decision, that lands first, in a PR for the component's spec. What the card learned goes into its plan and its PR.
- At PR completion run the [project review skill](.claude/skills/review/SKILL.md) once (`/review`). Dispatch all ten independent reviewers. If a built-in command takes precedence, ask the host to follow `.claude/skills/review/SKILL.md` and dispatch all ten. A planned Servo delivery runs the same ten roles as one of its steps, eight of them with Servo's general briefs, so it needs no `/review` as well. A small fix that `[fixes]` allows gets only four: correctness, requirements, security and testing. Skip per-task reviews. A PR that holds only a component's spec, files under `docs/superpowers/specs/` and `docs/v2/`, gets no review: Paul approves the spec in the `/servo-phase` session, and that yes covers the merge of that commit alone. Merge it with `--match-head-commit`, never with `--admin`, once CI passed on it and `git diff --no-renames --name-only origin/main...HEAD` lists only files in those two folders.
- New design or development starts in its own worktree and branch, from the current `origin/main`, before anything is written. Name the branch `<kind>/<what it does>`, such as `feat/model-choice`, with the kind `feat`, `fix`, `bug`, `docs`, `design`, `web`, `ci`, `test` or `chore`, and never a `claude/`, `paulhondola/` or `v2` prefix. Name a worktree you create after the feature. `/servo-phase` and `/servo-fast` set both up. In a project thread, that is the worktree the thread opened in, whose generated folder name stays: switch it to a properly named new branch first. Paul can ask in their own words: follow `/servo-phase` to plan, or `/servo-fast` for one to three tasks, and `/servo-deliver` to build what has a Green Flag.
- A live check starts its own Groundly, in a temporary home on a free port, and stops it afterwards. Put `GROUNDLY_HOME=<home> GROUNDLY_PORT=<port>` on every `groundly` command itself: an export is gone by the next command, and without them you reach Paul's own server and courses. After `start`, and again before `stop`, `groundly status` must show your port. If it doesn't, run no further `groundly` command and ask. The `groundly skill` commands ignore both, so give them a temporary `HOME` too. Never use Paul's own courses or progress, and never stop a server you didn't start.
- Never commit `docs/refactoring-draft.md`, `bench/results/`, `bench/reference/` or course material.

## Skills and agents

Groundly's own skills, `/review` and `/decision`, and the ten reviewers live in `.claude/`. Planning and delivery belong to Servo, a separate tool installed on Paul's computer: `/servo-phase`, `/servo-fast`, `/servo-deliver`, `/servo-review` and `/servo-retro`. Its settings for this repository are in `.servo/`, and its retrospectives in `docs/retros/`.

## Issue tracker

Issues live in GitHub Issues (github.com/paulhondola/groundly), via the `gh` CLI. See [docs/agents/issue-tracker.md](docs/agents/issue-tracker.md).
