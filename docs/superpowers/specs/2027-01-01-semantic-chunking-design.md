# Groundly Chunking — Split passages where the topic changes

**Design settled with Paul · 1 January 2027** · [Component](https://github.com/paulhondola/groundly/issues/100) · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 5 overview](2026-12-14-v2-phase-5-extension-proofs-design.md) · [Indexes](2026-12-22-v2-phase-5b2-several-indexes-design.md) · [Release](2026-12-31-release-design.md)

**Card:** semantic-chunking, #113

**Rule files changed:** none

## Intent and scope

Groundly splits a page by its structure (`default`) or into windows of a fixed size (`fixed`). This card adds a third chunker, which cuts where neighbouring sentences are least alike. It is an experiment for the thesis: does it find more, and what does one more chunker cost in code?

Only benchmarks can use it. `thesis-results` ([#114](https://github.com/paulhondola/groundly/issues/114)) waits for it and measures it with the other chunkers in one session, on all five courses.

**Not in this card:** offering it to students, other settings or variants, combining it with Granite or MinerU, measuring it on the five courses, and a change to either existing chunker.

## Decisions

Paul settled these on 1 January 2027.

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Build it? | Yes, small. It is the first real chunker that uses the embedder, so it tests whether a new one changes only its own code and its registration. "Not distinguishable" is a result too. | Record that it wasn't built. Saves the work, and leaves that claim to a test-only chunker. |
| Who can use it? | Benchmarks only, whatever the gates say. The trial gives a student no reason to choose it. | Offer it if both gates pass: a third choice to explain. It can be a card of its own if the five courses show a clear gain. |
| A gate benchmark fails | The counts are recorded and the card still merges. No limit is changed, and nothing is tuned to pass. No student can meet the failure. | Stop and ask. |
| Order | `thesis-results` waits for this card. | A row from a later session, which isn't measured under the same conditions. |
| Settings | Frozen now, before the new questions of `thesis-results` exist. | Tune on other courses first: they would then be no clean test. |

## What was checked first

A throwaway chunker ran on 1 January 2027 on the Mac (M1 Pro, 16 GB), outside the repository, on saved Docling extractions of `apd` (200 files) and `passc` (15 files), with the real models. `default` gave exactly the scores in the [baseline](../../v2/baseline.md), and so did `fixed`, so the trial's indexing and search can be compared with it.

**Does it find more?** Not measurably. The 50 older `apd` queries, 8 results, `rrf`, reranked:

| Index | Passages | Exact page | Page within one | MRR |
| --- | --- | --- | --- | --- |
| `default` | 2,186 | 0.960 | 1.000 | 0.840 |
| `fixed` | 1,212 | 0.940 | 0.980 | 0.852 |
| Semantic: cutoff 0.43, minimum 64 (chosen) | 1,277 | 0.940 | 0.980 | 0.865 |
| Semantic: cutoff 0.53, minimum 64 | 1,308 | 0.940 | 0.980 | 0.856 |
| Semantic: cutoff 0.43, no minimum | 2,253 | 0.940 | 0.980 | 0.836 |

| The chosen one against | Mean difference in MRR, 95% interval | Better / worse / same | Sign test |
| --- | --- | --- | --- |
| `default` | +0.025 [−0.003, +0.062] | 5 / 2 / 43 | 0.45 |
| `fixed` | +0.013 [−0.003, +0.040] | 2 / 1 / 47 | 1.00 |

The three variants were compared on these same queries, so this is no clean test of the one chosen.

| Other doubts | Result | Consequence |
| --- | --- | --- |
| How much can it change? | Little on slides. 90% of `apd`'s pages fit in one window of `fixed`. It splits 842 of 963 pages of `apd` exactly as `fixed` does, and 385 of 410 of `passc`. | `thesis-results` compares it with `fixed` too, not only with `default`. |
| Where does the cutoff come from? | About a fifth of neighbouring sentences are less alike than 0.43: the 20th percentile is 0.432 on `apd` and 0.428 on `passc`. | One fixed number. Other courses and languages weren't looked at. |
| What does the extra embedding cost? | 6,161 sentences of `apd`, page by page in 657 calls: about 23 s, with other work on the machine. | It is measured again on the real code. |
| Do citations survive? | All 2,186 passages of `default` were found by text in it, 1,923 with a handle (88%). The other way all 1,277 were found, 825 with a handle (65%). | The rule for rebuilding a page holds. |

In the trial, every window of a long piece had the heading of the piece's first text. The design gives each window its own, so the scores can differ slightly.

Not tried: both gates, a very large file, and the product's own code path.

## The chunker

It works on one page at a time, and on a file without page numbers as one page. It uses the service's shared embedder, and no other model.

1. **Units.** Each sentence of a paragraph, list item or text is a unit. A table, a code block or an equation is one unit. A heading joins the unit after it, and headings at the end of a page form one.
2. **Similarity.** Every unit is embedded as it stands, without its heading path, and compared with the next one by the product of their dense vectors. The embedder reads at most 512 tokens, so a longer unit is compared by its start. A page with one unit calls no embedder.
3. **Cuts.** The page is cut between two units whose similarity is below 0.43. A new heading alone makes no cut.
4. **Minimum.** While a piece has fewer than 64 tokens and the page has another piece, the smallest joins the neighbour it is more alike to, by the similarity at the cut between them. Ties take the first piece, and the one before it. Tokens are counted from one tokenization of the page.
5. **Size.** A piece that doesn't fit in 512 tokens together with its heading context is cut into windows that do, without overlap. So a last window can be shorter than 64 tokens.
6. **Heading.** As for `fixed`: a passage has the heading path of the first text in the passage itself that isn't a heading, or else the last heading's own. So each window of a long piece that spans two sections names the section it starts in.

Passages keep verbatim text, stay on their page and carry spans, as with the other chunkers. The context for ranking is that heading path, built and bounded as `fixed` does it, without repeating a table's header.

**Settings** are whole numbers, because that is what an index records: `size` 512, `overlap` 0, `minimum` 64 and `cutoff_percent` 43. They don't change because of any result, in this card or in `thesis-results`.

**Bounded work.** A file without page numbers can be a million characters long. Units are embedded at most 32 at a time, only the last vector of a batch is kept for the next, and the work of joining pieces grows no faster than n log n.

**A failure** of the embedder while splitting fails the file with its cause, as one while embedding passages does. It never falls back to another chunker.

## Registration

- The preset is `semantic`, titled "Semantic", on Docling, and isn't offered. With the benchmark variable set it can be built like Granite's. Without it, `--index semantic` and a bundle that names it are refused, as for any preset that isn't offered.
- The chunker comes first, and its registration is a commit of its own.
- **The claim:** product code changes only in `chunking.py` and `presets.py` of RAG. Helpers may move inside `chunking.py`. Passages and recorded settings of every other preset stay as they are. If anything else in product code has to change, the baseline says that the claim failed, and why.

## Measuring

On the final code, on AC power, one run at a time. `docs/v2/baseline.md` gets a section with the settings from the index's own manifest, models, hardware, commit and:

- both gate benchmarks on `semantic`, with their counts and limits, passed or not;
- the 50 older `apd` queries on `default`, `fixed` and `semantic` in the same session, each in a home of its own: the scores, build time, peak memory, index size and search time;
- the **extra embedding work, apart**: how many units and calls, and the seconds they took, beside those of embedding the passages. The benchmark times it around the embedder, without a change to the pipeline;
- the citations benchmark for `default` and `fixed` again, because a change to `chunking.py` or `presets.py` makes its figures old;
- the lines added and removed, with tests and benchmarks counted apart, as for `fixed`.

It also says what this spec says about the trial: where the cutoff comes from, and that three variants were tried on the same queries.

## Acceptance: Must

1. Every passage is verbatim text of one page, at most 512 tokens with its ranking context. Together the passages cover the page's text in order, without overlap, apart from line breaks between blocks. Tested with the real tokenizer and a stub embedder.
2. With similarities set by a stub: a cut comes exactly where the similarity is below the cutoff, none comes at a heading alone, a heading stays with the text after it, and a short piece joins the neighbour it is more alike to. In a piece of more than 512 tokens that spans two sections, a window that starts in the second has that section's heading, on the passage and in its ranking context. A page with one unit calls no embedder.
3. A page rebuilt from its `semantic` passages equals its extracted text, as the [Indexes spec](2026-12-22-v2-phase-5b2-several-indexes-design.md) asks of every preset. So a citation saved from one index is found in the other.
4. A text of more than 1,000,000 characters without page numbers is split with at most 32 units in a call and without quadratic work, shown by counting calls and tokenizer work, not by time.
5. An embedder that fails or returns the wrong number of rows while splitting fails that file with a cause, leaves no passage of it, and the next file is indexed.
6. `semantic` isn't offered: `--index` and an import refuse it, and the list of presets leaves it out. With the benchmark variable it is built through Core and searched. A second build from the same extraction cache extracts nothing.
7. The chunker uses the embedder instance the service already has, and building the chunker loads no model.
8. A test pins the chunker, version and settings of `semantic`. The passages and records of the other presets haven't changed.
9. The registration is a commit of its own, and the baseline says whether [the claim](#registration) held.
10. Everything under [Measuring](#measuring) is in `docs/v2/baseline.md`, whatever it shows. A missed gate limit is recorded and holds nothing up. A crash, a passage without a citation or a text that can't be found is a bug, and is fixed before the merge. The citations benchmark passes its limit.
11. `docs/v2/architecture-map.md` lists the chunker as built, for benchmarks only. Results, commits and documents hold no course text or private path.

## Acceptance: Later

None. Offering it to students needs a decision, not a leftover.

## Human-Only

None. The materials of `apd` and `passc` are on the Mac, and an agent runs the benchmarks.

## Risks accepted

- **It may show nothing.** On slides it is nearly `fixed`.
- **The cutoff may suit other courses less well,** above all Romanian ones.
- **Overlap differs.** The other two chunkers overlap long text by 64 tokens, and this one doesn't. A difference in a long text can come from that, and the record says so.
- **The older `apd` queries are used up** as a test, because the variants were compared on them.

## Left to the builder

- Names inside `chunking.py`, and which helpers the chunkers share.
- How the benchmark wraps the embedder to time the extra work.
