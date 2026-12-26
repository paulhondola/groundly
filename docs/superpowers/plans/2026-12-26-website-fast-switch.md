# Website Fast Switch Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A switch between the website's pages needs no network once the site is saved in the browser, and the phone on Study forms out of dots as it scrolls in.

**Architecture:** The phone's story gets one more object than steps, which `storyAt` already plays while a story scrolls in. A service worker saves the three pages and their files as one copy per build, answers from it first, and replaces it as a whole.

**Tech Stack:** SvelteKit 3 (`$app/manifest`, `$app/env`, `$app/service-worker`), TypeScript, Playwright for Python. No new dependency.

**Spec:** [2026-12-26-website-fast-switch-design.md](../specs/2026-12-26-website-fast-switch-design.md)

## Global Constraints

- Branch `website-fast-switch` from `main`, one PR. Merging publishes the site, so nobody merges without Paul's word.
- Every link still loads the whole page. No client-side routing.
- The dotted diagrams, the practice badge and the 1.3 s arrival don't change.
- Existing tests are not loosened, and `web/recorded/` does not change.
- The worker touches only caches whose name starts with `groundly-site-`: other sites share `paulhondola.github.io`.
- Comments state intent, never history.
- Before each commit, in `web/`: `pnpm run lint && pnpm exec vp fmt --check && pnpm run check && pnpm run test`. Browser tests need `pnpm run build:test` first.

## Review Focus

- A shared link with a query, such as `index.html?a=1#start`: opens from the copy (Task 2).
- An address that doesn't exist, with the worker in charge: still the not-found page (Task 2).
- The dev server: the worker does nothing there, or edits would stay hidden behind a saved copy (Task 2).
- A publish caught half-way, with a page from one build and files from another: the old copy stays (Task 3).
- Caches of another site on the same origin: untouched (Task 3).

---

### Task 1: The phone forms as it scrolls in

**Files:**
- Modify: `web/src/routes/+page.svelte` (`AWAY`)
- Test: `tests/web/test_study.py`

- [ ] **Step 1: Write the failing test**

```python
async def entering(page, seen):
    """The second story's picture, with that share of the window filled by the story."""
    await page.evaluate(
        """(seen) => {
          const { top } = [...document.querySelectorAll(".story")].at(-1).getBoundingClientRect();
          scrollTo({ top: scrollY + top - (1 - seen) * innerHeight, behavior: "instant" });
        }""",
        seen,
    )
    await page.wait_for_timeout(200)
    return await page.locator(STORY).last.evaluate(PICTURE)


@pytest.mark.parametrize("motion", ["no-preference", "reduce"])
async def test_the_phone_forms_as_it_scrolls_in(open_page, site, motion):
    page = await open_page(reduced_motion=motion)
    await page.goto(site + "index.html")
    if motion == "no-preference":
        await page.locator(".pause").first.click()  # the dots don't turn, so pictures compare
    before, halfway, formed, filled = [await entering(page, seen) for seen in (0.1, 0.5, 0.85, 1)]
    assert before != formed == filled
    assert (halfway in (before, formed)) == (motion == "reduce")
    assert await entering(page, 0.1) == before
```

- [ ] **Step 2: Run it to see it fail**

Run: `uv run --locked pytest tests/web/test_study.py -q -k phone_forms` (after `build:test`)
Expected: 2 failed on `before != formed`.

- [ ] **Step 3: Put the question mark first**

`const AWAY = [question, phoneLink, shareCopies];` `question` is already imported. Add a comment that the question mark, the last shape of the story above, becomes the phone on the way in.

- [ ] **Step 4: Rebuild and run `tests/web/test_study.py` and `tests/web/test_arrival.py`**

Expected: all pass.

- [ ] **Step 5: Commit** as `feat(web): form the phone out of the question mark`.

---

### Task 2: Pages open from a saved copy

**Files:**
- Create: `web/src/service-worker/index.ts`
- Create: `web/src/service-worker/tsconfig.json`, holding `{ "extends": "$app/tsconfig/service-worker" }`. The root one already excludes this folder.
- Modify: `web/package.json`: `check` also runs `tsc -p src/service-worker/tsconfig.json --noEmit`, because svelte-check skips the worker
- Modify: `tests/web/conftest.py`: `context_options.setdefault("service_workers", "block")` in `open_page`, so that existing tests keep testing the pages as served
- Modify: `web/README.md`: a row for the folder
- Test: `tests/web/test_saved_copy.py`

**Interfaces:**
- Consumes: `PAGES` from `#lib/pages.ts`. Its three `href`s are the pages to save, so `/swarm` is left out.
- Produces: the cache `"groundly-site-" + version`; in the test file, `IN_CHARGE` and the fixture `visitor`.

**Decisions**

- Every address is resolved against `self.location.href`, so nothing needs the base path.
- Files: `immutable` and `assets` from `$app/manifest`, without `share.png`, `llms.txt` and `sitemap.xml`.
- Install: `cache.addAll` with `new Request(url, { cache: "reload" })`, which skips the browser's 10-minute cache, then `skipWaiting()`. Activate: `clients.claim()`.
- Fetch: only `GET` from its own origin. The site's root, with any query, is `index.html`. Look only in this build's cache, with `ignoreSearch`, then ask the network.
- Add the three listeners only when `dev` from `$app/env` is false. The dev server registers the worker too.

- [ ] **Step 1: Write the failing tests**

```python
"""After the first visit, the pages open from the copy the browser keeps."""

# Waits until the worker answers for the page, and returns the names of its copies.
IN_CHARGE = """async () => {
  for (const start = Date.now(); !navigator.serviceWorker.controller; ) {
    if (Date.now() - start > 10_000) throw new Error("no worker took charge");
    await new Promise((next) => setTimeout(next, 20));
  }
  return caches.keys();
}"""


@pytest.fixture
async def visitor(open_page):
    return await open_page(service_workers="allow")


@pytest.mark.parametrize("folder, prefix", [("build", ""), ("build-sub", "/groundly")])
async def test_every_page_opens_without_a_server(visitor, folder, prefix):
    with serve(WEBSITE / folder, prefix) as home:
        await visitor.goto(home)
        assert len(await visitor.evaluate(IN_CHARGE)) == 1
    for address, title in {
        "": "Groundly",
        "index.html": "Groundly",
        "index.html?a=1#start": "Groundly",
        "?a=1": "Groundly",
        "research.html": "Groundly research",
        "engineering.html": "Groundly engineering",
    }.items():
        await visitor.goto(home + address)
        await expect(visitor).to_have_title(title)
        await visitor.wait_for_function(DRAWN, arg=await visitor.query_selector(".story canvas"))
```

Two more in the same file:

- `test_an_unknown_address_is_still_not_found`: on `site`, once in charge, `goto(site + "nothing.html")` answers 404 and its `h1` reads "Page not found". Clear `problems` at the end, since the 404 is expected.
- `test_the_dots_still_carry_over`: `RECORDER`, `follow`, `last`, `apart` and `ARRIVED` come from `tests.web.test_arrival`. Once in charge and `ARRIVED` ms later, `apart(await follow(visitor, "Research"), await last(visitor)) < 1`.

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --locked pytest tests/web/test_saved_copy.py -q`
Expected: failures with "no worker took charge".

- [ ] **Step 3: Write the worker** as decided above.

- [ ] **Step 4: Rebuild and run all of `tests/web`**

Expected: all pass, with no existing test changed.

- [ ] **Step 5: Check the dev server**

Run `pnpm run dev`, open Study, edit a word in `+page.svelte`, and reload. Expected: the new word shows, and `caches.keys()` is empty. Undo the edit.

- [ ] **Step 6: Commit** as `feat(web): open the pages from a copy the browser keeps`.

---

### Task 3: A new build replaces the copy, and the copy can be retired

**Files:**
- Modify: `web/src/service-worker/index.ts`
- Create: `web/retire-worker.js`
- Modify: `web/README.md`, under Publishing
- Test: `tests/web/test_saved_copy.py`

**Interfaces:**
- Consumes: `IN_CHARGE` and `visitor` from Task 2.

**Decisions**

- After `addAll`, install reads each saved page and throws if it names a `_app/immutable/...` file that isn't in this build. The browser then drops the new worker and tries again on a later visit.
- Activate deletes every other cache that starts with `groundly-site-` except the newest, before `clients.claim()`. (The review changed this: a page still loading needs the files of the build before.)
- `retire-worker.js` is a whole worker without a fetch listener. On install it calls `skipWaiting()`. On activate it deletes the `groundly-site-` caches and calls `registration.unregister()`.
- README: after a publish, a returning visitor's first page can be the old one. To retire the worker, publish the contents of `retire-worker.js` in place of `src/service-worker/index.ts`.

- [ ] **Step 1: Write the failing tests**

They publish into a copy of the build, on one server, so that the address stays the same:

```python
@pytest.fixture
def published(tmp_path):
    """A copy of the site, its address, and a way to publish a build of it called name."""
    folder = tmp_path / "site"
    shutil.copytree(WEBSITE / "build", folder)
    version = json.loads((folder / "_app/version.json").read_text())["version"]
    page, worker = folder / "index.html", folder / "service-worker.js"
    html, script = page.read_text(encoding="utf-8"), worker.read_text(encoding="utf-8")

    def publish(name, page_from=None):
        page.write_text(
            (page_from or (lambda text: text))(html).replace("Pick up where", name), encoding="utf-8"
        )
        worker.write_text(script.replace(version, name), encoding="utf-8")

    with serve(folder) as home:
        yield SimpleNamespace(home=home, worker=worker, publish=publish)


async def test_a_new_build_replaces_the_copy(visitor, published):
    await visitor.goto(published.home)
    [old] = await visitor.evaluate(IN_CHARGE)
    await visitor.evaluate("caches.open('another-site')")
    published.publish("second")
    await visitor.goto(published.home)  # may still be the old one, and fetches the new one
    await visitor.wait_for_function(
        """async (old) => {
          const names = await caches.keys();
          return names.includes("groundly-site-second") && !names.includes(old);
        }""",
        arg=old,
    )
    await visitor.goto(published.home)
    await expect(visitor.locator("h1")).to_contain_text("second")
    assert set(await visitor.evaluate("caches.keys()")) == {"another-site", "groundly-site-second"}
```

Two more:

- `test_a_page_from_another_build_changes_nothing`: publish `"mixed"` with a `page_from` that renames one `nodes/2.<hash>.js` to `nodes/2.other.js`. Then `goto`, and wait until `registration.installing` is empty after `registration.update()` settles or rejects. The next `goto` still shows "Pick up where", and the old copy is still in `caches.keys()`.
- `test_the_copy_can_be_retired`: write `web/retire-worker.js` over `published.worker` and `goto`. Wait until `caches.keys()` is empty, then publish `"third"` into the page only. The next `goto` shows "third", from the network.

`wait_for_function` with an async function: if Playwright takes the promise itself as true, poll with `evaluate` instead.

- [ ] **Step 2: Run them to see them fail.** Expected: the old copy stays, the mixed build is accepted, and `retire-worker.js` is missing.

- [ ] **Step 3: Write the guard, the clean-up and `retire-worker.js`.**

- [ ] **Step 4: Rebuild and run all of `tests/web`.** Expected: all pass.

- [ ] **Step 5: Commit** as `feat(web): replace the saved copy with each build`.

---

## Before the PR, and after publishing

- [ ] Watch a slow scroll into the phone, and page switches, at 1440 and 375 px in Chromium and WebKit.
- [ ] Open the PR and run `/review` once. Paul merges.
- [ ] After publishing, measure click to first text on the live site in both browsers, 10 switches each, before and after the copy is saved. Report the medians to Paul against the 0.2 s goal.
