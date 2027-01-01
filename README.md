# Groundly v2

Groundly is a local-first study app for indexing course materials, retrieving cited evidence and practising with questions.

Version 2 is a rebuild in progress. It isn't released, but it runs from this checkout: after `uv sync --locked`, `uv run groundly start` starts it and prints the page's address. The [architecture spec](docs/superpowers/specs/2026-12-09-v2-architecture-design.md) explains the design, and the [board](https://github.com/users/paulhondola/projects/6) shows what is built and what is left.

## Workspace

| Path | Intended responsibility |
| --- | --- |
| `apps/server` | Core application, HTTP API and worker lifecycle |
| `apps/cli` | Launcher and terminal commands |
| `apps/mcp` | Stdio relay to Core's `/mcp` |
| `apps/ui` | SvelteKit application and static assets |
| `services/rag` | Document extraction, indexing, retrieval and reranking |
| `services/bridge` | ACP v2 client that runs an agent for a page chore |
| `services/sandbox` | Confines that agent with the operating system's sandbox |
| `packages/contracts` | Core-owned public and worker transport models |
| `packages/client` | Handwritten Python HTTP client |
| `tests` | Cross-package architecture, contract, integration and security tests |
| `bench` | Benchmark inputs retained for comparisons |
| `tooling` | Development and release tooling |

## Agent runs

Agent runs from the page work with Claude Code on macOS and on Linux: Ubuntu 26.04, Debian 12 and 13, and Ubuntu 24.04 once its own bubblewrap profile is loaded, on x86-64 and arm64; not WSL. On Linux they also need a claude.ai sign-in and Node.js 22 or later. They work with Codex on macOS, with a ChatGPT sign-in kept in a file and the adapter version the page names. They are not available on Windows or WSL.

## Keeping files out of a course

Put a file of rules at `.groundly/ignore`, at the top of the folder you index. Its syntax is `.gitignore`'s, with paths relative to that folder, and the last rule that matches decides. This keeps every PDF under `old-exams` out of the course, except one:

```gitignore
old-exams/**/*.pdf
!old-exams/sample.pdf
```

Then run `uv run groundly index <course>`. A file the rules leave out is treated like a deleted one: the job that first leaves it out lists it as `ignored`, and search and page reads no longer return its text. A rule Groundly can't read fails the run, which names the file and line and changes nothing.

Ignoring a file doesn't remove the passages the topic map or the questions already cite. They stay visible there, and a bundle that holds the map or the questions carries them. With `index --copy`, write the rules in the original folder, because each copy replaces the copied ones.

Search results and the course list count the files that are **waiting**: the last run found them, but their current text isn't indexed, because they are new or changed, or the run stopped before reaching them. Search leaves them out until you run `uv run groundly index <course>` with their folder connected. Failed files, whose text couldn't be read, are counted separately. `uv run groundly indexes <course>` lists the course's indexes with these counts.

## Trying a second index

A course can hold more than one index side by side, one active at a time. Build a second one without changing which index answers searches:

```sh
uv run groundly index <course> --index fixed
```

Switch to it with `uv run groundly indexes use <course> fixed` (or from the course's Material tab on the page). Plain `uv run groundly index <course>` updates only the active index, so another index waits until you update it by name. Delete an inactive index with `uv run groundly indexes delete <course> fixed` — the topic map, questions and test history stay.

## Python development

Run these commands from the worktree root with uv. The workspace shares one lockfile and defaults to Python 3.14. Members support Python 3.11 through 3.14.

```sh
uv sync --locked
uv run --locked pytest
uv run --locked --all-packages lint-imports --no-cache
uv run --locked --all-packages pyrefly check
uv run --locked --all-packages ruff check src apps packages services tests
uv build --all-packages --no-sources
```

The root `groundly` package depends on the CLI, MCP relay, server, RAG service, ACP bridge and Sandbox service. `uv build` builds the root distribution. Use the all-packages build above to produce the companion wheels for a local installation. The shared `.venv` includes development tools. Use a separate environment for each runtime to check its declared dependencies.

```sh
UV_PROJECT_ENVIRONMENT=.venv-cli uv sync --locked --no-dev --package groundly-cli
UV_PROJECT_ENVIRONMENT=.venv-mcp uv sync --locked --no-dev --package groundly-mcp
UV_PROJECT_ENVIRONMENT=.venv-server uv sync --locked --no-dev --package groundly-server
UV_PROJECT_ENVIRONMENT=.venv-rag uv sync --locked --no-dev --package groundly-rag
UV_PROJECT_ENVIRONMENT=.venv-bridge uv sync --locked --no-dev --package groundly-bridge
UV_PROJECT_ENVIRONMENT=.venv-sandbox uv sync --locked --no-dev --package groundly-sandbox
```

Use `uv add --package <member> <dependency>` for runtime dependencies. The CLI uses the Python client. The CLI, MCP relay, client, server and the three services depend on the contracts package. The web app will use its own JavaScript toolchain.

## NVIDIA GPU on Linux

Embedding, reranking and page layout use an NVIDIA card without any setup. OCR stays on the CPU until you replace `onnxruntime` with its GPU package, at the version in `uv.lock`:

```sh
uv pip uninstall --python .venv/bin/python onnxruntime onnxruntime-gpu
uv pip install --python .venv/bin/python onnxruntime-gpu==1.32.0
ORT_DISABLE_TELEMETRY=1 .venv/bin/python -c "import onnxruntime; print(onnxruntime.get_available_providers())"
```

The last command must list `CUDAExecutionProvider`. That shows the right package is installed, not that the card works: if ONNX Runtime can't open the card, OCR runs on the CPU. Then start Groundly without letting uv put the CPU package back:

```sh
uv run --no-sync groundly start
```

Indexing a small test course peaked at 4.3 GiB of GPU memory on a Tesla T4, with no search running. A search at the same time also loads the reranker, about 1.1 GB more. Smaller cards haven't been tested. If the card fails while a page is being read, for example because its memory runs out, that file is reported as failed. Go back to the CPU package with `uv sync --locked` if that keeps happening.

Keep `--python`: without it, uv can change another environment, and OCR stays on the CPU without an error. `uv sync` puts the CPU package back, and so does `uv run` without `--no-sync`. Run the first three commands again after either. Pages that were already read on the CPU aren't read again.

Granite can also run on an NVIDIA GPU (through `transformers`), verified on a Colab Tesla T4 with generated pages (2.5 GiB peak GPU memory), but Granite isn't offered to students yet. `uv sync --locked --extra research` adds MinerU, a third engine for benchmarks that isn't offered to students, and its path on an NVIDIA GPU is untested.

## Planning and migration

The v2 architecture and phase specs are in `docs/superpowers/specs/2026-12-09-v2-*.md`, and [docs/v2/parity.md](docs/v2/parity.md) tracks every v1 capability. The v1 reference is commit `d4cc0fb`; its documents are kept in [docs/v1/](docs/v1/README.md).

Inspect individual files with `git show d4cc0fb:path/to/file`. For example, `git show d4cc0fb:tests/agents/test_verifier.py` shows the grounding tests.
