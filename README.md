# Groundly v2

Groundly is a local-first study app for indexing course materials, retrieving cited evidence and practising with questions.

This branch is the starting point for the rebuild. It contains the directory layout, design assets and benchmark inputs. There is no runnable v2 application yet.

## Workspace

| Path | Intended responsibility |
| --- | --- |
| `apps/server` | Core application, HTTP API, MCP and worker lifecycle |
| `apps/cli` | Launcher and terminal commands |
| `apps/web` | SvelteKit application and static assets |
| `services/rag` | Document extraction, indexing, retrieval and reranking |
| `packages/contracts` | Core-owned public and worker transport models |
| `packages/client` | Handwritten Python HTTP client |
| `tests` | Cross-package architecture, contract, integration and security tests |
| `bench` | Benchmark inputs retained for comparisons |
| `tooling` | Development and release tooling |

## Planning and migration

The v1 reference is commit `d4cc0fb`. The [existing specification](docs/groundly-spec.md), use cases and design history describe v1. Use them to identify behavior worth preserving. The v2 implementation phases are still being planned.

Inspect individual files with `git show d4cc0fb:path/to/file`. For example, `git show d4cc0fb:tests/agents/test_verifier.py` shows the grounding tests.
