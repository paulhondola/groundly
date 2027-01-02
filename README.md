# Groundly v2

Groundly is a local-first study app for indexing course materials, retrieving cited evidence and practising with questions.

## Install

You need a Mac with Apple Silicon, macOS 14 or later, and [uv](https://docs.astral.sh/uv/getting-started/installation/) 0.12 or later. To update uv, run `uv self update` if you used its standalone installer, or `brew upgrade uv` if you used Homebrew.

```sh
uv tool install --python 3.14 groundly==2.0.0rc1
```

This installs a release candidate of version 2. Without the version, uv installs 1.9, the older Groundly.

## First course

```sh
groundly start
groundly index <course> <folder>
```

`start` prints the address of the page: open it in your browser. The first index or search downloads the models, which take 2.6 GB. To download them ahead of time, run `groundly models install`. When you are done, `groundly stop` ends Groundly.

## Connect an agent

```sh
groundly skill install
```

It installs Groundly's skills and prints how to connect each agent.

## Supported systems

| System | State |
| --- | --- |
| Mac with Apple Silicon, macOS 14 or later | Supported |
| Linux | Not supported yet. Parts are built and tested there. Agent runs from the page work with Claude Code only, on Ubuntu 26.04, Debian 12 and 13, and Ubuntu 24.04 once its bubblewrap profile is loaded |
| WSL | Not supported yet. No agent runs from the page |
| Windows | Not supported yet. Parts are tested there. No agent runs from the page, and reading a file can hang until its time limit ([#142](https://github.com/paulhondola/groundly/issues/142)) |
| Mac with an Intel processor | Can't be installed: PyTorch has no package for it at the version Groundly uses |

The page is tested in Chromium, Firefox and WebKit.

## Agent runs

Agent runs from the page work with Claude Code on macOS and on Linux: Ubuntu 26.04, Debian 12 and 13, and Ubuntu 24.04 once its own bubblewrap profile is loaded, on x86-64 and arm64; not WSL. On Linux they also need a claude.ai sign-in and Node.js 22 or later. They work with Codex on macOS, with a ChatGPT sign-in kept in a file and the adapter version the page names. They are not available on Windows or WSL.

## Keeping files out of a course

Put a file of rules at `.groundly/ignore`, at the top of the folder you index. Its syntax is `.gitignore`'s, with paths relative to that folder, and the last rule that matches decides. This keeps every PDF under `old-exams` out of the course, except one:

```gitignore
old-exams/**/*.pdf
!old-exams/sample.pdf
```

Then run `groundly index <course>`. A file the rules leave out is treated like a deleted one: the job that first leaves it out lists it as `ignored`, and search and page reads no longer return its text. A rule Groundly can't read fails the run, which names the file and line and changes nothing.

Ignoring a file doesn't remove the passages the topic map or the questions already cite. They stay visible there, and a bundle that holds the map or the questions carries them. With `index --copy`, write the rules in the original folder, because each copy replaces the copied ones.

Search results and the course list count the files that are **waiting**: the last run found them, but their current text isn't indexed, because they are new or changed, or the run stopped before reaching them. Search leaves them out until you run `groundly index <course>` with their folder connected. Failed files, whose text couldn't be read, are counted separately. `groundly indexes <course>` lists the course's indexes with these counts.

## Trying a second index

A course can hold more than one index side by side, one active at a time. Build a second one without changing which index answers searches:

```sh
groundly index <course> --index fixed
```

Switch to it with `groundly indexes use <course> fixed` (or from the course's Material tab on the page). Plain `groundly index <course>` updates only the active index, so another index waits until you update it by name. Delete an inactive index with `groundly indexes delete <course> fixed` — the topic map, questions and test history stay.

### MinerU (experimental)

MinerU is another way to read PDFs and images. It needs a Groundly release newer than 2.0.0rc1, installed with its `research` extra. Put that version in place of `<version>`, install MinerU's model, then build an index with it:

```sh
uv tool install --python 3.14 "groundly[research]==<version>"
groundly models install mineru
groundly index <course> --index mineru
```

It takes much longer than the standard index and misses checks that the standard index passes. `groundly index --help` says what it costs.

## Development

- [Development notes](docs/development.md)
- [Architecture spec](docs/superpowers/specs/2026-12-09-v2-architecture-design.md)
- [Board](https://github.com/users/paulhondola/projects/6): what is built and what is left
