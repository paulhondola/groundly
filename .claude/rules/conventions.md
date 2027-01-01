# Conventions

Source of truth: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` (§5 groups 7–8).

## Docs

- The v2 specs are the source of truth; a decision change updates the architecture spec in the same commit. A card of a shared spec edits neither; a decision it has to change lands first, in a PR for the component's spec.
- "Done" for a phase is its spec's acceptance list, and for a card its own items in its component's spec. `docs/v1/` is reference only.

## Contracts and hosts

- Core owns the API: shared Pydantic DTOs in `packages/contracts`; workers implement Core-defined contracts and Core validates what they return.
- TypeScript types are generated from Core's OpenAPI and consumed with `openapi-fetch`; CI fails on drift.
- MCP tool descriptions are UX: lead with when to call the tool. The server's instructions state the norm once; never rank one tool above another server-wide. The tool surface is pinned by a test; changing it is deliberate.
- A subject's name is its ID (strict charset); its title is a label, never accepted in its place.
- CLI verbs are batch lifecycle only; `-y` skips a prompt. Long operations report per-item progress.

## Frontend

- SvelteKit + Svelte 5 static SPA, feature-organized; TanStack Query for server state, runes for client state; Tailwind + shadcn-svelte. The build is committed into the server package: no Node at install or test time.
- Add a specialized library only with the feature that needs it.
- The public website is a repository of its own, [groundly-web](https://github.com/paulhondola/groundly-web). This one only forwards its old address, from `.github/moved-site`.

## Observability, enforcement, tests

- OTel spans per Mediary operation and per MCP tool call, propagated to services, written to `traces.db` and pruned to 7 days; bounded attributes only, never course text, file names or paths. Of what an agent sends in a tool call, its span keeps only the agent's name, cleaned and cut, the tool's name when it exists, and the course when the call succeeded.
- Enforcement: import-linter layer contracts, pyrefly, ruff, isolated per-package installs, OpenAPI drift checks, web import rules with cycle detection.
- Risk-based tests: mandatory behavioral tests for verification, evidence, authorization, transactions, import/export and worker isolation. pytest with SQLite files and stub embedders; no service containers.
- A security control is tested by its effect where it is received, never by the value we meant to send. A fake records what it is sent.
- Agent runs are tested with a fake ACP agent; no test needs a real agent or a network. Tests that need a real sandbox run in the CI job of that platform.
- Page behavior is tested in `tests/browser` (from 6b): Playwright for Python on the committed build. Chromium runs all of `tests/browser` whenever a change can affect the page. The tests marked `critical` also run in the browsers that passed, on a PR that changes `apps/ui` or `tests/browser`, on `main` and before a publish. A fixed page bug gets a test there.

## Style

- Python ≥3.11, type hints on public functions, ruff line length 100.
- Comments and docstrings state intent and invariants, never history.
- User-facing failure messages name the specific cause.
