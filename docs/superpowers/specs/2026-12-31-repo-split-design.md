# Splitting the website and the thesis out of this repository

Status: approved on 2026-12-31.

Two new repositories under Paul's own account: `groundly-thesis` (private) and `groundly-web` (public). This one stays `groundly`.

## Why

The thesis experiments are about to start, and this repository already holds the app, the website, the delivery tooling and every spec. The thesis's evidence is also at risk: `groundly-archive/thesis` and `bench/results/` aren't in git, and no backup of them was found.

## Goals

- The thesis's notes, tables and results are in git and off this Mac.
- The website builds, tests and publishes with nothing from this repository.
- Old links to the site still arrive at the right page.
- The address printed in the thesis keeps working, whatever happens to a domain.

**Not included:** an organization, removing `factory/` (a card of its own), new experiments, and any change to how the site looks or reads.

**It fails even if it works when** course files or test history reach either repository, or a returning visitor stays on the old site.

## Approaches for the site's address

GitHub serves a project's site under its repository's name, so leaving this repository changes the address.

| | Trade-off |
|---|---|
| **A. Move, and forward the old address** (Paul's pick) | The new repository stands alone. This one keeps three small forwarding pages. A domain can be connected and given up again. |
| B. This repository keeps publishing the site | The address stays, but every website change needs a stored token or a manual step. |
| C. Only a custom domain | The best address, but the thesis's link would last only as long as Paul pays for it. |

## `groundly-thesis`

| Folder | Holds |
|---|---|
| `text/` | The thesis itself, once it starts |
| `notes/` | `experiments.md`, the MeMo research and the README from `groundly-archive/thesis` |
| `tables/` | The `tab-*` files |
| `questions/`, `topic-maps/` | The question sets and maps the benchmarks use, from `bench/reference/` |
| `results/` | `bench/results/` without `memray/` and every `homes/` (135 files, 9.7 MB) |
| `archive/` | The rest of `groundly-archive`: v1's reviews, specs and retired decisions, which aren't in git either (Claude's call) |

- Every new result names the Groundly commit it was measured on.
- The copy here is the versioned one. `bench/reference/` stays the benchmarks' working folder, so a changed or new set is committed here before it is measured with.
- Benchmark code stays in `groundly/bench`: it imports the RAG service's internals, and the change that adds an engine is itself evidence.
- Course files, the rendered pages in `bench/reference/accuracy`, saved homes and memory profiles stay on the Mac. They need a backup of their own, which this work doesn't provide.
- The files are copied. Nothing in `groundly-archive` or `bench/results/` is deleted.
- `thesis-results` (#114) writes its record, its tables and the scripts that make them here. The numbers the Research page shows also go into `docs/v2/baseline.md`, because a public page can't link to a private record.

## `groundly-web`

- It gets `web/` at its root and `tests/web` as `tests/`, with their history, including the time the folder was named `website/`. v1's app also used `web/`, and that history stays out.
- It gets the website's specs and plans, `docs/website.md`, `docs/design/swarm` and `docs/prototypes/website`.
- The browser tests stay in Python, with a small `pyproject.toml` and lockfile of their own.
- One workflow runs today's website checks on a pull request, and publishes from `main` after they pass.
- It is published at `https://paulhondola.github.io/groundly-web/`, which stays its permanent address and the one the thesis prints. GitHub forwards that address to a connected domain.
- Its saved copies get a name other than `groundly-site-`. Both addresses share one browser storage, so with the same name each site would delete the other's copy.
- The check that every document in `llms.txt` exists asks GitHub instead of the disk. It runs on a schedule and by hand, so that GitHub being down can't block a pull request.

## `groundly.study`

- Paul buys one year at Spaceship. The registry's cheapest renewal is about $30 a year, so whether to keep it is decided before December 2027.
- While it is connected, the pages name it as their address: `pages.ts`, `sitemap.xml`, `llms.txt` and the tests. The build takes its folder from GitHub, so it needs no change.
- **It is connected before anyone is sent to the new site.** A browser that saved the site at `github.io` can't update that copy once GitHub forwards the address, and would show the old site for good.
- For the same reason, giving it up has an order, which the README of `groundly-web` holds: publish the worker that removes the saved copy, wait at least a month, change the address back, disconnect the domain, and only then let it expire.
- The domain is verified on Paul's GitHub account, so nobody else can publish under it.

## What stays in `groundly`

- Three pages, for Study, Research and Engineering, that forward to the same page at the permanent address and carry a plain link.
- A `service-worker.js` that does what `retire.ts` does today: it removes the old saved copy, so a returning visitor is forwarded on a later visit.
- `web.yml`, cut down to publishing those files.
- `web/`, `tests/web`, the moved documents, `test_website_documents.py` and the `web` CI job are removed. `AGENTS.md`, the conventions rule, the architecture spec, `lefthook.yml`, `tooling/ci_jobs.py` and its tests, and `.servo/config.toml` are updated in the same pull request.

## Order

1. This decision goes into the [Release spec](2026-12-31-release-design.md#where-the-thesis-data-lives), which closes #201.
2. `groundly-thesis`: create it as private, copy, commit, push.
3. `groundly-web`: move the history, get its checks green, publish, and look at the live site.
4. Connect `groundly.study`. If Paul decides against it, this step is skipped.
5. `groundly`: one pull request that adds the forwarding and removes the website. Nothing is removed before steps 3 and 4 are done.

## Done when

1. `groundly-thesis` is private, and every copied file matches its original by checksum.
2. It holds no course file and nothing from a `progress.db`.
3. A fresh clone of `groundly-web` builds and passes its tests with no `groundly` checkout present.
4. All three pages load at `groundly.study` over HTTPS, and each address at `github.io`, the old and the new, arrives at its own page.
5. A browser that holds the old saved copy is forwarded within two visits after the copy is updated.
6. CI passes in `groundly`, and no file there still points into `web/`, apart from finished specs, plans and retros, and v1's records.
7. GitHub's homepage field on `groundly` shows `https://groundly.study/`.

## Left to the builder

The tool that moves the history, how the forwarding pages are written, and the names of the workflow's jobs.
