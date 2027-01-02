# Groundly v2 Extraction — Other engines that read PDFs and images

**Approved by Paul · 27 December 2026** · [Component](https://github.com/paulhondola/groundly/issues/99) · [Architecture](2026-12-09-v2-architecture-design.md) · [Phase 5 overview](2026-12-14-v2-phase-5-extension-proofs-design.md) · [Phase 5a](2026-12-14-v2-phase-5a-pipeline-design.md) · [Indexes](2026-12-22-v2-phase-5b2-several-indexes-design.md)

**Rule files changed:** `.claude/rules/architecture.md`, `.claude/rules/grounding-and-privacy.md`, `.github/workflows/ci.yml`

## Intent and scope

Groundly reads PDFs and images with Docling, which copies the text a PDF holds and runs RapidOCR on pictures. This component adds two engines that work differently: a vision model looks at the picture of a page and writes down what it says. The thesis compares the three, and shows what one more engine costs in code.

| Card | What it brings |
| --- | --- |
| [`granite-engine`](https://github.com/paulhondola/groundly/issues/110) | Engines become exchangeable, the benchmarks can compare them, and Granite-Docling is the first new one. For benchmarks only. |
| [`mineru-engine`](https://github.com/paulhondola/groundly/issues/111) | MinerU2.5 behind `groundly[research]`. Its diff is the evidence for what a further engine costs. For benchmarks only. |
| [`engine-choice`](https://github.com/paulhondola/groundly/issues/112) | A student installs an engine's model, builds an index with it, switches to it and back. |

A part of the design that only some cards build names them, and [What holds between the cards](#what-holds-between-the-cards) says what happens until the others land. They are built in this order. `granite-engine` lands after `index-presets`. `engine-choice` also waits for `index-switch`, and so for `citations-by-text`.

Not in this component: a new default (Docling with RapidOCR stays), an engine per page or per file, settings a student can edit, a page change other than [what Share says about citations](#saved-citations), other file types, and [#138](https://github.com/paulhondola/groundly/issues/138), where Docling's OCR moves from the GPU to the CPU without saying so.

## What was checked first

On 26 and 27 December, by reading code, model cards and package metadata, and by counting pages. **Neither model was run.**

| Doubt | Result | Consequence |
| --- | --- | --- |
| Do the packages fit our lockfile? | Yes, by resolution only. `mlx-vlm` 0.7.12 and `mineru-vl-utils` 2.1.2 resolve beside the locked `transformers` 5.24.1, `mlx` 0.32.4 and `docling` 2.115.0. Together they add 10 packages, about 11 MB, and change none. | Pin `mlx-vlm` below 0.8, which `mineru-vl-utils` requires. |
| Can we use Docling's own `vlm` extra? | No. On macOS it wants `transformers` below 5.9, and the lockfile can't be solved. | Depend on `mlx-vlm` directly. |
| Does Docling already know Granite? | Yes: settings for MLX and for transformers, and a pipeline that loads the model from a local folder. | The adapter is small. |
| Does Docling say when the model hits its output limit? | Not on these two paths: the stop reason reads "unspecified". A page without an answer only gives a partial success, which raises nothing. | The adapter counts tokens and checks for an answer itself. |
| How many pages have something to OCR? | In `apd` 111 of 782 PDF pages, in `passc` 66 of 409. | Reading only those would compare little. |
| How slow are these models? | v1 noted 13 to 42 times Docling's time on digital pages, and that two of the three models it tried "hallucinate or loop", without saying which two. It stored no scores. | About 35 to 110 minutes for `apd`'s PDFs (an estimate). Benchmarks must not read a course twice. |
| Can reading accuracy be measured without hand work? | Yes. [The corpus list](../../../bench/corpus/manifest.json) names 50 Romanian and 50 English digital pages, whose own text is the reference. Only 15 of the English ones come from the two reference courses, which hold just 2 pages that are clearly Romanian. | The accuracy benchmark reads a folder it is given. The other courses' files need Paul's yes (item 43). |

**Licenses,** read on 27 December 2026:

| Item | License |
| --- | --- |
| [Granite weights for transformers](https://huggingface.co/ibm-granite/granite-docling-258M) and [for MLX](https://huggingface.co/ibm-granite/granite-docling-258M-mlx) | Apache-2.0, by the model card |
| [MinerU2.5-Pro-2605-1.2B weights](https://huggingface.co/opendatalab/MinerU2.5-Pro-2605-1.2B) | Apache-2.0, by the model card |
| [`mineru-vl-utils`](https://github.com/opendatalab/mineru-vl-utils/blob/main/LICENSE.md), [`transformers`](https://github.com/huggingface/transformers/blob/main/LICENSE) | Apache-2.0 |
| [`mlx-vlm`](https://github.com/Neywa-Labs/mlx-vlm/blob/main/LICENSE) | MIT |

Never used: the `mineru` package, whose [own license](https://github.com/opendatalab/MinerU/blob/master/LICENSE.md) adds conditions, and the older [`MinerU2.5-2509-1.2B` weights](https://huggingface.co/opendatalab/MinerU2.5-2509-1.2B), which are AGPL-3.0.

## Approaches

| Decision | Chosen, and why | Alternative and its cost |
| --- | --- | --- |
| Pages an engine reads | Every page of every PDF and image. An index then has one engine, and the comparison is about engines. | Only pages with pictures, as v1 planned: fast, and digital text stays exact, but about 85% of the pages would be Docling's. |
| Where an engine is chosen | In the preset, beside the chunker. | A setting of its own: two choices to combine, check and put in bundles. |
| A page at the output limit | The file fails and names the page. | Keep the cut text, or read that page with Docling: cut or repeated text becomes evidence, or the index has two engines. |
| Where it is refused | In RAG, at the first step of the index job. | When the request is made: Core would have to know about platforms and models. |
| Citations another engine reads differently | They stay valid. A bundle marks them. | Mark them "changed" on a switch: a student loses questions although no file changed. Refuse the export: a course can't be shared until they switch back. |
| Repeated benchmarks | Read each course once and start every benchmark from a copy of that home. | Index again each time: up to two hours per benchmark. |

## Engines

*`granite-engine`, except where MinerU is named.*

An **engine** reads PDFs and images page by page. RAG keeps a table of them, and each entry gives:

- its name: `docling`, `granite` or `mineru`
- its version, which is raised whenever its output can change
- the optional model it needs, if any
- why it can't run on this computer, if it can't
- the function that reads pages, in the form today's extraction worker already has: `(page number, one-page document)`, in order

Reading happens in the extraction child process. The child alone imports the engine's libraries, gets the model as a folder path, and stays offline.

**Presets.** What an index records gains an engine. A record without one means `docling`, so no existing index changes or is rebuilt. Two presets are added, each splitting text exactly like `default` (structural, 512, 64, version 1):

| Name | Title | Engine |
| --- | --- | --- |
| `granite` | Granite | `granite` |
| `mineru` | MinerU | `mineru` |

Neither is offered until `engine-choice`, which offers only `mineru`. While a preset isn't offered, only the benchmark variable from `index-presets` makes it available.

**Which engine reads a file.** PDFs and images go to the preset's engine. Every other type goes to `docling`, on every preset, under the same cache key as today. So an index built with another engine reuses those extractions.

**The cache key** of a PDF or image names the engine, its version, its model's revision, its runtime (MLX or transformers), its output limit and its render scale, beside today's limits on pages and image size. It leaves out the OCR language, which these models don't take. Docling's keys stay the same byte for byte, so nothing is extracted again. As today, a new engine version applies to files that are read from then on, and doesn't by itself rebuild an index.

**What counts as read**

- A page the model answers without text is an empty page, as with Docling.
- *granite-engine* (any engine): When an engine answers a page with text outside its tags, but Docling turns none of it into document content, the page fails its file ("Granite's answer couldn't be read") instead of being stored as blank.
- A page where every pixel has the same color in the picture the engine gets is an empty page, and the model isn't asked: Granite writes a long invented text for a blank page. That picture loses transparency and clips 16-bit grey, so text that only those hold isn't read. A scanned blank page with specks or shadows isn't caught, and neither is text invented on a page that isn't blank.
- A page without an answer, or with an error, fails the file. It is never indexed as blank.
- A page where the model reaches its output limit of 8192 tokens fails the file: "page 12: Granite reached its output limit, probably by repeating itself". MinerU reads a page in blocks and doesn't report why a block ended. So its adapter counts the tokens of each block's text again, as v1 did, and a block at 95% of the limit or more counts as cut.
- If the engine can't load, or the GPU fails, the cause says so, and it counts as a fault of the computer, not of the file: the file's earlier passages stay, as today.
- Today's limits stay: 300 seconds per page, 2,000 pages per file.

The limit catches endless repetition. It doesn't catch invented text that ends normally. Only the accuracy benchmark shows how often that happens.

**Granite** is a port of [v1's adapter](https://github.com/paulhondola/groundly/blob/d4cc0fb/bench/stacks/granite.py): Docling's pipeline, one page at a time. Docling numbers the pages of such a run from 1, so the adapter puts the real page number back.

**MinerU** is a port of [v1's adapter](https://github.com/paulhondola/groundly/blob/d4cc0fb/bench/stacks/mineru.py) on `mineru-vl-utils`: the page is rendered at scale 2 and read in two steps. Tables become rows and cells. Running headers, footers and page numbers are left out.

## Where an engine runs

| Engine | Apple Silicon, macOS 14 or later | NVIDIA GPU | Elsewhere |
| --- | --- | --- | --- |
| `docling` | yes | yes | yes |
| `granite` | MLX | transformers | refused |
| `mineru`, with `groundly[research]` | MLX | transformers | refused |

RAG finds out about an NVIDIA GPU in a short child process that asks torch, only for an index job on such a preset and never on a Mac.

An index job asks RAG what the index holds before it records a scan. RAG already refuses there a preset that isn't offered. It now also refuses when the preset's engine can't run, for the first of these causes that holds:

1. The platform: "Granite needs a Mac with Apple Silicon and macOS 14, or an NVIDIA GPU".
2. The extra: "MinerU isn't part of this install — install `groundly[research]`".
3. The model: "Granite's model isn't installed". From `engine-choice` it ends with the command that installs it, if the preset is offered.

The job then fails with that cause. No scan is recorded, no model is downloaded, and the course's index and files stay as they were. The request already names the index, so this needs no change in Core. It is also what the indexes spec left to `granite-engine`, a model check that knows the index.

Only an index job is refused. Search, page reads, both gates, export and import never need the engine.

## Models

*`granite-engine`.* An engine's model is **optional**. It is pinned and checked like the others, and lives in the same private folder.

- `groundly models install` and an index job never download it.
- The model list leaves it out until it is installed, so "all models are installed" keeps its meaning.
- `groundly models uninstall` removes it with the rest.
- Benchmarks fetch it by name with today's fetch process.

*`engine-choice`:*

- `groundly models install mineru` downloads that one model. The names are those of the engines whose preset is offered. Any other name is refused as unknown, listing the offered ones, also when it is an engine for benchmarks only. Benchmarks still fetch any engine's model themselves. A model is also refused if its engine can't run here for a reason other than the missing model, such as MinerU without `groundly[research]`, before anything is downloaded.
- `groundly models` also lists the optional models that aren't installed, as "optional". It never lists the model of an engine whose preset isn't offered, even if it is installed. Without a name, `groundly models install` still installs only the required ones.
- After `groundly models uninstall`, the message says that optional models have to be installed again by name.

## Choosing an engine

*`engine-choice`.* `groundly index apd --index mineru` builds the index and `groundly indexes use apd mineru` switches to it. MinerU needs `groundly[research]` and a computer [it can run on](#where-an-engine-runs). Everything else is what `index-switch` built. For this the page needs no change, because Material lists every index that was built. It changes only in [what Share says about citations](#saved-citations).

A preset is offered only after both gate benchmarks pass on it with their existing limits, and after Paul has looked at what the engine read (item 42). An engine that fails one stays for benchmarks only.

**MinerU is the one exception.** Both engines missed limits of both gate benchmarks. On 2 January 2027 Paul allowed MinerU all the same, as **experimental**. Granite isn't offered and stays for benchmarks only. Measured on commit `5c6bddf8`, with the missed limits in bold:

| Count | Limit | `default` | `mineru` | `granite` |
| --- | --- | --- | --- | --- |
| Topics passed, `apd` | 79 of 80 | 79 | 80 | 79 |
| Topics passed, `passc` | 47 of 47 | 47 | **46** | **41** |
| Real questions accepted | 78 of 80 | 78 | **76** | **76** |
| New questions accepted | 19 of 20 | 20 | 20 | 20 |
| Wrong citations accepted | at most 18 of 350 | 8 | 8 | 8 |
| Longest search wait | 5 s | 3.1 s | 3.0 s | 3.2 s |

- **What MinerU missed.** The passage for the topic stands under its page's true heading. `default` carried over the heading of the slide before, and passes because of it. For the two questions, one page became five passages.
- **What Granite missed.** Three PDFs each failed on one page, which took six topics with them. It also loses text on a page without reporting it.
- **What the exception costs.** On a `mineru` index the gates can refuse a few more good topics and questions than on `default`. They accepted no more wrong citations.
- **What it doesn't change.** The limits stay as they are, and the exception isn't a new limit for other engines.
- **On the final code** both gates run again on `mineru`. It may miss no more than it did: at least 46 `passc` topics and 76 real questions, and every other limit holds as it is. If it does worse, it isn't offered, and the delivery stops and tells Paul. Granite's gates needn't run again.

The help of `--index` says what choosing an engine costs: how much longer reading takes, the reading accuracy measured on pictures of pages in Romanian and in English, each next to Docling's, the peak memory while reading a course (for MinerU about 10 GB, on a Mac with 16 GB, [measured](../../v2/baseline.md#50-queries-on-apd-first-reading-and-reuse-1) on `apd`), and that Docling copies the text of a digital PDF where this engine reads a picture of it. It also calls MinerU experimental and says that it missed the checks that the standard index passes: one topic of 47 in one course, and two more of 80 questions than the standard index. These numbers come from the last run on the final code. The ones here, from 2 January 2027, stand only if that run gives the same. Nothing else behaves differently because MinerU is experimental: there is no new flag, no confirmation and no page change.

### Saved citations

A citation is a verbatim snapshot of what one engine read. Another engine can read the same page with a different word or a missing accent, and then its index doesn't hold that text.

**After a switch** the citation stays current, because the file is at the revision it was taken from. That is already the rule of `citations-by-text`. It has no handle in the new index, so an agent searches for the passage again. Its link still opens the page.

**In a bundle.** An import checks that the text of every current citation stands in the bundled index, and that check stays as strict as it is. So:

- When an export includes the index, Core asks RAG about each current citation without a handle whose file is in the bundle, with the lookup of `citations-by-text`. A citation whose text isn't on its page there is written with a mark: not found at this revision.
- A citation from a file that the active index failed to read isn't looked up or marked. The file isn't in the bundle, so the citation reads "removed" in the imported course, as today.
- If the lookup fails, the export fails with that cause.
- An import stores the mark. The citation then reads "changed" in the imported course, keeps its text, and doesn't count when questions are drawn. The import check skips it, because it isn't current.
- A later completed run that finds the text removes the mark. A new export writes the mark again if it still holds.
- The course that was exported doesn't change.

A bundle without the index part gets no new marks, because nothing is checked against an index. Marks that are already stored travel in every bundle.

The export says how many citations it marked and, apart from those, how many current citations in the bundle come from files that the active index failed to read. The second count doesn't need the index part. `groundly export` says both after it wrote the bundle. On the page, Share says both when the bundle is ready and the browser starts the download, beside the name of the file. A count of 0 isn't mentioned.

The same rule for marks covers a Groundly update that changes how Docling reads a file, which the indexes spec left open.

**After an edit** a citation is looked up in the text the indexing engine read. One saved under Docling can therefore read "changed" after a run of `mineru`, although its page wasn't touched. Updating the Docling index finds it again and makes it current for every index.

**What changes in Core for this**

| Where | Change |
| --- | --- |
| Export | Looks up current citations without a handle whose file is in the bundle, and writes the mark. Gives both counts to `groundly export` and to the page. |
| Bundle format | One optional field on a citation. The format number stays, and a bundle without the field imports as before. |
| `subject.db` | The version after `main`'s, upgraded in place: the revision at which a citation's text wasn't found, empty for every existing one. |
| State of a citation | "Changed" while its file is at that revision and no confirmation at it exists. |
| Lookup after a run | Finding the text clears it. |

## Benchmarks

### Reading a course once

*`granite-engine`.* The retrieval benchmark and both gate benchmarks take a folder for a **prepared home**.

- If the folder is empty, the benchmark indexes `apd` and `passc` with its preset, stops Groundly and saves the home there, before anything is searched or submitted. The time and memory of that first reading are saved with it.
- Otherwise the benchmark works on a copy. It deletes the indexes in the copy and runs `groundly index` again. The saved extractions are used wherever their cache key still fits, so only splitting, embedding and storing run again, and with the code of today. The saved home never changes.
- The cache key decides what is read again: another file, engine version, model or runtime. To catch an edit that forgot to raise the engine's version, the benchmark refuses a home if the code of its engine or of the shared extraction worker has changed since, and says so.
- A file that failed left no extraction, so it is tried again each time, up to the page that fails.
- The result says how many files were read and how many came from the cache. Reading time and memory are reported only from the first reading.
- The folder holds course text, so it stays under `bench/results/`, which git ignores. It is kept until `engine-choice` has run its gates, then deleted. Models aren't copied into it.

So fixing something outside the extraction code costs a new index, not a new reading.

A file that an engine can't read doesn't stop the benchmark. The result lists how many files failed, by kind of cause, without names. For `default` and `fixed` a failed file still stops it.

### A page without text

*`granite-engine`.* The question gate benchmark turns each saved citation into a passage of the index, and today stops when a page has none. From now on:

- A question with such a citation isn't submitted. It counts as **not accepted**, under the reason "no passage", so it counts against the limits of 78 of 80 and 19 of 20.
- *granite-engine:* A saved question whose topic the topic gate rejected on the measured index isn't submitted either; it counts as **not accepted**, under the reason "no topic" (checked after "no passage"), so an engine that loses one topic still produces a result.
- For the wrong citations, another question's passages are drawn only from questions that have some. Still 350 are submitted.
- The limits don't change. On `default` every decision stays the same.

### Reading accuracy

*`granite-engine`, with Docling as the baseline. `mineru-engine` adds its results.*

The 100 pages come from the corpus list: 50 Romanian and 50 English digital pages. Each is rendered to a picture once, at scale 2, and every engine reads the same picture through Groundly's own extraction worker. The reference is the text the PDF holds on that page. The source files are found by checksum in a folder given as an argument. If one is missing, the benchmark says how many and stops.

- **Main measure, fixed now:** F1 over words of three or more letters, per language. For each new engine, the mean difference to Docling with its 95% interval, from 10,000 resamples of the pages with a fixed seed. If the interval includes 0, the result is "not distinguishable on 50 pages".
- **Also reported:** word precision, which drops when text is invented, word recall, F1 over pairs of words, how many words with Romanian letters were read right, pages that failed, pages at the output limit, median seconds per page, and peak memory.
- A failed page scores 0.
- It decides nothing by itself. Whether a preset is offered depends on [the gates and Paul](#choosing-an-engine).

**What this doesn't show.** The pages are pictures, so it compares Docling's OCR with the new engines. In a normal digital PDF Docling copies the text instead of reading it, and about 85% of the pages of the reference courses are like that. This benchmark says nothing about those. The pages are also clean, so the result doesn't hold for bad scans, photos or handwriting. The thesis, the baseline and the help say both.

### Search quality, time and memory

The 50 `apd` queries run on `default`, `granite` and `mineru`, with the measures of the retrieval benchmark, the time and peak memory of the first reading, and the number of failed files. A page that wasn't read counts as not found. Times are compared only between runs that read everything from scratch.

All results go into `docs/v2/baseline.md` as counts and scores, with settings, model revisions and hardware. No course text, file name or path goes into git, and no course file leaves the Mac.

## Proving the extension

**Before any product code,** `granite-engine` runs both models once, in a scratch environment outside the repository, on one generated page with a heading, a paragraph and a table in Romanian. It needs about 3 GB of downloads and a free GPU, and it settles whether the models run with the locked packages, how long a page takes and how much memory it needs. If Granite fails, the card stops and tells Paul. If only MinerU fails, `granite-engine` goes on, and `mineru-engine` waits for Paul.

Then `granite-engine` lands in this order, each step in commits of its own:

1. Benchmark changes, with only Docling: the prepared home, the page without text, the accuracy benchmark.
2. **Supporting change:** the table of engines, the engine in presets and cache keys, the refusals, optional models.
3. **Granite:** its adapter, its line in the table, its model pins, its preset, its dependency, its tests.

`mineru-engine` is one such step 3 and nothing else.

**The claim:** a further engine costs one adapter, its registration, its model pins and its packaging. It holds if `mineru-engine`, and every later fix made for MinerU, touches only those and tests. A change to the shared pipeline or to Core makes it fail, and the table says where. Benchmarks and documents are counted apart.

**What this claim covers** is an engine that works and can be measured. Offering it to students costs one switch in RAG and a sentence of help in the CLI for each engine. That has its own row.

**What the claim must not hide:** letting a student *use* engines that read one file differently does cost Core something, once. `engine-choice` changes the export, the import, the stored state of a citation and `subject.db`, because of [saved citations](#saved-citations), and what the page says after an export. That change names no engine and isn't repeated for the next one. It isn't free either, so the table gives it a row of its own.

The table is in [What one more engine costs](../../v2/engine-costs.md). Each card fills in its own rows there.

## What holds between the cards

**Until `mineru-engine`:** there is no `mineru` preset, and `groundly[research]` doesn't exist.

**Until `engine-choice`**

- A student can't build an index with a new engine. `--index mineru` is refused as a preset that isn't offered, with the ones that are. The benchmarks turn the presets on for themselves.
- The cause of a missing model names no command, because none installs it. `groundly models` doesn't list optional models that aren't installed.
- An export doesn't mark anything. A bundle of a course whose engine changed could be refused by the import check. Only a benchmark can have such a course, and no benchmark exports one. After a Groundly update that changes how Docling reads a file it can happen to a student, as today.
- An index from a new engine left over from development behaves like one whose preset is no longer offered: it can be searched and exported, and a run on it is refused.

## Acceptance: Must

**Engines**

1. `granite-engine`: Existing cache entries stay valid. A test pins the cache key of a PDF, an image, a DOCX and a text file under `docling` to the values from before the card. An index built before the card isn't rebuilt, and its next run extracts nothing.
2. `granite-engine`: On a `granite` index, PDFs and images are read by Granite, and every other type by Docling with the cache key `default` uses. Building `granite` after `default`, tested in RAG because a course can't have two indexes before `index-switch`, extracts only PDFs and images again. The two engines never read each other's cache entries.
3. `granite-engine`: A generated PDF with a heading, a paragraph and a table, and a generated image, are read by the real model on the Mac, offline, with the right page on every passage. The trial of both models [before any product code](#proving-the-extension) has run, and its times and memory are in the baseline. No locked version is changed to make a model run.
4. `granite-engine`: With a fake model: a page at the output limit, a page without an answer and a page with an error each fail the file with a cause that names the page, and nothing of the file is cached or searchable. A page answered without text is an empty page. So is a page where every pixel has the same color in the picture the engine gets, and the model isn't asked for it; a scanned blank page with specks or shadows isn't caught, nor is text invented on a page that isn't blank. The pages after it keep their numbers.
5. `granite-engine`: If the model can't load or the GPU fails, the cause says so, and the file's earlier passages stay.
6. `granite-engine`: Refused at the start of an index job, with the cause and the order [above](#where-an-engine-runs): a wrong platform and a missing model. No scan is recorded, nothing is downloaded, and the course's index, map and questions are unchanged. On an existing `granite` index, search, page reads, both gates and export work without the model.
7. `granite-engine`: `groundly models install` and an index job on any preset never download an optional model, checked at the fetch process that receives the request. With all required models present, the CLI still says "all models are installed".
8. `granite-engine`: In a macOS job of CI, the extraction child imports `mlx-vlm` without weights. RAG's own process and Core never import `mlx-vlm` or `mineru-vl-utils`, and on Apple Silicon RAG's process still never imports torch.
9. `granite-engine`: A test registers a third, throwaway engine and its preset in RAG, builds its index through Core by name and searches it. No product code outside RAG names it, or `granite`.
10. `granite-engine`: The two presets from `index-presets` keep their pinned chunker, settings and version, and an index without a recorded engine counts as `docling`.
11. `mineru-engine`: Items 2 to 6 hold for MinerU, with the output limit reached in one block of a page.
12. `mineru-engine`: Without the extra, a job on `mineru` fails with that cause, and Groundly starts and works as before. A plain install contains neither `mineru-vl-utils` nor the `mineru` package. The extra installs from the lockfile, without the `mineru` package.
13. `mineru-engine`: A table becomes rows and cells, a `|` in a cell doesn't split it, and headers, footers and page numbers are left out.
14. `mineru-engine`: [What one more engine costs](../../v2/engine-costs.md) has the rows of both engines and says whether the claim held. If product code outside `services/rag` and packaging, or the shared pipeline, had to change, it says that the claim failed and where.

**Benchmarks**

15. `granite-engine`: A second benchmark from a prepared home extracts nothing but files that failed before. After a change outside the extraction code it still does, and uses the new code for everything else. After a change to the engine's code it is refused and says why. The saved home is unchanged after a benchmark. On `default`, both gates decide every topic and question from a prepared home as they do from a fresh one.
16. `granite-engine`: The question gate benchmark counts a question whose cited page has no passage, or whose file failed, as not accepted, and goes on. 350 wrong citations are still submitted. Limits and all decisions on `default` are unchanged.
17. `granite-engine`: The accuracy benchmark runs Docling and Granite over the 100 pages through the product's extraction worker. A test with made-up text checks each measure, a failed page and a missing source file.
18. `granite-engine`: `docs/v2/baseline.md` has Docling and Granite: reading accuracy per language, search quality on the 50 queries, first-reading time, peak memory and failed files.
19. `mineru-engine`: The same for MinerU, from one session with Docling measured again if the code changed.
20. `granite-engine`: Results, commits, logs and documents hold no course text, file name or path. The raw results are copied to `bench/results` of the main checkout. *granite-engine:* this applies to everything that leaves the Mac or goes into git and to the new accuracy results; the raw retrieval and gate results keep the relative paths they always held, in gitignored folders.

**Choosing an engine**

21. `engine-choice`: Both gate benchmarks have run on `granite` and on `mineru`, and run again on `mineru` on the final code, before the commit that offers it. There `mineru` passes at least 46 of 47 `passc` topics and 76 of 80 real questions, and every other limit as it is ([the exception](#choosing-an-engine)). If it does worse, it isn't offered, and the delivery stops and tells Paul. No limit is changed. `granite` isn't offered. The baseline says what each engine missed.
22. `engine-choice`: `groundly models install mineru` installs only that model. An unknown name, the name of an engine whose preset isn't offered, a wrong platform and a missing extra are refused before any download, and the first two get the same answer, which lists the offered ones. `groundly models` shows optional models that aren't installed, but never the model of an engine whose preset isn't offered, and without a name nothing optional is installed.
23. `engine-choice`: A job whose model isn't installed fails, naming the model and the command. After that command, a retry works.
24. `engine-choice`: On `apd` with a map, questions and a test: build the `mineru` index, switch to it and back. No question, topic, test or citation changes. Each citation without a handle in the new index is still current, its link opens, and its question can be drawn.
25. `engine-choice`: A course whose active index came from another engine, such as `mineru`, with citations that index doesn't hold and citations from a file it failed to read, survives an export and an import. `groundly export` and the page each say how many were marked and, apart from those, how many come from such files. In the imported course the marked ones read "changed" and those from such files "removed". All keep their text, every other citation from a file in the bundle is as it was, and both gates work. The exported course is unchanged.
26. `engine-choice`: After such an import, a completed run whose index holds a marked text makes that citation current again. A second export and import keeps the marks that still hold.
27. `engine-choice`: The import check isn't weaker. A bundle with an unmarked current citation whose text isn't on its page in the bundled index is refused, with nothing placed. A bundle from before the card imports. If the lookup fails, the export fails and leaves no file.
28. `engine-choice`: A bundle with a `mineru` index imports on a computer that can't run MinerU, because of its platform or because `groundly[research]` is missing, and search and both gates work there. An index job on it fails with the cause and changes nothing.
29. `engine-choice`: A `subject.db` of each earlier version upgrades in place, with map, questions, citations and handles reading back equal and nothing marked. A failed upgrade leaves the old file usable.
30. `engine-choice`: The baseline says how many of `default`'s passages on PDFs and images each engine's index holds, and how many have a handle there. It has no limit.
31. `engine-choice`: The help of `--index` states the [cost of MinerU](#choosing-an-engine), with the measured numbers and the peak memory, calls it experimental and says what it missed in the last run on the final code.
32. `engine-choice`: The OpenAPI document, the types and the client match. The page changes only in what Share says about the two counts of item 25, and its committed build is rebuilt for that. The MCP tools and their inputs are unchanged.

**Rules**

33. `granite-engine`: `.claude/rules/architecture.md` says that a preset names an engine, that engines read only PDFs and images, that a page an engine doesn't finish fails its file, and that an optional model is fetched only when asked for by name.
34. `engine-choice`: `.claude/rules/grounding-and-privacy.md` says that a citation stays valid at the revision it was taken from when another engine reads the file differently, and that an export marks a citation from a file in the bundle whose text the bundled index doesn't hold, which then isn't current after an import.

## Acceptance: Later

These go into the card's `later` issue when its PR opens.

35. `engine-choice`: Cancelling between pages, and progress by page. Until then a cancel takes effect when the current file is finished, which can take over half an hour for a long PDF. `groundly stop` ends it at once.
36. `engine-choice`: Remembering that an engine failed on a file. Until then every run reads such a file again up to the page that fails.
37. `engine-choice`: Removing one optional model. Until then `groundly models uninstall` removes all models.
38. `granite-engine`: The page number when a page takes longer than 300 seconds. Until then the cause says that no page was finished in that time.
39. `mineru-engine`: The accuracy benchmark on the 40 real scans and photos of the corpus list, against text corrected by hand. It needs Paul's time, and nothing depends on it. Until then nothing is said about real scans.

## Acceptance: Paul

40. `granite-engine`: Granite on an NVIDIA GPU, on Colab, with generated pages only. *Access:* it needs a Google sign-in. Until it is done, `README.md` calls that path untested.
41. `mineru-engine`: The same for MinerU. *Access.*
42. `engine-choice`: Whether MinerU's text is good enough to study from: ten pages of `apd` beside what MinerU read, chosen where it differs most from Docling. *Judgment.* An agent prepares them, on the Mac only, before `mineru` is offered. After a no, it isn't offered and stays for benchmarks only.
43. `granite-engine`: Reading the 85 accuracy pages that come from Paul's other courses, on the Mac only. *Access:* they aren't part of the reference courses. After a no, the benchmark uses 50 pages of the reference courses in English and 50 generated pages in Romanian, and the baseline says that the Romanian text is made up.

Agents run everything else, one benchmark at a time with nothing else using the GPU, and never on the student's own data in `~/.groundly`.

## Guarantees that change

- **A current citation's text may be missing from the active index.** Until now that could happen only after an update that changed how files are read. The snapshot is still exactly what an engine read from that revision.
- **"Verbatim" depends on the engine.** With Docling, the text of a digital page is copied from the PDF. With the two new engines a model writes it, and it can be wrong. The citation still opens the right page.
- **An imported course can hold fewer usable questions** than the exported one. The export says how many citations it marked and how many come from files that couldn't be read.

Unchanged: both gates and their limits, the import check, one page per passage, no network outside the fetch process, and no key.

## Risks accepted

- **Neither model has run with today's packages.** The [trial](#proving-the-extension) settles it before any product code. The design doesn't depend on its result, but the cards do.
- **One bad page keeps a whole file out** of an engine's index, even a digital one. If that happens often, an engine fails its gates.
- **An engine can invent text that ends normally.** It would be searchable and citable. Word precision shows how often it happens on clean pages. A page where every pixel has the same color in the picture the engine gets is never given to it, but a scanned blank page with specks or shadows is, and text invented on a page that isn't blank isn't caught.
- **Few saved citations may have a handle after a switch,** because one different character is enough. Item 30 measures it.
- **An edit under another engine marks untouched citations "changed"** until the first index is updated too.
- **Neither model card lists Romanian.** The accuracy benchmark measures it, and the help says it.
- **A first index can take an hour or two** on a large course.
- The time estimates come from v1's notes, and all measurements are from one Mac.
- `mlx-vlm` brings four more packages into the normal install, three of them for sound, which Groundly never uses.

## Left to the builder

- Names of modules, fields, functions and benchmark arguments, within the module rules.
- How the child process gets the model folder and picks its engine.
- How a prepared home is copied and how a change to extraction code is noticed, as long as item 15 holds.
- The wording of causes, as long as they name the page, the model or the platform.
- Which runtime versions go into an engine's version.

`engine-choice` raises the version of `subject.db`, so it can't run beside another card that does.
