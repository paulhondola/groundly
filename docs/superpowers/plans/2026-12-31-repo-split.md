# Repo Split Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the thesis's material to the private `groundly-thesis` and the website to `groundly-web`, and leave forwarding pages at the old address.

**Architecture:** Three repositories that share no build. `groundly-web` gets the site at its root with its history, and publishes itself through GitHub Pages. `groundly` keeps publishing Pages too, but only a folder of static forwarding files.

**Tech Stack:** git-filter-repo (through `uvx`), SvelteKit with Vite+, pnpm 12.26.0, pytest with Playwright, GitHub Actions and Pages, `gh`.

**Spec:** [2026-12-31-repo-split-design.md](../specs/2026-12-31-repo-split-design.md)

## Global Constraints

- `groundly-thesis` is private. It holds no course file and nothing from a `progress.db`.
- Permanent address: `https://paulhondola.github.io/groundly-web/`. Domain: `https://groundly.study/`. Old address: `https://paulhondola.github.io/groundly/`.
- Everything is copied. Nothing in `groundly-archive`, `bench/results/` or `bench/reference/` is changed or deleted.
- Nothing is removed from `groundly` before the new site is live and the domain is connected or given up.
- The site looks and reads as today. Only its own address changes.
- The empty repositories `~/Developer/groundly-thesis` and `~/Developer/groundly-web` are used, both on `main`.
- Commits carry no Co-Authored-By line. In `groundly`, work on branches and let Paul merge.

## Review Focus

1. A returning visitor whose browser saved the old site: they reach the new one within two visits after the update (Task 5, browser test).
2. A visitor who saved the site at the permanent address before the domain was connected: they would be stuck, so nobody is sent there first (Task 4 comes before Task 5).
3. An old link with `?query` or `#section`: it keeps both (Task 5, browser test).
4. A browser without JavaScript at an old link: it is still forwarded (Task 5, browser test).
5. Private files in a public repository: checked before each first push (Tasks 2 and 3).

---

### Task 1: Record the decision (`groundly`, branch `docs/repo-split`)

**Files:** the spec, the Release spec and this plan, all already on the branch.

- [ ] **Step 1:** Push the branch and open a PR titled `docs: split the website and the thesis into their own repositories`, with `Closes #201` in its body. A documents-only PR gets no review.
- [ ] **Step 2:** Wait for CI, then ask Paul to merge.
- [ ] **Step 3:** After the merge, edit #114: remove `, and the decision where the thesis data lives (#201)` and `That decision, `, and add under Includes: `- The record, its data and its tables lie in the private groundly-thesis. The numbers the website shows also go into docs/v2/baseline.md.` It stays in Backlog, because #111 still blocks it. Set #201 to Done on the board.

### Task 2: `groundly-thesis`

**Files:** Create in `~/Developer/groundly-thesis`: `README.md`, `.gitignore`, `notes/`, `tables/`, `questions/`, `topic-maps/`, `results/`, `archive/`.

- [ ] **Step 1: Copy.**

```bash
T=~/Developer/groundly-thesis A=~/Developer/groundly-archive B=~/Developer/groundly/bench
mkdir -p $T/{notes,tables,questions,topic-maps,results,archive}
cp -p $A/thesis/*.md $T/notes/ && mv $T/notes/README.md $T/tables/README.md
cp -p $A/thesis/*.tex $T/tables/
cp -p $B/reference/questions/*.json $T/questions/
cp -p $B/reference/topic-maps/*.json $T/topic-maps/
rsync -a --exclude memray --exclude homes $B/results/ $T/results/
rsync -a --exclude thesis $A/ $T/archive/
```

`tables/README.md` is the archive's own README: it explains the tables and their provenance blocks. Fix its one link to `../notes/experiments.md`.

- [ ] **Step 2: Write `README.md`.** What each folder holds, as in the spec's table, and these rules: a result names the Groundly commit it was measured on; a changed question set is committed here before it is measured with; course files, `progress.db` and anything from one never go in. `.gitignore` holds `.DS_Store`, `*.pdf`, `*.db`, `*.db-*`, `homes/` and `memray/`, and ends with `!text/**/*.pdf`, so the thesis's own figures can be added.
- [ ] **Step 3: Check the copy.** For every copied file except `tables/README.md`, compare `shasum -a 256` with its original. Expected: no difference, and 135 files in `results/` (more if a benchmark has finished since; compare with a fresh count of the source).
- [ ] **Step 4: Check what must not be there.** After `git add -A`, run on the staged files: `git ls-files | grep -iE '\.pdf$|\.db|materials/'` and `git grep --cached -lE 'sk-[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|hf_[A-Za-z0-9]{20,}|PRIVATE KEY'`. Expected: both empty.
- [ ] **Step 5: Commit and push.**

```bash
git commit -m "Collect the thesis's notes, tables, question sets and results"
gh repo create paulhondola/groundly-thesis --private --source . --push
gh repo view paulhondola/groundly-thesis --json visibility --jq .visibility   # PRIVATE
```

### Task 3: `groundly-web`, published at the permanent address

**Files:**
- Create: `pyproject.toml`, `uv.lock`, `LICENSE`, `.github/workflows/site.yml`, `.github/workflows/links.yml`
- Modify: `package.json`, `vite.config.ts`, `.gitignore`, `README.md`, `src/lib/pages.ts`, `src/service-worker/{index,retire}.ts`, `static/{sitemap.xml,llms.txt}`, `docs/website.md`, `docs/design/swarm/README.md`, `tests/*.py`

**Interfaces:**
- Produces: the site at the permanent address with the pages `index.html`, `research.html` and `engineering.html`; saved copies named `groundly-web-<version>`.

- [ ] **Step 1: Move the history.** Tried on 31 December 2026 at `47f3f45c`: 146 commits, the same files as `main`, and nothing of v1's app. `91c4b763` is the commit that started v2; without the callback, v1's own `web/` comes along.

```bash
W=$(mktemp -d)/w; git clone --no-local --single-branch --no-tags -b main ~/Developer/groundly $W && cd $W
cut=$(git log -1 --format=%ct 91c4b763)
uvx git-filter-repo --force --path website/ --path web/ --path tests/website/ --path tests/web/ \
  --path docs/website.md --path docs/design/swarm/ --path docs/prototypes/website/ \
  --path-glob 'docs/superpowers/*/2026-12-2*-website-*.md' \
  --path-rename website/: --path-rename web/: --path-rename tests/website/:tests/ --path-rename tests/web/:tests/ \
  --commit-callback "
if int(commit.committer_date.split()[0]) <= $cut: commit.file_changes = []"
```

Update `~/Developer/groundly`'s `main` first, so the clone is current. Then check: `diff -r` of the site's files against `web/`, of `tests/` against `tests/web/`, and of the documents shows nothing, and `git log --all --name-only | grep -E 'openapi.json|schema.d.ts|test_app.py'` is empty. Pull the result into `~/Developer/groundly-web` with `git pull $W main`.

- [ ] **Step 2: Make the tests stand alone.** `pyproject.toml` has `[project]` name `groundly-web-tests`, version `0`, `requires-python = ">=3.11"`; `[tool.uv] package = false`; the dev group `playwright>=1.66`, `pytest>=8`, `pytest-asyncio>=0.23`, `pytest-xdist>=3.9`, `ruff>=0.5`; and from `groundly`, `asyncio_mode = "auto"`, `asyncio_default_fixture_loop_scope = "function"`, `testpaths = ["tests"]` and ruff's `line-length = 100`. Then `uv lock`. In `tests/`: `from tests.web.` becomes `from tests.`, `WEBSITE` becomes `Path(__file__).parents[1]`, and the two `recorded/` paths lose `"web"` and use `parents[1]`.
- [ ] **Step 3: Keep tools out of what isn't the site.** Add `docs/**`, `tests/**`, `.venv/**` and `.github/**` to both `ignorePatterns` in `vite.config.ts`. Add `.venv/`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/` and `.DS_Store` to `.gitignore`. Copy `LICENSE` from `groundly`.
- [ ] **Step 4: Check that the site is unchanged.** Before any address changes, run `pnpm install --frozen-lockfile && BASE_PATH=/groundly pnpm run build` here and in `groundly/web`. Expected: the same stylesheets. A difference means Tailwind now reads `docs/` or `tests/`; then add `@source not "../docs"; @source not "../tests";` to `src/app.css`. Commit: `Stand alone, outside the Groundly repository`.
- [ ] **Step 5: Change the address, tests first.** In the tests, set `SITE = "https://paulhondola.github.io/groundly-web/"`, the sub-folder prefix `/groundly-web` and the copy name `groundly-web-`. Run `pnpm run build:test && uv run --locked pytest -q -n 4 --dist worksteal`. Expected: `test_crawlers.py`, `test_saved_copy.py` and the sub-folder tests fail. Then change `SITE` in `pages.ts`, `OURS` in `index.ts`, the name in `retire.ts`, `build:test` in `package.json`, `sitemap.xml` and the three page links in `llms.txt`. Links to the `groundly` repository stay as they are.
- [ ] **Step 6: Run every check.** `pnpm run build:test`, `pnpm run lint`, `pnpm exec vp fmt --check`, `pnpm run check`, `pnpm run test`, `uv run --locked ruff check tests`, and the browser tests. Expected: all pass, with none skipped.
- [ ] **Step 7: Write `site.yml`.** Triggers: `pull_request`, a push to `main`, `workflow_dispatch`. The job `check` holds the steps of today's `web` job in `groundly`'s `ci.yml`, without the `web/` folder. The job `publish` needs `check` and runs only on `main`: `actions/configure-pages@v6` with the id `pages`, a build with `BASE_PATH: ${{ steps.pages.outputs.base_path }}`, `actions/upload-pages-artifact@v5` on `build`, and `actions/deploy-pages@v5` in the environment `github-pages`, with `pages: write` and `id-token: write`. Keep today's concurrency group, on `publish` alone.
- [ ] **Step 8: Write `links.yml`.** Every Monday and by hand, it checks that the documents AI agents are sent to still exist:

```yaml
- run: |
    set -o pipefail
    grep -oE 'https://raw\.githubusercontent\.com/[^)]+' static/llms.txt | xargs -n1 curl -fsS -o /dev/null
```

- [ ] **Step 9: Update the documents.** README: the commands run from the root, the paths lose `web/`, Publishing describes `site.yml`, and a new section "The address" holds the spec's order for giving up the domain and lists the files that name the address. `docs/website.md` and the swarm README link to `../src/…` and `../../../src/…`. Finished specs and plans stay as written. Commit steps 5 to 9 as `Publish at an address of its own`.
- [ ] **Step 10: Push and publish.** `git ls-files` must show only the site, its tests and its documents.

```bash
gh repo create paulhondola/groundly-web --public --source . --push --description "Groundly's website"
gh api -X POST repos/paulhondola/groundly-web/pages -f build_type=workflow
gh workflow run site.yml -R paulhondola/groundly-web
```

- [ ] **Step 11: Look at it.** From a fresh clone with no `groundly` beside it, repeat step 6. In a browser, open all three pages at the permanent address on desktop and phone widths: fonts, dots and links work and the console is clean. Run `links.yml` once by hand.

### Task 4: Connect `groundly.study`

**Interfaces:**
- Consumes: Task 3's site and its README section "The address".
- Produces: the site at `https://groundly.study/`, with the permanent address forwarding to it.

- [ ] **Step 1 (Paul): Verify the domain.** GitHub → Settings → Pages → Add a domain → `groundly.study`. At Spaceship, add the TXT record it shows (`_github-pages-challenge-paulhondola`), then press Verify. The record stays.
- [ ] **Step 2: Tell GitHub before the DNS.** `gh api -X PUT repos/paulhondola/groundly-web/pages -f cname=groundly.study`
- [ ] **Step 3 (Paul): Add the DNS records at Spaceship**, and remove its parking records:

| Type | Host | Value |
|---|---|---|
| A | `@` | `185.199.108.153`, `185.199.109.153`, `185.199.110.153`, `185.199.111.153` |
| AAAA | `@` | `2606:50c0:8000::153`, `2606:50c0:8001::153`, `2606:50c0:8002::153`, `2606:50c0:8003::153` |
| CNAME | `www` | `paulhondola.github.io` |

- [ ] **Step 4: Change the address in the site.** `SITE` in the tests first, then `pages.ts`, `sitemap.xml` and `llms.txt`, all to `https://groundly.study/`. The sub-folder build stays, because it proves the site can go back. Run Task 3's step 6, commit `Name groundly.study as the address`, and push.
- [ ] **Step 5: Require HTTPS**, once GitHub has the certificate, which can take a day: `gh api -X PUT repos/paulhondola/groundly-web/pages -F https_enforced=true`
- [ ] **Step 6: Check.** `https://groundly.study/`, `/research.html` and `/engineering.html` answer 200. `http://`, `www.` and the permanent address all end there: `curl -sIL https://paulhondola.github.io/groundly-web/research.html` finishes at `https://groundly.study/research.html`. Clear the site data of any browser that opened the permanent address during Task 3.

### Task 5: Forward the old address and remove the website (`groundly`, branch `chore/website-moved`)

**Files:**
- Create: `.github/moved-site/{index,research,engineering}.html`, `.github/moved-site/service-worker.js`, `tests/browser/test_moved_site.py`
- Delete: `web/`, `tests/web/`, `docs/website.md`, `docs/design/swarm/`, `docs/prototypes/website/`, the three `2026-12-2*-website-*` specs and their plans, `tests/architecture/test_website_documents.py`
- Modify: `.github/workflows/{ci,web}.yml`, `tooling/ci_jobs.py`, `tests/architecture/{test_ci_jobs,test_ci_table}.py`, `lefthook.yml`, `.servo/config.toml`, `AGENTS.md`, `.claude/rules/conventions.md`, the architecture spec, `docs/v2/architecture-map.md`

- [ ] **Step 1: Write the failing browser tests.** They serve a folder under `/groundly/` on loopback and answer the permanent address with `page.route`. `NEW = "https://paulhondola.github.io/groundly-web/"`.

```python
@pytest.mark.parametrize("page", ["", "index.html", "research.html", "engineering.html"])
async def test_an_old_link_arrives_at_its_page(page): ...
    # opens old + page + "?a=1#start"; the address becomes NEW + (page, or "" for index.html) + "?a=1#start"

async def test_an_old_link_works_without_javascript(): ...
    # java_script_enabled=False; research.html ends at NEW + "research.html"

async def test_a_browser_that_saved_the_old_site_is_forwarded(): ...
    # 1. serve a stand-in for the old site: its worker saves index.html in the cache "groundly-site-old"
    #    and answers from it; visit until it controls the page
    # 2. serve .github/moved-site at the same address, and visit
    # 3. wait until caches.keys() has no "groundly-site-old", but still has "groundly-web-x" and
    #    "another-site", which the test added
    # 4. the next visit ends at NEW
```

- [ ] **Step 2: Run them.** `uv run --locked pytest tests/browser/test_moved_site.py -q`. Expected: FAIL, because `.github/moved-site` doesn't exist.
- [ ] **Step 3: Write the forwarding files.** Each page has the title `Groundly has moved`, a canonical link to its new address, a script in the head that calls `location.replace` with the new address plus `location.search` and `location.hash`, `<meta http-equiv="refresh">` to the new address inside `<noscript>`, and a visible link. `service-worker.js` is plain JavaScript with the behavior of `web/src/service-worker/retire.ts`, and touches only names that start with `groundly-site-`.
- [ ] **Step 4: Run them again.** Expected: PASS.
- [ ] **Step 5: Publish only those files.** `web.yml` keeps its name and its deploy job. It triggers on `.github/moved-site/**` and itself, and its build job only checks out and uploads `.github/moved-site`.
- [ ] **Step 6: Change the CI table, tests first.** In `test_ci_jobs.py`: the `web/src/app.css` row becomes `([".github/moved-site/index.html"], {"quick", "browser"})`; the contracts row expects `every - {"factory"}`; the two other uses of `web/…` become `factory/src/run.ts` and `factory/x`. In `test_ci_table.py`, the made-up `tests/web/test_d.py` becomes `tests/cli/test_d.py`. Run both and see them fail. Then in `ci_jobs.py` remove the `web` row and add `.github/moved-site` to the paths of `browser`, and remove the `web` job from `ci.yml`.
- [ ] **Step 7: Delete the website and its mentions.** Delete the files listed above. Remove the `web` job from `lefthook.yml`, `"web/**"` from `ui_globs`, and the `web` row from `AGENTS.md`'s table. The conventions rule and the architecture spec's Frontend entry say instead: `The public website is a repository of its own, [groundly-web](https://github.com/paulhondola/groundly-web). This one only forwards its old address, from .github/moved-site.` In `architecture-map.md`, "on the website" links to that repository. The branch kind `web` stays, because Servo and the factory check it.
- [ ] **Step 8: Look for what is left.** `git grep -nE '(^|[^a-z/])web/|tests/web|docs/website|design/swarm'`. Expected: only finished specs, plans, retros, reviews, `docs/v1` and the v1 rows of `docs/v2/parity.md`.
- [ ] **Step 9: Run the checks.** `uv run --locked pytest tests/architecture tests/browser/test_moved_site.py -q`, `ruff check .`, `ruff format --check .`.
- [ ] **Step 10: Commit, push, open the PR, run `/review` once, and ask Paul to merge.** `.servo/config.toml`, `.claude/rules` and `.github` are protected paths, so the PR names them.
- [ ] **Step 11: After the merge, check the live site.** The three old addresses, with a `#section`, end at `groundly.study`. A browser that held the old copy is forwarded within two visits after its update. Then set both homepages: `gh repo edit paulhondola/groundly --homepage https://groundly.study/`, and the same for `groundly-web`.
