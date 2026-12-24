# Use the GPU on NVIDIA machines

Date: 2026-12-24 · Status: design, approved by Paul on 2026-12-24 · Size: a small change, one PR

## Why

Groundly already runs its models on an NVIDIA card, with settings measured on a Mac, and it always runs OCR on the CPU. The thesis will report CUDA runs. They should describe Groundly itself, not a copy edited on the test machine. A student with an NVIDIA card gets the same speed.

The script that runs the benchmark on Colab is the next PR, with its own design.

## What was measured

One Colab Tesla T4 with 2 CPU cores, synthetic input only: 384 texts, 20 searches of 12 passages, 12 scanned pages.

| Part | Today | Tuned | Accuracy |
| --- | --- | --- | --- |
| OCR, layout included | 12.6 s a page | 1.7 s a page | Word F1 0.916 both ways |
| Reranking one search, median | 663 ms (fp32, 1 pair a pass) | 213 ms (fp16, 4 pairs a pass) | Largest score difference from MLX 0.010, same top 5 in 20 of 20 |
| Embedding 384 texts | 7.9 s (1 text a pass) | 3.7 s (4 texts a pass) | Not compared with MLX at 4; within tolerance at 1, 8, 32 and 64 |

- Installing `onnxruntime-gpu` alone leaves OCR on the CPU. docling never sets the option RapidOCR's ONNX engine reads.
- Larger batches are slower. FlagEmbedding runs the longest batch twice, and Groundly hands it 64 texts at a time.

## Goals

- On a machine where PyTorch sees a CUDA device, the embedder and the reranker take 4 inputs a pass, and the reranker runs in fp16.
- Where the installed ONNX Runtime offers CUDA, OCR runs on it.
- Everywhere else, nothing changes: Apple Silicon, CPU-only Linux and Windows.

## Non-goals

- `onnxruntime-gpu` in the normal install, or an extra for it.
- A setting to choose the device.
- Handing the embedder more than 64 texts at a time. It saved about another 20% and holds more in memory.
- Several GPUs, AMD and Intel cards.
- Windows. The lockfile's PyTorch for Windows comes from PyPI, whose Windows builds have no CUDA, so the models stay on the CPU there.
- Granite and MinerU. They have their own cards.

**It fails even if it's fast when** a result leaves the recorded tolerance, when a machine without a GPU behaves differently, or when a missing GPU stops indexing.

## Approaches

1. **Detect the GPU (chosen).** Each part asks its own library whether CUDA is there. Nothing to configure, and the thesis runs unedited code.
2. **A setting in `config.toml`.** The student could force a device. It adds a value to validate, document and test, and nobody has asked for it.
3. **Edit the code on Colab.** The quickest, and what the trial did. The thesis would then describe a modified Groundly.

## Design

**Embedder and reranker** (`embedding/embeddings.py`, `reranker.py`)

- One helper says whether PyTorch is loaded and sees a CUDA device. It never imports PyTorch, so Apple Silicon's long-running process stays free of it.
- `FORWARD_BATCH` becomes 4 when the helper says yes and 1 otherwise. One value serves both models: on the T4, 4 and 8 embed equally fast, and 4 was the fastest of 1, 4 and 12 for reranking.
- The reranker is built with fp16 when the helper says yes. MLX already runs it in 16-bit, so CUDA moves closer to the Mac.
- MLX ignores the batch size, as it does today.

**OCR** (`extraction/extract_worker.py`)

- When ONNX Runtime lists its CUDA provider, `_converter` loads the CUDA libraries and sets RapidOCR's `EngineConfig.onnxruntime.use_cuda`, with and without an OCR language.
- It checks first instead of always setting the option. RapidOCR would log a warning on every machine without CUDA, and the last line of the worker's stderr names a file's failure.
- If the GPU package is installed but no GPU works, OCR runs on the CPU and indexing succeeds.
- If the GPU fails while a page is being read, the file fails with the cause and keeps its earlier passages. docling returns such a page blank, so the file would otherwise be indexed and cached without it. There is no silent retry on the CPU, because a benchmark would then time a mix of both.
- Only PDFs and images ask ONNX Runtime for CUDA. The other formats need no OCR.
- The worker runs with `ORT_DISABLE_TELEMETRY=1`. ONNX Runtime's official builds send telemetry to Microsoft by default, on every platform.

**Installing it.** The README gets a short section for Linux with an NVIDIA card: replace `onnxruntime` with `onnxruntime-gpu` at the locked version, in the same environment. Both packages install the same module, so they can't sit side by side, and `uv sync` puts the CPU one back.

**Docs.** The architecture spec's embeddings pin records fp16 reranking on CUDA and OCR on CUDA when it's available, in the same commit.

## Effects to know about

- **The topic gate** compares raw rerank scores with 1.0. In this test fp16 scores were at most 0.010 from MLX at 4 pairs a pass, inside the 0.026 already accepted, so a topic right at the line can change sides.
- **The extraction cache** doesn't record the device. Pages read on the CPU are reused after the GPU package is installed. Benchmarks must start from an empty home.
- **OCR text can differ a little between machines.** In the trial, 10 of the scanned PDF's 28 passages differed between the T4 and the Mac, mostly in spacing and stray letters. Which part of the reading causes it isn't known. The top 5 stayed the same in 10 of 10 searches.
- **GPU memory** peaked at about 1.2 GB for embedding, 1.1 GB for reranking and 0.8 GB for layout. OCR's share wasn't measured, and neither was a small card.

## Done when

1. Tests with a faked CUDA device show 4 inputs a pass for both models, and fp16 for the reranker. Without one: 1 and fp32.
2. Tests with a faked provider list show the OCR option set with CUDA and absent without it, with and without a language.
3. The existing suite passes unchanged on Linux, macOS and Windows.
4. On a Colab T4, with this branch's code unedited and `onnxruntime-gpu` installed, every OCR model reports the CUDA provider while a scanned PDF is indexed.
5. On that T4, compared with MLX on the same synthetic input: dense cosine at least 0.9997, the same sparse top 10 apart from near-ties within 0.0011, the same rerank top 5, and no score more than 0.026 apart.
6. On that T4, word F1 on the 12 scanned pages is no lower than with OCR on the CPU.
7. On that T4 with the GPU hidden, the same course indexes on the CPU without a failed file.
8. The PR records the times and the peak GPU memory of the whole index run.

Items 4 to 8 are run by hand, because CI has no GPU. They use synthetic files only.

## Left to the builder

- The helper's name, and whether the batch size is a function or is read when a model is built.
- The README section's wording.
