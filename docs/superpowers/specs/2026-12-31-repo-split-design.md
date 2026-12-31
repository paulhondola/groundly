# Splitting the website and the thesis out of this repository

Status: waiting for Paul's approval.

Two new repositories under Paul's own account: `groundly-thesis` (private) and `groundly-web` (public). This one stays `groundly`.

## Why

The thesis experiments are about to start, and this repository already holds the app, the website, the delivery tooling and every spec. The thesis's evidence is also at risk: `groundly-archive/thesis` and `bench/results/` aren't in git, and no backup of them was found.

## Goals

- The thesis's notes, tables and results are in git and off this Mac.
- The website builds, tests and publishes with nothing from this repository.
- Old links to the site still arrive at the right page.

**Not included:** an organization, buying a domain, removing `factory/` (a card of its own), new experiments, and any change to how the site looks or reads.

**It fails even if it works when** course files or test history reach either repository, or a returning visitor stays on the old site.

## Approaches for the site's address

GitHub serves a project's site under its repository's name, so leaving this repository changes the address.

| | Trade-off |
|---|---|
| **A. Move, and forward the old address** (Paul's pick) | The new repository stands alone. This one keeps three small forwarding pages. |
| B. This repository keeps publishing the site | The address stays, but every website change needs a stored token or a manual step. |
| C. Custom domain now | The best address, with a yearly cost. It can be added to A at any time, and Paul decides it later. |

## `groundly-thesis`

| Folder | Holds |
|---|---|
| `text/` | The thesis itself, once it starts |
| `notes/` | `experiments.md`, the MeMo research and the README from `groundly-archive/thesis` |
| `tables/` | The `tab-*` files |
| `results/` | The files directly in `bench/results/` (7.6 MB) |

- Every new result names the Groundly commit it was measured on.
- Benchmark code stays in `groundly/bench`: it imports the RAG service's internals, and the change that adds an engine is itself evidence.
- Course files, `bench/reference/`, saved indexes and homes, and memory profiles stay on the Mac. They need a backup of their own, which this work doesn't provide.
- The files are copied. Nothing in `groundly-archive` or `bench/results/` is deleted.
- `thesis-results` (#114) then writes its record here, and its card is changed to say so.

## `groundly-web`

- It gets `web/` at its root and `tests/web` as `tests/`, with their history, including the time the folder was named `website/`. v1's app also used `web/`, and that history stays out.
- It gets the website's specs and plans, `docs/website.md`, `docs/design/swarm` and `docs/prototypes/website`.
- The browser tests stay in Python, with a small `pyproject.toml` and lockfile of their own.
- One workflow runs today's website checks on a pull request, and publishes from `main` after they pass.
- The address becomes `https://paulhondola.github.io/groundly-web/`, in `pages.ts`, `sitemap.xml`, `llms.txt`, the build's base path and the tests.
- Its saved copies get a name other than `groundly-site-`. Both addresses share one browser storage, so with the same name each site would delete the other's copy.
- The check that every document in `llms.txt` exists asks GitHub instead of the disk. It runs on a schedule and by hand, so that GitHub being down can't block a pull request.

## What stays in `groundly`

- Three pages, for Study, Research and Engineering, that forward to the same page at the new address and carry a plain link.
- A `service-worker.js` that does what `retire.ts` does today: it removes the old saved copy, so a returning visitor is forwarded on a later visit.
- `web.yml`, cut down to publishing those files.
- `web/`, `tests/web`, the moved documents, `test_website_documents.py` and the `web` CI job are removed. `AGENTS.md`, the conventions rule, the architecture spec, `lefthook.yml`, `tooling/ci_jobs.py` and its tests, and `.servo/config.toml` are updated in the same pull request.

## Order

1. `groundly-thesis`: create it as private, copy, commit, push.
2. `groundly-web`: create it, move the history, get its checks green, publish, and look at the live site.
3. `groundly`: one pull request that adds the forwarding and removes the website. Nothing is removed before step 2 is live.

## Done when

1. `groundly-thesis` is private, and every copied file matches its original by checksum.
2. No file in it comes from `bench/reference/`, a course folder or `progress.db`.
3. A fresh clone of `groundly-web` builds and passes its tests with no `groundly` checkout present.
4. All three pages load at the new address, and each old address arrives at its own page.
5. A browser that holds the old saved copy is forwarded within two visits after the copy is updated.
6. CI passes in `groundly`, and no file there still points into `web/`, apart from finished specs, plans and retros, and v1's records.
7. GitHub's homepage field on `groundly` shows the new address.

## Left to the builder

The tool that moves the history, how the forwarding pages are written, and the names of the workflow's jobs.
