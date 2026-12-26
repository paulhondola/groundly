# Groundly v2 `search-fusion` — A second way to combine the rankings

**Design approved · 25 December 2026** · [Card](https://github.com/paulhondola/groundly/issues/109) · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 5 overview](2026-12-14-v2-phase-5-extension-proofs-design.md) · [Phase 3](2026-12-11-v2-phase-3-hybrid-retrieval-design.md) · [Phase 5b1](2026-12-22-v2-phase-5b1-current-files-design.md)

## Intent and scope

A search asks three channels for their best 50 passages: by meaning (dense), by learned word weights (sparse) and by plain words (BM25). Fusion merges the three lists into one, and the reranker reorders the top of it. Today there is one way to fuse, RRF, and it is written into the search code.

This card makes fusion a part that can be exchanged, adds a second method, and records how much code that took. The record is the thesis result. A search can then pick a method by name, and `--explain` shows how each method ranked the same passages.

| In this card | Not in this card |
| --- | --- |
| Both gates send their own search settings | New cutoffs, limits or profiles for the gates |
| Named retrieval profiles, `rrf` and `score-sum`, chosen per search in the CLI and the API | Choosing one on the page, or for agents |
| `--explain` with every method's place and score | A second reranker, embedder or channel |
| A comparison on the 50 `apd` queries | Tuning a method on them |
| The evidence of what the second method touched | One record of all thesis measurements: `thesis-results` |

No index is rebuilt, no database changes, and the page looks the same.

## What was checked first

On an Apple M1 Pro with 16 GB, on 25 December, with the real models and `apd` indexed twice from scratch (200 files, 2,186 passages). The page labels of the 50 queries weren't read, so nothing here says which method is better.

| Doubt | Result | Consequence |
| --- | --- | --- |
| Do the two methods pick different passages? | Yes. Of the 12 passages that go to the reranker they share 9.8 on average and never fewer than 7. For 6 of 50 queries all 12 are the same. Passages found by one channel only fill 34 of the 600 places under `score-sum` and none under `rrf`. | The second method is a real alternative. |
| Can a channel hand over its scores without changing its order or its speed? | Yes. Every list was the same, with and without files left out, and every score was finite. The medians moved by at most 0.03 ms in two rounds: dense 5 ms, sparse 0.5 ms, BM25 1.2 ms. `score-sum` itself takes less than 0.1 ms. | Scores come from the queries the channels already run. |
| Does a gate's search give the same answer twice? | Yes. For 80 topics and 70 questions, handles and scores were identical in a second round and in the second index. | "Unchanged" needs no tolerance. |
| What does a broken vector do? | In a small table, a vector of zeros had no distance, and came first or not at all depending on its row. A vector of very small numbers came first with a distance of minus infinity. A sum of very large sparse weights is infinite. | A passage without a finite score is left out of that channel. |

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Second method | The sum of each channel's scores, stretched to 0–1 per query, with equal weights. It has nothing to tune, and [Weaviate](https://github.com/weaviate/weaviate/blob/main/usecases/traverser/hybrid/hybrid_fusion.go) and [Elasticsearch](https://github.com/elastic/elasticsearch/blob/main/x-pack/plugin/rank-rrf/src/main/java/org/elasticsearch/xpack/rank/linear/MinMaxScoreNormalizer.java) ship the same stretching. It needs the channels' scores, so it tests the harder half of the interface. | CombMNZ, which multiplies that sum by the number of channels that found the passage: it rewards agreement twice, and two of the three channels both match words. Weighted RRF: the same method with weights that can't be tuned honestly on 50 queries that also judge it. |
| Fixing the method | Before any quality run. The formula here isn't changed after the comparison, whatever it shows. | Trying several and reporting the best: the 50 queries would choose the method and judge it. |
| Who defines a profile | RAG, as built-in names. | Editable profiles: validation, a settings format and rules for edits, for a choice only the benchmarks need. |
| What a profile holds | Channels, depth, fusion method and rerank pool. | Reranking, result count and filters too, as the Phase 5 overview had it: the first two are already options of each search, and the filter is a rule from 5b1 that no profile may switch off. |
| Where one is chosen | Per search, in the CLI and the API. | One setting for the whole server: agents would search with one method while the question gate checks with another, and could see more good questions refused (expected, not measured). |
| How the gates stay fixed | Each request carries its settings, and none has a default. | A profile name for the gates inside RAG: a change there would move a gate without a line changing in Core. |

## Profiles and methods

A **fusion method** takes the channels' lists, each a list of passages with scores from best to worst, and returns one ranked list with a score per passage. Methods are registered by name in one table in RAG.

A **retrieval profile** is what a search uses besides the query: the channels, how many passages each returns (the depth), the fusion method, and how many fused passages the reranker reads at least (the pool). Every registered method gives one profile of the same name, with all three channels, depth 50 and pool 12. Registering a method is therefore all it takes to make its profile. RAG's default is `rrf`.

| | `rrf` | `score-sum` |
| --- | --- | --- |
| A passage gets | 1 / (60 + its place) from each channel that returned it | (score − lowest) / (highest − lowest) from each channel that returned it |
| Not returned by a channel | nothing | 0 |
| A list of one passage, or of equal scores | by place | 1 each |
| Highest possible total | 3 / 61, about 0.049 | 3 |
| Equal totals, as computed and never rounded | more channels first, then the lower passage ID | the same |

- `rrf` keeps its exact arithmetic, including the order in which it adds the channels: dense, sparse, BM25. `rrf` means 60, and another number would be another method with its own name.
- With depth 50, `rrf` puts every passage that two channels found above every passage that one channel found, first places included (2/110 is more than 1/61). `score-sum` can put a passage on top that only one channel found.
- The two methods differ in more than places against scores. `rrf` gives every channel the same curve. Under `score-sum` a channel whose scores fall evenly adds more in total than one whose scores drop sharply after the first few. A result of the comparison is a result of both effects.
- Totals of different methods are on different scales and are never compared or cut at a threshold.

**Channels** hand over a score with each passage, higher is better: 1 − cosine distance, the sparse dot product, and BM25 with its sign turned. A passage without a finite score is left out of that channel. Groundly never writes such a passage, but an imported course can hold one: a vector of zeros has no distance, one of very small numbers has an infinite one, and very large sparse weights can overflow. The channel then returns fewer than its depth, and the search goes on. Otherwise, which passages a channel returns, and their order, stay as they are.

## The gates

Each gate's request names its channels, depth and fusion method beside the result count and reranking it already names. These are constants of the gate in Core, one set per gate, and the request has no default for any of them, reranking included.

| | Channels | Depth | Fusion | Fused passages kept | Reranked |
| --- | --- | --- | --- | --- | --- |
| Topic gate | dense, sparse, BM25 | 50 | `rrf` | 12 | yes |
| Question gate | dense, sparse, BM25 | 50 | `rrf` | 20 | no |

These are the values both gates use today, so the labels `topic-gate-1` and `question-gate-1` in stored evidence stay the same. A gate's request keeps exactly as many fused passages as it asks for, so it doesn't depend on a profile's pool either. RAG refuses a request that names an unknown channel or method, and runs the channels in the index's order, whatever order a request lists.

One thing changes for the gates: in an imported course, a passage without a finite score no longer holds a place in that channel.

The rule that a build preset is offered only after both gate benchmarks pass on it is about indexes, which the gates read. It doesn't apply to retrieval profiles, which the gates never use. So the card's "both gate benchmarks unchanged under another profile" can't be run, and items 2 and 4 below replace it.

## Choosing a profile

- **CLI:** `groundly search <subject> <query> --profile score-sum`. `--no-rerank` says it returns the fused order, without naming a method.
- **API:** `profile` on `GET /api/subjects/{subject}/search`, optional. Without it Core sends none and RAG uses its default.
- **Reply:** the reply to a single search, with or without a profile, says which settings RAG used: profile, channels, depth, fusion method and rerank pool (the profile's pool, or the result count if that is larger; empty without reranking). Core refuses a reply whose profile isn't the one the caller asked for. The reply to a gate and the one of the MCP tool don't change.
- **Unknown name:** refused before any model is loaded or downloaded, with the names that exist: "unknown profile — use one of: rrf, score-sum". The API answers 422, never "no usable index yet". The message doesn't repeat what was typed.
- **Agents and the page:** the MCP tool `search` has no such parameter, and the page sends none. Both keep RAG's default.

No name of a method or profile stands outside RAG, in a type, its description, a choice list or a help text. The exceptions are the gates' own constants, and the comparison, whose baseline is `rrf`.

## `--explain`

```text
1. groundly://apd/…#page=35  (4.810)
   dense #1   sparse #4   bm25 —   rrf 0.0320 (#3)   rerank 4.81
   other methods: score-sum 1.7400 (#1)
```

The line under the address shows the channels' places, the method that was used with its total and place, and the reranker's score. The line below it shows what every other registered method gives the same passage, over the same three lists. With one method registered it isn't printed. The names come from the reply, so a third method appears without a change to the CLI.

A place is the passage's place in that method's whole fused list, before it is cut to the pool. Every method ranks every passage a channel returned, so none is ever missing.

No name of a profile or method is written to a trace.

## Proving the extension

The Phase 5 overview asks for the diff of each extension. The work therefore lands in this order, each step in commits of its own:

1. Both gates send their settings, and RAG accepts them. This is a **supporting change**, like the next two.
2. Channels hand over scores, and fusion becomes an interface with `rrf` behind it. The scores are handed over only because the second method reads them.
3. Profiles, the reply's settings and `--explain` for every registered method, with one method registered.
4. `score-sum`: its file, its import and its line in the table, and its tests. Nothing else, the plan's ticked boxes aside.

The claim is about code. It holds if step 4, and every later code change made because of `score-sum`, stay in that file, the table and tests. If one needs a change to the shared pipeline or Core, the claim fails, and the table says where. The comparison script and the documents that name `score-sum` have rows of their own and don't decide it. A test also registers a third, throwaway method and uses it through the API and the CLI.

| | Commit | Files | Lines added / removed |
| --- | --- | --- | --- |
| Base: before step 1 | `03ac40c2` | | |
| Supporting: the gates name their settings | `f81519af` | 8 of code, 6 of tests | code +66 / −11, tests +139 / −13 |
| Supporting: scores and interface | `b1812628` | 6 of code, 4 of tests | code +87 / −36, tests +250 / −64 |
| Supporting: profiles and explanations | `15ce17d2`, `59782f49`, `7317cd10` | 11 of code, 11 of tests; generated: `openapi.json`, `schema.d.ts` | code +168 / −23, tests +524 / −43; generated +137 / −6 |
| Extension: `score-sum` | `66550ce4` | `services/rag/src/groundly_rag/fusion/score_sum.py` (new); the table of methods in `services/rag/src/groundly_rag/fusion/__init__.py` | +22 / −0; +2 / −1 |
| Its tests | `66550ce4` | `tests/rag/test_fusion.py`, `tests/rag/test_gate_settings.py` | +35 / −0; +19 / −0 |
| Later fixes to `score-sum` | none | none | |
| Gate benchmark scripts, counted apart | `c1698680` | 3 of benchmarks, 4 of tests | benchmarks +123 / −1, tests +289 / −49 |
| Comparison script, counted apart | `550fee0d` | 1 script, 1 of tests | script +233 / −0, tests +194 / −0 |
| Documents, counted apart | `d58d1ecb` | the [architecture spec](2026-12-09-v2-architecture-design.md), [architecture map](../../v2/architecture-map.md) and [full document](../../v2/full-doc.md), and this spec | +10 / −10, this spec not counted |

The plan's ticked boxes are left out of every row.

The claim held: `score-sum` stayed in its own file, one import and its line in the table, and its tests, with no change to the shared pipeline, to Core or to an existing test, and nothing was fixed later. The supporting changes were for this: the gates no longer inherit what RAG does by default, the channels hand over the scores that `score-sum` reads, and profiles, the reply and `--explain` take any registered method.

## The comparison

One script indexes `apd` once and sends its 50 labelled queries under every registered method, first without reranking and 50 results, then with reranking and 12 results. It learns the methods from the explanations, so a third one is compared without a change.

- **Main measure, fixed now:** for each query, 1 divided by the place of the first passage from the right file within one page of the labelled page, among the 50 fused passages without reranking, or 0 if there is none. Reported as a mean per method, with the difference to `rrf`, its 95% interval from 10,000 resamples with a fixed seed, how many queries got better, worse or stayed equal, and a two-sided sign test on the better and worse ones.
- **Also reported:** exact page and page within one in the first 8 with reranking, the same measure in the first 8 with reranking, how many of the 12 passages sent to the reranker the methods share, and the median time of a search with neither reranking nor `--explain`, 8 results, the methods taking turns after a warm-up. Memory isn't measured, because every method uses the same index and models.
- **Reading it:** with a sign test at or above 0.05 the result is "not distinguishable on 50 queries", not "equal". Six queries changing in one direction and none in the other is the smallest result that passes. A method counts as better only if its mean is higher too. If the sign test passes and the mean goes the other way, the result is "mixed: more queries better, but a lower mean", or "mixed: more queries worse, but a higher mean". The 50 queries cover only 17 files, and today's chunker was accepted on them under `rrf`, which may favor it.
- **Recorded with it:** the settings RAG reported, the commit, the corpus digest, the model revisions and the hardware.

The main measure leaves out reranking, which hides the fused order: with it, the first 8 results under `rrf` already hold a page within one of the right one for all 50 queries and the exact page for 48. So the result is about the fused order, not about the search a student gets by default. A loss is as valid a result as a win, and `rrf` stays the default either way.

### Result

Run once on 26 December 2026, on `apd` only: its 50 labelled queries. The Romanian `pm` queries weren't run.

| Method | Main measure | Exact page, first 8, reranked | Within one page, first 8, reranked | Main measure, first 8, reranked | Median time |
| --- | --- | --- | --- | --- | --- |
| `rrf` | 0.733 | 0.960 | 1.000 | 0.840 | 33.2 ms |
| `score-sum` | 0.763 | 0.960 | 1.000 | 0.850 | 33.2 ms |

On the main measure, `score-sum` minus `rrf` is +0.030, with a 95% interval of −0.009 to +0.077. 7 queries got better, 5 worse and 38 stayed equal, and the two-sided sign test gives p = 0.774. The verdict in the script's words: **not distinguishable on 50 queries**.

Of the 12 passages that go to the reranker the two methods share 9.8 on average, and never fewer than 7.

The times are of a search with neither reranking nor `--explain`, 8 results, 250 timed searches per method, measured on a busy machine.

Recorded with it:

- Settings reported, for both methods: the profile and the fusion method of the same name, channels dense, sparse and BM25, depth 50, rerank pool 12 with reranking and empty without.
- Commit: `d58d1ecb460a7f157175103e350f64e7253cdee9`, with a clean checkout.
- Corpus digest: `3c11d58782adce682cc97bcc0924317801e058d6d12a70596763ad10ed51aaa5`.
- Models: `BAAI/bge-m3` at `5617a9f61b028005a4858fdac845db406aefb181`, `BAAI/bge-reranker-v2-m3` at `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`, `docling-project/docling-layout-heron` at `8f39ad3c0b4c58e9c2d2c84a38465abf757272d8`, `docling-project/docling-models` at `fc0f2d45e2218ea24bce5045f58a389aed16dc23`, chunks of at most 512 tokens.
- Hardware: Apple M1 Pro, 10 cores, 16 GB, macOS 27.3, Python 3.14.6.

## Acceptance: Must

**Gates**

1. The real topic and question handlers send the settings in [the table](#the-gates). A gate request without channels, depth, fusion method or reranking is invalid, and one that names an unknown channel or method is refused.
2. The same searches, sent through `POST /search/batch` to a fixed index, return the handles, order and scores recorded from the code before this card, where the request didn't name these settings yet. They still do when RAG's default is a test profile with other channels, depth, method and pool, each of which would change the answer if a gate inherited it. An ordinary search under `score-sum` on the same index returns another order.
3. Through the same route, the files a gate leaves out hold the best matches and don't come back ([#139](https://github.com/paulhondola/groundly/issues/139)).
4. `bench.topic_gate` and `bench.question_gate`, changed to save every decision, run on the code before the gates changed and on the finished branch, on one machine. Both pass their bounds, every single topic and question gets the same decision, wrong citations and foreign maps included, and the accepted maps keep the same passages.

**Search without a profile**

5. On `apd`, the 50 queries return the same handles in the same order as before the card, with and without reranking. Without `--explain` the CLI prints the same bytes, and with it only the `other methods` lines are new.
6. The MCP tool `search` and its description are unchanged, and it returns what a search without a profile returns.

**Search with a profile**

7. `--profile` and `profile` search with that method, and the reply names the settings used. Core refuses a reply with another profile than asked for.
8. An unknown profile is refused as [described](#choosing-a-profile), in the CLI and over HTTP, with no model loaded or downloaded.
9. `--explain` shows, for every hit, each registered method's place and total. Both agree with a search that uses that method, on the same index.

**Methods and channels**

10. `score-sum` on a worked example gives the totals calculated by hand. In it, a passage that only one channel found comes first, and doesn't under `rrf`. Separate cases cover each row of [the table of methods](#profiles-and-methods): a passage missing from a list, a list of one, equal scores, an empty list, equal totals.
11. Each channel returns the passages it returned before, in the same order, with scores that never rise. With a vector of zeros, a vector of very small numbers and sparse weights that overflow, each in first place in its channel today, a search answers under both methods, both gate requests answer, and the passage isn't in that channel's list.

**The extension**

12. A third method registered only in a test can be chosen through the API and shows in the CLI's `--explain`, with no other change.
13. `score-sum` is added in a commit of its own. The table under [Proving the extension](#proving-the-extension) names every file that it and later changes for it touched, the plan's ticked boxes aside, and says whether the claim held.
14. The comparison ran as described, on the fusion and channel code that is delivered, and its numbers stand under [Result](#result), whatever they are.

**Paul:** nothing. Agents run the benchmarks on this Mac: about 40 to 60 minutes for the gates and 10 for the comparison, with nothing else using the GPU. The course material is in the main checkout. Each checkout that runs a benchmark first gets its own copy under the ignored `bench/reference/`, never a link with that name.

## Acceptance: Later

These go into the issue "`search-fusion`: later" when the PR opens.

| Later | Until then |
| --- | --- |
| The comparison on the 30 Romanian `pm` queries, a harder set | The comparison covers `apd` only, and says so. It needs Paul to copy the course out of the v1 home, and up to an hour of indexing. |
| What each channel added to a method's total, in `--explain` | It shows each channel's place and the method's total. |

## Risks accepted

- `score-sum` may rank worse than `rrf`. It is an option only a CLI or API user can choose.
- One extreme score, sparse or dense, in an imported course presses that channel's other scores to almost 0 under `score-sum`. Under `rrf` such a passage can come first in its channel, as today, but it can't squeeze the others' scores. Both the default and the gates use `rrf`.
- Passages without a finite score still take places among a channel's 50, so a course full of them loses that channel. Its text can still be found by the others.
- The gate benchmarks compare decisions, not scores, and cover two courses.

## Left for later, by name

- `index-presets` lands after this card: both change the search requests and the two gate benchmarks.
- `research-lab`: a list of profiles to choose from, on the page.
- `thesis-results`: this comparison and the extension table beside the others, and the website's Research page, which still calls the second method planned.

## Left to the builder

- Names of modules, classes and fields, and where the table of methods stands inside RAG.
- How the two gate benchmarks store and compare single decisions.
