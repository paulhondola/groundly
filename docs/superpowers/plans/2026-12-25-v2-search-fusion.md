# `search-fusion` — A second way to combine the rankings Implementation Plan

Run with `/deliver`.

**Goal:** A search can pick by name how its three rankings are combined, `--explain` shows what every method gives each passage, and the code that the second method took is on record.

**Architecture:** Both gates name their own search settings in each request. In RAG, channels hand over a score with each passage, and a fusion method is a pure function in one table. Every method gives a retrieval profile of the same name. A single search takes a profile name and reports the settings it used. Nothing outside RAG lists the names.

**Tech Stack:** Python ≥3.11 and <3.15, uv, FastAPI, Pydantic, Typer, SQLite with FTS5 and sqlite-vec, pytest. No new dependency.

**Spec:** [`search-fusion` design](../specs/2026-12-25-v2-search-fusion-design.md) · [Architecture](../specs/2026-12-09-v2-architecture-design.md)

**Card:** `search-fusion`, [#109](https://github.com/paulhondola/groundly/issues/109)

**Takes over:** [#139](https://github.com/paulhondola/groundly/issues/139), the missing test that `POST /search/batch` leaves out unindexed files

**Rule files changed:** `.claude/rules/grounding-and-privacy.md`

**Shared code:** `apps/server/src/groundly_server/hosts/api.py` `_STATUS` with `activity`; `search-fusion` lands second

**Paul's part:** nothing. No task runs the real Claude.

## Global Constraints

- Work from the repository root on this card's branch. Read `AGENTS.md`, its three rule files and the spec first. The rule file and the decisions in the architecture spec were already changed with the spec. No task edits the rules.
- Run Python only through `uv run --locked`. If `.venv` is missing, run `uv sync --locked --all-packages`.
- Never open, read or write `~/.groundly`, and never stop a Groundly server you did not start. Tests and checks use a temporary `GROUNDLY_HOME` and a free `GROUNDLY_PORT`.
- The course material is private. Leave its text, file names, queries and topic titles out of commits, notes and the spec. Counts, places, scores and times are fine. Never commit `bench/reference/` or `bench/results/`.
- **The order of the commits is a result of this card.** Tasks 2, 3 and 4 with 5 are the three supporting changes, Task 6 is the extension. Don't move work between them, and don't prepare anything for `score-sum` in Tasks 2 to 5 beyond what they say.
- The formula of `score-sum` in Task 6 is fixed. Nothing changes it after Task 7's script has run on real data.
- `rrf` keeps its exact arithmetic: `total = total + 1.0 / (60 + place)`, channels added in the order dense, sparse, BM25. Totals are never rounded or compared with a tolerance.
- No span, span name or trace attribute is added, and none carries a profile's or method's name.
- The MCP tools, their descriptions and results don't change, and neither does the page.
- Nothing from the spec's Later list: no `pm` comparison, no contribution of each channel in `--explain`.
- No index is rebuilt and no database schema changes.
- From Task 9 on, a commit that can change what Task 9 recorded, a review fix included, repeats these steps of it before the next review, with a new copy of the material:
  - `R/fusion/`, `R/channels.py`, `R/retrieval.py`, `R/profiles.py`: steps 2, 3 and 5.
  - `R/app.py`, `C/rag.py`, `S/infra/rag.py`, `S/modules/grounding/`, `S/modules/retrieval/`, the route `search` in `S/hosts/api.py`, `Client.search`: step 2.
  - `bench/topic_gate.py`, `bench/question_gate.py`, `bench/acceptance/gate_decisions.py`: step 2. If what they save changed, the base runs again too, with the changed scripts on Task 1's last commit in a temporary worktree.
  - `bench/retrieval/fusion.py`, or a helper it uses in `bench/retrieval/{run,comparison}.py`: step 3, and "Result" is written again.
  - A commit made because of `score-sum`, whatever file it changes, gets its row in the extension table in a commit of its own, which also says whether the claim still holds.
- A task that changes behavior an existing test pins changes that test in the same commit. The lists of such tests below come from reading the code: if another one fails because it builds a changed type or asserts the old shape, change it too, and say so in the task's note. A test that expects a refusal of a changed type gets the new required fields as well, though it stays green without them, so that it still fails for its own reason.
- Tests that compare a whole explanation leave `other_methods` out of the comparison, and tests of the refusal build its names from `METHODS`. So Task 6 changes no existing test.
- Each task ends green on its own tests, on the tests named in its run step, and on `uv run --locked --all-packages ruff check src apps packages services tests`, `uv run --locked ruff format --check` on the files it touched, `uv run --locked --all-packages pyrefly check` and `uv run --locked --all-packages lint-imports --no-cache`.
- An edit hook runs `ruff --fix` after each Python edit and removes imports that are not used yet: change the body first, add the import last.
- Tick "watch it fail" only after you ran the test and saw it fail for the stated reason. Run these commands with `--continue-on-collection-errors`, because one file that can't import what the task creates would stop all the others. For the tests in such a file, that ImportError is the stated reason.

## Review Focus

1. A question of only signs, such as `!!!`. BM25 finds nothing, and a search under every profile still answers (Task 4).
2. `--profile ""`. It is an unknown name, not the default (Tasks 4 and 5).
3. A profile that exists, on a course without an index. The answer stays "no usable index yet" (Task 4).
4. An explained search that finds nothing. It prints nothing and doesn't fail (Task 5).
5. A course where every passage of one channel has a broken score. The other channels still answer (Task 3).

## File map

`S/` is `apps/server/src/groundly_server/`, `R/` is `services/rag/src/groundly_rag/`, `C/` is `packages/contracts/src/groundly_contracts/`.

| Path | Holds |
| --- | --- |
| `S/modules/grounding/domain/{topics,questions}.py` | Each gate's channels, depth and fusion method, beside its pool |
| `C/rag.py`, `C/api.py` | The gate request's settings, the profile name, `SearchSettings`, `FusedPlace` |
| `R/channels.py` | Channels that hand over scores |
| `R/fusion/base.py`, `R/fusion/rrf.py`, `R/fusion/__init__.py` (new) | The interface and the shared order, RRF, the table `METHODS` |
| `R/fusion/score_sum.py` (new, Task 6) | The second method |
| `R/profiles.py` (new) | What a profile holds, the default, finding one by name |
| `R/retrieval.py`, `R/app.py` | Search with given settings, and the two routes |
| `S/infra/{rag,workers}.py`, `S/modules/retrieval/application.py`, `S/hosts/api.py` | The profile through Core, and its refusal |
| `packages/client/src/groundly_client/__init__.py`, `apps/cli/src/groundly_cli/app.py` | `--profile` and the second line of `--explain` |
| `bench/topic_gate.py`, `bench/question_gate.py`, `bench/acceptance/gate_decisions.py` (new) | Every single decision, and comparing two runs |
| `bench/retrieval/fusion.py` (new) | The comparison of the methods |
| `tests/rag/test_gate_settings.py`, `tests/rag/gate_answers.json`, `tests/rag/test_fusion.py`, `tests/bench/test_gate_decisions.py`, `tests/bench/test_fusion_comparison.py` (new) | See each task |

## Where each Must criterion is proven

| Criterion | Task | Criterion | Task |
| --- | --- | --- | --- |
| 1 | 2 | 8 | 4, 5, 9 |
| 2 | 1, 2, 4, 6 | 9 | 4, 6 |
| 3 | 1 | 10 | 6 |
| 4 | 1, 9 | 11 | 3, 4, 6 |
| 5 | 1, 5, 9 | 12 | 5 |
| 6 | 5 | 13 | 6, 9 |
| 7 | 4, 5 | 14 | 7, 9 |

---

### Task 1: Record what search and the gates do today

Everything here describes the code before the card. No file under `apps/`, `packages/` or `services/` changes.

**Files:**
- Create: `tests/rag/test_gate_settings.py`, `tests/rag/gate_answers.json`, `bench/acceptance/gate_decisions.py`, `tests/bench/test_gate_decisions.py`
- Modify: `bench/topic_gate.py`, `bench/question_gate.py`, `tests/cli/test_cli.py`

**Interfaces:**
- Produces: `GATES`, `fixed_rag(tmp_path)` and `gate_answers.json` in `tests/rag`; a top-level key `decisions` in both benchmarks' result files; `differences(base: dict, now: dict) -> list[str]` in `gate_decisions.py`; two result files in `bench/results/` that Task 9 compares with

- [ ] **Step 1: Build the fixed index in `tests/rag/test_gate_settings.py`.** 80 files of one passage, ordered differently by each channel, without ties. These values were tried: each channel, the depth, the method and a pool of 30 change its answers.

```python
N = 80
WORDS = (("quartz", 2), ("amber", 3), ("topaz", 7))
QUERIES = {  # text -> dense vector's angle, sparse weights
    "zephyr quartz amber topaz": (0.0, {1: 1.0}),
    "zephyr amber": (0.2537, {2: 1.0}),
    "quartz topaz": (0.6171, {1: 0.4, 2: 0.7}),
}

def _axis(angle): ...  # [cos(angle), sin(angle), 0, 0, ...] of EMBEDDING_DIM values

def _text(i):
    words = ["zephyr", *(w for w, n in WORDS if i % n == 0)]
    return " ".join(words + ["pad"] * (i * 29 % N * 4))

def _encoded(i):
    return _axis((i * 37 % N) * 0.01), {1: (N - i * 53 % N) / N, 2: (i * 31 % N + 1) / N}
```

  File `i` is `f"{i:02}.md"` of source `lec` with sha256 `"a" * 64`, stored through `IndexStore.replace_file` with `ChunkData(_text(i), None, 1, 5)`, in the index file of subject `s` under `tmp_path`. `fixed_rag(tmp_path)` returns an `httpx.AsyncClient` on `create_app(token="t", home=tmp_path, embedder=..., reranker=OverlapReranker(), extractor_argv=STUB)`, as `tests/rag/test_app.py` does. Its embedder answers from `QUERIES`.

- [ ] **Step 2: Record both gates' answers.** `GATES = {"topic": {"k": 12, "rerank": True}, "question": {"k": 20, "rerank": False}}`. For each, send `{"subject": "s", "queries": list(QUERIES), **GATES[gate]}` to `POST /search/batch`, and write `{gate: [[[handle, score], ...] per query]}` to `tests/rag/gate_answers.json` with a one-off command, not a function that stays. Never write this file again: it is the answer of the code before the card.

- [ ] **Step 3: Write two tests on it.** They pass at once, because they pin today's behavior.

```python
@pytest.mark.parametrize("gate", GATES)
async def test_a_gate_gets_the_recorded_answers(tmp_path, gate):
    # handles, order and scores are equal with ==: JSON keeps every bit of a float

@pytest.mark.parametrize("gate", GATES)
async def test_a_gate_search_leaves_out_the_files_it_names(tmp_path, gate):
    # without leave_out, the first query's hits are `best` files
    # with leave_out=best, no result holds one of them, and every result still holds k hits
```

  `best` is the set of all files in the first query's recorded answer. Send it as `[{"source": "lec", "relative_path": path}]`.

- [ ] **Step 4: Pin the CLI's output.** In `tests/cli/test_cli.py`, `test_search_without_explain_prints_what_it_always_did`: a fake client as in `test_search_explain_formats_absent_channels_and_optional_rerank` returns one hit with a heading, one without a heading that isn't available, `waiting=1` and `failed=0`. Assert the whole `r.output` as one string. `test_an_explained_search_prints_what_it_did` does the same with `--explain`, for the client that `test_search_explain_formats_absent_channels_and_optional_rerank` uses.

- [ ] **Step 5: Save every decision in both benchmarks.** Each result gets a key `decisions` that holds no time and no score.
  - `topic_gate.py`: for each course `"cold"` and `"warm"`, and for both foreign maps, `{"accepted": bool, "rejections": sorted([path, reason] ...)}`. Also `"searches"`: for the 50 queries of `DEFAULT_QUERIES` on `apd`, the handles in order for `client.search(..., k=8)`, once with `rerank=True` and once with `rerank=False`. Ask them after `_separate`, so that no timed step changes.
  - `question_gate.py`: for every call of `submit_questions`, in order and the repeated and timed ones included, `{"accepted": [index ...], "rejected": [[index, reason] ...]}`. After the pruned map is accepted, its passages from `Client.tree(subject)`: a list with one entry per topic, in the map's order and each topic before its subtopics, each holding `[relative_path, page, sha256(text)[:16]]` of its sources in order. No title is a key.
  - The printed output keeps its lines and gains none.

- [ ] **Step 6: Compare two runs.** `bench/acceptance/gate_decisions.py` runs as `uv run --locked python -m bench.acceptance.gate_decisions BASE NOW` on two result files of one benchmark. `differences` returns one line for each part of `decisions` that differs, named by keys and indexes only, never by a title or a file name. `main` also refuses a file whose `failures` isn't empty or that has no `decisions`, prints how many decisions were equal, and exits 1 on any difference. In `tests/bench/test_gate_decisions.py`, write first and watch fail: equal files give `[]`; one changed rejection reason, one missing course, one swapped passage and one swapped search handle each give exactly one line, and that line holds none of the titles or names in the data.

- [ ] **Step 7: Run the tests.** `uv run --locked pytest tests/rag/test_gate_settings.py tests/bench/test_gate_decisions.py tests/cli/test_cli.py -q`. Expected: all pass. Commit.

- [ ] **Step 8: Run both benchmarks on this commit.** `apps/`, `packages/` and `services/` must equal the plan's commit.
  1. If `bench/reference` isn't there, copy the material, never link it: `cp -Rc "$(git rev-parse --path-format=absolute --git-common-dir)/../bench/reference" bench/reference`. `git status` must not show it.
  2. Nothing else may use the GPU: `pgrep -fl "bench\.|_probe\.py|groundly index"` must be empty. If it isn't, wait, and return `blocked` after an hour. Don't stop a process you didn't start.
  3. `uv run --locked python -m bench.topic_gate`, then `uv run --locked python -m bench.question_gate`. Both exit 0. If only a time bound fails, run that one once more.
  4. Put the two result files' names, the commit they ran on, and the counts they print in the task's note and an empty commit's message (`git commit --allow-empty`). Tick the boxes in it.

---

### Task 2: Both gates send their settings

The first supporting change. RAG still has one method, and there is no table of methods yet.

**Files:**
- Modify: `C/rag.py` (`RagBatchSearchRequest`), `S/modules/grounding/domain/{topics,questions,__init__}.py`, `S/modules/grounding/application/{topics,questions}.py`, `R/retrieval.py` (`_candidates`, `search_many`), `R/app.py` (`_search_batch`)
- Test: `tests/rag/test_gate_settings.py`, `tests/server/test_submit_tree.py`, `tests/server/test_submit_questions.py`, `tests/contracts/test_dtos.py`; adjust `tests/rag/test_retrieval.py` and `tests/contracts/test_http_rag.py`

**Interfaces:**
- Produces: `RagBatchSearchRequest` with `channels: list[str]` (at least one), `depth: int` (at least 1), `fusion: str` and `rerank: bool`, all four without a default
- Produces: in `domain/topics.py` `CHANNELS, DEPTH, FUSION = ("dense", "sparse", "bm25"), 50, "rrf"`; in `domain/questions.py` `QUESTION_CHANNELS`, `QUESTION_DEPTH`, `QUESTION_FUSION` with the same values, written out again; all six exported by `domain/__init__.py`
- Produces: `search_many(store, embedder, reranker, queries, k, *, channels: Collection[str], depth: int, rerank: bool, encoded=None, leave_out=())`

- [ ] **Step 1: Write the failing tests.**

```python
# tests/contracts/test_dtos.py
@pytest.mark.parametrize("missing", ["channels", "depth", "fusion", "rerank"])
def test_a_gate_request_names_every_setting(missing): ...
    # with all four it is valid; without one, the only error has the type "missing" and names that field

# tests/server/test_submit_tree.py, through SubmitTreeHandler
assert (r.channels, r.depth, r.fusion, r.k, r.rerank) == (["dense", "sparse", "bm25"], 50, "rrf", 12, True)
# tests/server/test_submit_questions.py, through SubmitQuestionsHandler
assert (r.channels, r.depth, r.fusion, r.k, r.rerank) == (["dense", "sparse", "bm25"], 50, "rrf", 20, False)
```

  In `tests/rag/test_gate_settings.py`, `GATES` now takes its values from the gates' constants in Core, also `k`. `gate_answers.json` stays as it is. Add:

```python
async def test_each_setting_of_a_gate_request_counts(tmp_path, gate, change): ...
    # change is {"channels": ["bm25"]} or {"depth": 5}: the answer isn't the recorded one
async def test_the_order_of_the_channels_in_a_request_changes_nothing(tmp_path, gate): ...
    # channels reversed: exactly the recorded answer
async def test_an_unknown_channel_or_method_is_refused(tmp_path, change): ...
    # {"channels": ["dense", "nope"]} and {"fusion": "nope"}: 422, and the detail is a string
```

- [ ] **Step 2: Watch them fail.** `uv run --locked pytest tests/rag/test_gate_settings.py tests/server/test_submit_tree.py tests/server/test_submit_questions.py tests/contracts/test_dtos.py -q`. Expected: the new fields are refused as extra ones, or missing.

- [ ] **Step 3: Change the contract, the gates and RAG.**
  - `_candidates` takes the wanted channel names and the depth. It runs `[ch for ch in store.channels if ch.name in channels]`, so the index's order counts, never the request's.
  - `search_many` keeps exactly `k` fused passages, with and without reranking. `search` passes every channel of its store and `CHANNEL_K`, and keeps `max(RERANK_POOL, k)`.
  - `_search_batch` refuses before `_searching`, so before any model loads: `HTTPException(422, "unknown channel")` for a name that isn't in `CHANNELS` of `R/channels.py`, `HTTPException(422, "unknown fusion method")` unless it is `rrf`. Core needs no change for it: `HttpRag._fail` already turns it into `RagFailed`.

- [ ] **Step 4: Run and commit.** `uv run --locked pytest tests/rag/test_gate_settings.py tests/rag/test_retrieval.py tests/rag/test_app.py tests/server/test_submit_tree.py tests/server/test_submit_questions.py tests/contracts/test_dtos.py tests/contracts/test_http_rag.py tests/integration/test_topic_map.py tests/integration/test_questions.py -q`. Expected: all pass, `gate_answers.json` unchanged.

---

### Task 3: Channels hand over scores, and fusion becomes an interface

The second supporting change. Every search answers as before.

**Files:**
- Create: `R/fusion/__init__.py`, `R/fusion/base.py`, `R/fusion/rrf.py`, `tests/rag/test_fusion.py`
- Modify: `R/channels.py`, `R/retrieval.py`, `R/app.py` (`_search_batch`)
- Test: `tests/rag/test_fusion.py`, `tests/rag/test_retrieval.py`, `tests/rag/test_gate_settings.py`

**Interfaces:**
- Produces, in `base.py`: `Ranking = list[tuple[int, float]]` (passage ID and score, best first) and `FusionMethod`, a `Protocol` with `__call__(self, rankings: Sequence[Ranking]) -> Ranking`
- Produces, in `base.py`: `best_first(totals: dict[int, float], found_by: dict[int, int]) -> Ranking`, the shared order: higher total, then more channels, then the lower ID
- Produces: `RRF_K = 60` and `rrf(rankings: Sequence[Ranking]) -> Ranking` in `rrf.py`; `METHODS: dict[str, FusionMethod] = {"rrf": rrf}` in `fusion/__init__.py`
- Produces: `Channel.search(...) -> Ranking`; `search_many` gains the keyword `fusion: str`, without a default

- [ ] **Step 1: Write the failing tests.** Move the `rrf` tests of `test_retrieval.py` to `test_fusion.py`. They pass rankings with scores through a helper that gives falling scores to a list of IDs, and expect the same results as today. Add `test_rrf_reads_places_only`: other scores in the same order change nothing. In `test_retrieval.py`:

```python
def test_each_channel_hands_over_its_scores(tmp_path): ...
    # on _ranked_store: the IDs are those of today's SQL, and the scores never rise
    # dense == 1 - vec0's distance, sparse == the dot product, bm25 == -bm25(chunks_fts)

@pytest.mark.parametrize("broken", ["zeros", "tiny", "overflow"])
def test_a_passage_without_a_finite_score_is_left_out_of_its_channel(tmp_path, broken): ...
```

  The second one stores the broken passage first, so that it has ID 1, and nine sound ones after it. `zeros` is a vector of `0.0`, `tiny` is a vector of `1e-23`, `overflow` is the sparse weights `{1: 1.7e308, 2: 1.7e308}` with a query that weighs both tokens 1.0. It first reads the raw first row with the channel's own SQL and asserts that it is passage 1 with a distance of `None`, a distance of `-inf` or a sum of `inf`, so that the test can't pass on a harmless case. Then the channel returns the nine others, and a search through `search` and `search_many` returns hits. A last case gives every passage a vector of zeros: the dense channel returns `[]`, and the search still answers from the other two.

- [ ] **Step 2: Watch them fail.** `uv run --locked pytest tests/rag/test_fusion.py tests/rag/test_retrieval.py -q`. Expected: no module `groundly_rag.fusion`, and channels that return plain IDs.

- [ ] **Step 3: Implement.** Each channel selects its score beside the ID and keeps its `ORDER BY` and limit. One helper in `channels.py` drops the rows whose score is `None` or not finite. `retrieval.py` fuses with `METHODS[fusion]`, `search` with `"rrf"`. `_search_batch` now refuses a method that isn't in `METHODS`. The places in an explanation still count from 1 within what each channel returned.

- [ ] **Step 4: Run and commit.** `uv run --locked pytest tests/rag/test_fusion.py tests/rag/test_retrieval.py tests/rag/test_gate_settings.py tests/rag/test_app.py tests/rag/test_index_store.py tests/rag/test_transfer.py tests/integration/test_current_files.py -q`. Expected: all pass, `gate_answers.json` unchanged. Existing tests that compare a channel's IDs compare the IDs of its pairs, and stub channels return pairs.

---

### Task 4: Profiles in RAG, and what a search reports

The third supporting change, first half.

**Files:**
- Create: `R/profiles.py`
- Modify: `C/api.py`, `C/rag.py`, `R/retrieval.py` (`search`), `R/app.py` (`_search`), `S/infra/{workers,rag}.py`, `S/modules/retrieval/application.py` (`SearchHandler`, only so that it passes the new values on)
- Test: `tests/rag/test_app.py`, `tests/rag/test_retrieval.py`, `tests/rag/test_gate_settings.py`, `tests/contracts/test_http_rag.py`; adjust `tests/contracts/test_dtos.py`, `tests/server/test_handlers.py`, `tests/architecture/test_core_imports.py`, `tests/cli/test_cli.py` and `tests/client/test_client.py`

**Interfaces:**
- Produces, in `C/api.py`: `SearchSettings(profile: str, channels: list[str], depth: int, fusion: str, rerank_pool: int | None)`; `FusedPlace(score: float, rank: int)`, finite and from 1; `HitExplain.other_methods: dict[str, FusedPlace]`; `SearchResult.settings: SearchSettings`. None has a default
- Produces, in `C/rag.py`: `RagSearchRequest.profile: str | None = None`, `RagSearchResponse.settings: SearchSettings`, `RagHitExplain.other_methods: dict[str, FusedPlace]`, the last two without a default
- Produces, in `R/profiles.py`: `CHANNEL_K = 50` and `RERANK_POOL = 12` (moved from `retrieval.py`), `DEFAULT = "rrf"`, a frozen `Profile(name, channels: tuple[str, ...], depth, fusion, pool)`, `UnknownProfile(LookupError)`, and `find(name: str | None) -> Profile`. `find` builds the profile from `METHODS` at each call: any registered name with `("dense", "sparse", "bm25")`, 50, that method and 12
- Produces: `search(..., *, profile: Profile | None = None, ...)`, where `None` means `profiles.find(None)`
- Produces: `UnknownProfile(ValueError)` in `S/infra/workers.py`

`other_methods` holds every registered method except the one the search used. The used one stays in `fused_score` and `fused_rank`, and its name is `settings.fusion`, so nothing is sent twice.

- [ ] **Step 1: Write the failing tests.** Where a test needs a second method, it registers one with `monkeypatch.setitem(METHODS, "reversed", ...)`: RRF's list turned around, with rising totals replaced by `1 / place` so that they fall.

```python
# tests/rag/test_app.py
async def test_a_search_reports_its_settings(rag): ...
    # no profile, k=8: {"profile": "rrf", "channels": ["dense", "sparse", "bm25"], "depth": 50, "fusion": "rrf", "rerank_pool": 12}
    # k=20: rerank_pool 20; rerank=False: rerank_pool None
async def test_an_unknown_profile_is_refused_before_anything_else(...): ...
    # "nope" and "", with an index and without one: 422, detail == "unknown profile — use one of: " + ", ".join(METHODS)
    # own embedder and reranker with a recording ModelStore: ensured == []
async def test_a_known_profile_without_an_index_is_404(rag): ...
async def test_every_profile_answers_a_query_of_only_signs(rag): ...      # "!!!", for every name in METHODS
async def test_an_explained_search_can_find_nothing(rag): ...
    # every file in leave_out: 200, hits == [], and the settings are there

# tests/rag/test_retrieval.py
def test_explain_gives_every_method_its_place(tmp_path, monkeypatch): ...
    # with "reversed" registered, on _ranked_store, for every name in METHODS and k=8, rerank=False and rerank=True:
    # each hit's other_methods holds exactly the other names, and its place and total equal explain.fused_rank and
    # explain.fused_score of the same passage in a search with that profile, k=50 and rerank=False
    # at least one of these places is above 12, so a place counted after the cut to the pool fails

# tests/rag/test_gate_settings.py
async def test_a_gate_ignores_the_default_profile(tmp_path, monkeypatch, gate): ...
async def test_broken_passages_leave_every_search_answering(tmp_path, ...): ...
```

  `test_a_gate_ignores_the_default_profile` replaces `profiles.find` with one that returns `Profile("test", ("bm25",), 5, "reversed", 30)` for `None`. Both gates still get the recorded answers. As a check on the test itself, an ordinary search changes for at least one of the three queries when only one of the four values is swapped: channels, depth and method with `k=20, rerank=False`, the pool with `k=12, rerank=True`.

  `test_broken_passages_leave_every_search_answering` puts Task 3's three broken passages through the routes: `POST /search` with `explain` under every name in `METHODS`, and both gate requests, answer 200. In the explained searches `k` is large enough to return every passage, and the broken one has no place in its channel.

  In `tests/contracts/test_http_rag.py`: a 422 with a text for a request that names a profile raises `UnknownProfile` with that text; a 422 for one without a profile, or for `/search/batch`, stays `RagFailed`; a reply whose `settings.profile` isn't the requested one raises `RagFailed("the RAG service used another profile than requested")`; a reply without `settings` is refused.

- [ ] **Step 2: Watch them fail.** `uv run --locked pytest tests/rag/test_app.py tests/rag/test_retrieval.py tests/rag/test_gate_settings.py tests/contracts/test_http_rag.py -q`. Expected: the new fields and `groundly_rag.profiles` don't exist.

- [ ] **Step 3: Implement.**
  - `_search` finds the profile before it enters `_searching`, and reports settings built from it. The pool `max(profile.pool, k)` is worked out in one place for the search and the report.
  - `search` uses the profile's channels, depth, method and pool. Only with `explain` does it run the other methods, over the same lists and outside the snapshot. A place counts in the method's whole list, before the cut to the pool.
  - The batch route and its reply don't change.
  - `test_explain_reports_each_channel_rank_and_the_fused_rank` names its stub channels `a` and `b`, which no profile holds. Rename them to `dense` and `sparse`, in its assertions too.
  - `HitExplain`'s description becomes: "Per-hit ranking breakdown: 1-based channel ranks, the fused score and rank, what every other fusion method gives the passage, and the rerank score."
  - The CLI keeps its output in this task.

- [ ] **Step 4: Regenerate the API types.** `uv run --locked python -m tooling.export_openapi`, then `(cd apps/ui && pnpm install --frozen-lockfile && pnpm run gen:api && pnpm run check)`.

- [ ] **Step 5: Run and commit.** `uv run --locked pytest tests/rag/test_app.py tests/rag/test_retrieval.py tests/rag/test_fusion.py tests/rag/test_gate_settings.py tests/contracts/test_dtos.py tests/contracts/test_http_rag.py tests/server/test_handlers.py tests/client/test_client.py tests/cli/test_cli.py tests/architecture/test_core_imports.py tests/architecture/test_openapi_drift.py tests/integration/test_core_paths.py -q`. Expected: all pass.

---

### Task 5: Choosing a profile in the API and the CLI

The third supporting change, second half. One method is still registered.

**Files:**
- Modify: `S/modules/retrieval/application.py` (`Search`, `SearchHandler`), `S/hosts/api.py` (`search`, `_STATUS`), `packages/client/src/groundly_client/__init__.py` (`Client.search`), `apps/cli/src/groundly_cli/app.py` (`_format_explain`, `search`), `apps/ui/openapi.json`, `apps/ui/src/lib/api/schema.d.ts`
- Test: `tests/cli/test_cli.py`, `tests/client/test_client.py`, `tests/integration/test_core_paths.py`, `tests/integration/test_traces.py`

**Interfaces:**
- Consumes: Task 4's DTOs, `UnknownProfile` in `S/infra/workers.py`, `METHODS`
- Produces: `Search.profile: str | None = None`; the query parameter `profile`; `Client.search(..., *, explain=False, rerank=True, profile: str | None = None)`; the CLI option `--profile`

- [ ] **Step 1: Write the failing tests.**

```python
# tests/cli/test_cli.py
def test_a_method_registered_in_one_place_reaches_the_cli(inprocess, monkeypatch): ...
    # METHODS gets "reversed", nothing else changes. `search demo "page fault" --profile reversed --explain --no-rerank`
    # shows "reversed 1.0000 (#1)" under the first address, and a line that starts with "   other methods: rrf "
    # without --profile, the first line shows "rrf" and the one below it holds "reversed"
def test_search_names_the_profiles_that_exist(inprocess): ...
    # --profile nope, and --profile "": exit code 1, and the output holds the refusal's sentence
def test_an_explained_search_without_hits_prints_nothing(monkeypatch): ...
    # a fake client answers hits=[], explain=[], waiting=0, failed=0: exit code 0 and no output. It passes at once: it pins today's behavior

# the existing test with FakeSearchClient, with settings.fusion = "rrf"
assert "   dense #3   sparse #1   bm25 —   rrf 0.0489 (#1)   rerank 0.91" in lines
assert "   other methods: a 1.7400 (#1)   b 0.5000 (#4)" in lines   # for {"a": ..., "b": ...}
# with other_methods == {} no line starts with "   other methods"
# Task 1's whole output with --explain stays as it is for other_methods == {}. With two other methods it is
# the same text plus one line under each channel line
```

  - `tests/client/test_client.py`: `profile="x"` and `profile=""` are sent as `profile`, and without one the parameters are the same as today.
  - `tests/integration/test_core_paths.py`: `?profile=nope` answers 422 with the sentence as a text, on a course with an index. On a course that doesn't exist it stays 404. Without `profile`, `settings.profile` is `rrf`. `"profile"` isn't in the properties of the MCP tool `search`, and its result has no `settings`. Its hits equal those of a search without a profile.
  - `tests/integration/test_traces.py`, `test_a_profile_is_not_traced`: after an explained search with `profile=rrf` and one with `profile=nope` that answers 422, no column of the table `spans` holds `rrf` or `nope`. The refusal's type, `UnknownProfile`, may stand there, as every refusal's does.

- [ ] **Step 2: Watch them fail.** `uv run --locked pytest tests/cli/test_cli.py tests/client/test_client.py tests/integration/test_core_paths.py tests/integration/test_traces.py -q`. Expected: no option `--profile`, and no parameter `profile`, so nothing refuses `nope` yet, in the trace test either. What the tests say about a course that doesn't exist, a search without `profile` and the MCP tool holds already: it pins today's behavior.

- [ ] **Step 3: Implement.**
  - `_STATUS` gains `UnknownProfile: 422`. `Search` carries the profile to `RagSearchRequest`. The parameter has no pattern and no list of values, so that the refusal is always RAG's sentence.
  - `_format_explain` takes the used method's name from `result.settings.fusion`. The line below reads `   other methods: ` and then `<name> <total:.4f> (#<place>)` for each, separated by three spaces. Names come from the reply.
  - `--profile` helps with "Search with this retrieval profile". `--no-rerank` helps with "Return the fused order without cross-encoder reranking".

- [ ] **Step 4: Regenerate the API types** as in Task 4, step 4.

- [ ] **Step 5: Look for names outside RAG.** `grep -rnE "score-sum|\brrf\b|\bRRF\b" apps packages --include='*.py' --include='*.ts' --include='*.svelte' --include='*.json' --exclude-dir=node_modules` shows only the two gates' constants. The committed build in `S/static` doesn't count.

- [ ] **Step 6: Run and commit.** `uv run --locked pytest tests/cli/test_cli.py tests/client/test_client.py tests/integration/test_core_paths.py tests/integration/test_traces.py tests/server/test_handlers.py tests/architecture/test_openapi_drift.py -q`, and `GROUNDLY_PORT=<a free port> uv run --locked pytest tests/e2e/test_acceptance.py -k "test_8 or test_9" -q`, where `test_8` indexes the course that `test_9` searches. Expected: all pass. `git log --oneline origin/main..HEAD -- apps/server/src/groundly_server/hosts/mcp.py` prints nothing: the MCP tool and its description are untouched.

---

### Task 6: The second method

The extension. **One commit** holds `R/fusion/score_sum.py`, one import and one line in `R/fusion/__init__.py`, new tests, and this plan's ticked boxes. Nothing else. If a test shows that shared code has to change, stop: make that change in a commit of its own whose message starts with `fix(rag): score-sum needs`, and write `Extension claim: failed` and the reason in your note. That is a result, not a failure of the task.

**Files:**
- Create: `R/fusion/score_sum.py`
- Modify: `R/fusion/__init__.py`
- Test: `tests/rag/test_fusion.py`, `tests/rag/test_gate_settings.py`

**Interfaces:**
- Consumes: `Ranking` and `best_first` from `R/fusion/base.py`
- Produces: `score_sum(rankings: Sequence[Ranking]) -> Ranking`, registered as `"score-sum"` after `"rrf"`

- [ ] **Step 1: Write the failing tests.**

```python
def test_score_sum_adds_the_stretched_scores():
    dense = [(1, 0.875), (4, 0.59375), (5, 0.5)]   # 1.0, 0.25, 0.0
    sparse = [(2, 8.0), (4, 5.0), (5, 4.0)]        # 1.0, 0.25, 0.0
    bm25 = [(3, 12.0), (4, 3.0), (5, 2.0)]         # 1.0, 0.1, 0.0
    fused = score_sum([dense, sparse, bm25])
    assert [i for i, _ in fused] == [1, 2, 3, 4, 5]
    assert [s for _, s in fused] == pytest.approx([1.0, 1.0, 1.0, 0.6, 0.0])
    assert [i for i, _ in rrf([dense, sparse, bm25])] == [4, 5, 1, 2, 3]

@pytest.mark.parametrize(("rankings", "fused"), [
    ([[(3, 0.2)]], [(3, 1.0)]),                                              # a list of one
    ([[(4, 2.0), (3, 2.0)]], [(3, 1.0), (4, 1.0)]),                          # equal scores
    ([[], [(1, 5.0)]], [(1, 1.0)]),                                          # an empty list
    ([], []),
    ([[(7, 2.0), (8, 1.0)], [(8, 5.0), (7, 1.0)]], [(7, 1.0), (8, 1.0)]),    # equal totals: lower ID
    ([[(9, 3.0), (2, 1.0)], [(5, 4.0), (9, 2.0)]], [(9, 1.0), (5, 1.0), (2, 0.0)]),  # more channels first
])
def test_score_sum_at_its_edges(rankings, fused): ...
```

  In `tests/rag/test_gate_settings.py`: `test_an_ordinary_search_under_score_sum_orders_differently`: `POST /search` on the fixed index with `k=20, rerank=False` returns another order under `score-sum` than under `rrf`. And `test_the_refusal_names_both_methods`: the detail is exactly `unknown profile — use one of: rrf, score-sum`.

- [ ] **Step 2: Watch them fail.** `uv run --locked pytest tests/rag/test_fusion.py tests/rag/test_gate_settings.py -q`. Expected: no `score_sum`, and an unknown profile.

- [ ] **Step 3: Implement.** For each list, `(score - lowest) / (highest - lowest)`, or `1.0` for each when the highest equals the lowest. A passage's total is the sum over the lists that hold it. Order with `best_first`.

- [ ] **Step 4: Run and commit.** `uv run --locked pytest tests/rag/test_fusion.py tests/rag/test_gate_settings.py tests/rag/test_retrieval.py tests/rag/test_app.py tests/cli/test_cli.py tests/integration/test_core_paths.py -q`. Expected: all pass without a change to an existing test. The tests of Tasks 4 and 5 that go through `METHODS` now cover `score-sum` too. `git show --stat HEAD` lists only the files named above.

---

### Task 7: The script that compares the methods

**Files:**
- Create: `bench/retrieval/fusion.py`, `tests/bench/test_fusion_comparison.py`

**Interfaces:**
- Consumes: `query_ranks` from `bench/retrieval/comparison.py`; `metrics`, `validate_corpus`, `_pinned_models`, `_hardware_info`, `_temporary_groundly_home`, `_start_and_prepare`, `_stop_server`, `_groundly_executable`, `_percentile`, `DEFAULT_CORPUS`, `DEFAULT_QUERIES`, `RESULTS_DIR` from `bench/retrieval/run.py`; `_prepare_models` from `bench/topic_gate.py`; `SearchResult.settings` and `other_methods`
- Produces: `uv run --locked python -m bench.retrieval.fusion`, a result file in `bench/results/` and a table in Markdown on the screen
- Produces: `BASELINE = "rrf"`; `methods_of(result: SearchResult) -> list[str]`, the used method first; `reciprocal(labelled, hits) -> list[float]`, which reads all 50 places through `query_ranks(labelled, hits, k=50)`, whose own default is 8; `sign_test(better: int, worse: int) -> float`; `against(base: list[float], other: list[float]) -> dict`

- [ ] **Step 1: Write the failing tests.**

```python
def test_reciprocal_place_counts_the_first_page_within_one(): ...  # place 1, place 20, place 50, another file only, nothing: [1, 0.05, 0.02, 0, 0]
@pytest.mark.parametrize(("better", "worse", "p"), [(6, 0, 0.03125), (5, 0, 0.0625), (14, 4, 0.0309), (0, 6, 0.03125), (0, 0, 1.0)])
def test_sign_test_is_two_sided_and_ignores_equal_queries(better, worse, p): ...  # abs=1e-4
def test_against_reads_the_result_as_the_spec_says(): ...
    # 6 up, 44 equal: "better"; 6 down: "worse"; 5 up: "not distinguishable on 50 queries"
    # 14 small gains against 4 large losses, so that the mean falls: "mixed: more queries better, but a lower mean"
    # the same turned around: "mixed: more queries worse, but a higher mean"
    # the same input gives the same interval twice, and equal lists give 0.0 to 0.0
def test_methods_come_from_the_reply(): ...
```

- [ ] **Step 2: Watch them fail**, then write the pure functions. The interval is the 2.5th and 97.5th percentile of the mean difference over 10,000 resamples of the queries, from `random.Random(0)`. With `p >= 0.05` the verdict is "not distinguishable on 50 queries". Otherwise it is "better" or "worse" when the mean difference has the same sign, and one of the two "mixed" sentences of the test when it has the other.

- [ ] **Step 3: Write the run.**
  1. `validate_corpus(DEFAULT_CORPUS)`. In a temporary home with cloned models, start Groundly and index the corpus once as `apd`.
  2. An explained search without a profile gives the methods. Every further search names its method as the profile, and stops the run when `settings.fusion` is another one.
  3. For each method, the 50 queries without reranking and `k=50`, then with reranking and `k=12`. Of the first: `reciprocal`. Of the second: `metrics` at 8, `reciprocal` of the first 8 hits, and the handles of the 12 passages, which are the reranker's whole pool.
  4. For each method that isn't the baseline: `against`, and how many of the 12 passages it shares with the baseline, as the mean and the lowest.
  5. Times: without reranking and `--explain`, `k=8`, one round that isn't counted and then five, the methods taking turns at each query. The median for each method.
  6. The result file holds all of that, each method's reported settings, the commit and whether the checkout was clean, the corpus digest, the pinned models and the hardware. The table on the screen holds no query, file name or text.

- [ ] **Step 4: Run and commit.** `uv run --locked pytest tests/bench/test_fusion_comparison.py -q`. Expected: all pass. Don't run the script on the course yet: Task 9 does, on the finished code.

---

### Task 8: The documents say it is built

**Files:**
- Modify: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` (section 7), `docs/v2/architecture-map.md`, `docs/v2/full-doc.md`

- [ ] **Step 1: Architecture spec, section 7.** Take the row `5c` out of the table of remaining work. Add to "Merged from Phase 5", after `5b1`: `` [`search-fusion`](2026-12-25-v2-search-fusion-design.md) ``, "Choose how search combines its rankings", "Made fusion exchangeable with RRF as the default, added `score-sum` and retrieval profiles for a single search, gave `--explain` every method's place and total, and had both gates name their own search settings." No row in `docs/v2/parity.md` names this card, so that file doesn't change.
- [ ] **Step 2: `docs/v2/architecture-map.md`.** In the RAG diagram, the node `RRF[RRF]` becomes `FUS[Fusion method]`, with its edges. The row "Retrieval profiles" names `search-fusion` with a link instead of 5c, and gains "fusion methods `rrf` and `score-sum`, scores from each channel". The next row keeps "OCR extensions, experimental semantic chunker" for 5d and 5e. The sentence below the table lists fusion with the protocols that exist, and says that fusion methods are registered by name. The roadmap row `5c` gets the card's name and link.
- [ ] **Step 3: `docs/v2/full-doc.md`, section 6.** "named declarative profiles" becomes "named, built-in choices". The sentence on what can change without reprocessing names channels, depth, fusion method and rerank pool as the profile's, and result count and reranking as options of each search. "Verification has its own fixed retrieval profile" becomes "Each gate names its own fixed search settings", and the edge "Fixed verification profile" becomes "Fixed gate settings".
- [ ] **Step 4: Check and commit.** `uv run --locked pytest tests/architecture/test_parity_matrix.py -q` passes, and every link you added opens a file that exists.

---

### Task 9: Check it for real

No real Claude runs. Use the Mac that ran Task 1's benchmarks. If a check fails on something the spec decides, fix it with a test and repeat the check, also the ones the fix affects. The Global Constraints say which steps a fix repeats. Never change the formula of `score-sum` because of a measurement. Tick this task's boxes only in step 6: the comparison records whether the checkout was clean.

**Files:**
- Modify: `docs/superpowers/specs/2026-12-25-v2-search-fusion-design.md` (the table under "Proving the extension", and "Result")

- [ ] **Step 1: Prepare.** `git status` is clean. `bench/reference` is there, otherwise copy it as in Task 1, step 8. Task 1's two result files are in `bench/results/`. If they are gone, run both benchmarks again in a temporary worktree at Task 1's last commit, with its own copy of the material. Nothing else uses the GPU, checked as in Task 1.

- [ ] **Step 2: Both gates decide the same.** Run `bench.topic_gate` and `bench.question_gate` as in Task 1. Look for: both exit 0, and `bench.acceptance.gate_decisions` exits 0 for each pair of old and new files. That covers every topic, question, wrong citation and foreign map, the accepted maps' passages, and the 50 queries with and without reranking.

- [ ] **Step 3: Run the comparison.** `uv run --locked python -m bench.retrieval.fusion`, once. Write its figures under "Result" in the spec, whatever they are, in place of the comment:
  - a table with each method's mean on the main measure, exact page and page within one in the first 8 with reranking, the main measure in the first 8 with reranking, and median time
  - the difference with its interval, the queries better, worse and equal, the sign test, and the verdict in the script's words
  - how many of the 12 passages the methods share
  - that it covers `apd` only
  - the settings, the commit, the corpus digest, the model revisions and the hardware

- [ ] **Step 4: Use it from the command line.** In a temporary home on a free port, with the models cloned from `~/.cache/groundly-tests/models` to its `models/` (`cp -Rc`): start Groundly and look for these, in this order.
  1. Index `tests/fixtures/corpus` as `demo` without its `expected.json`, stop, and start again, so that no model is loaded.
  2. `groundly search demo "circular wait deadlock" --profile nope` prints `unknown profile — use one of: rrf, score-sum` and exits 1. `groundly status` shows no loaded model.
  3. The same search with `--explain` and without `--profile` shows `rrf` in the line under each address and `other methods: score-sum` below it.
  4. With `--profile score-sum --explain --no-rerank`, `score-sum` and `rrf` have changed places, and each hit's `score-sum` place equals its number in the list.
  5. Stop the server you started.

- [ ] **Step 5: Fill the table under "Proving the extension".** One row at a time, from `git show --numstat` of this branch's commits. "Base" is the commit before Task 2's first. Task 1 belongs to "Gate benchmark scripts" and Task 7 to "Comparison script", each with its tests. "Documents" holds Task 8's files, and names this spec without counting its lines, because this step changes it. These three rows don't decide the claim. Count generated files (`openapi.json`, `schema.d.ts`) apart in the same cell. The extension's row holds the file and the table's lines, "Its tests" the tests of the same commit. "Later fixes" says "none", or names each. Below the table, one sentence says whether the claim held, by the spec's own rule, and what the supporting changes were for.

- [ ] **Step 6: Commit.** The message says which commit each check ran on, what was run and what was seen. Copy the result files of steps 2 and 3 to `bench/results/` of the main checkout, where `index-presets` finds the decisions it compares with. They are never committed. Then remove `bench/reference` from this checkout: it is a copy.
