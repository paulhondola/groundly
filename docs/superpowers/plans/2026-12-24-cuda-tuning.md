# CUDA Tuning Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On a Linux machine with an NVIDIA card, Groundly embeds, reranks and reads scans on the GPU with settings measured there. Nothing changes elsewhere.

**Architecture:** Each part asks its own library whether CUDA is there: PyTorch for the two models, ONNX Runtime for OCR. The answer picks the batch size, the reranker's precision and one RapidOCR option. There is no new setting and no new dependency.

**Tech Stack:** Python 3.11+, FlagEmbedding on PyTorch, docling 2.115.0 with RapidOCR 3.10.0 on ONNX Runtime, pytest.

**Spec:** [2026-12-24-cuda-tuning-design.md](../specs/2026-12-24-cuda-tuning-design.md)

## Global Constraints

- Work on the branch `cuda-tuning`, one PR. Don't switch the main checkout while another session works in it.
- With CUDA: 4 inputs a pass for both models, and fp16 for the reranker. Without it: 1 input a pass and fp32. The embedder stays fp16 everywhere.
- The long-running process never imports PyTorch on Apple Silicon. The check only looks at a PyTorch that is already loaded.
- `encode_stream` keeps handing the embedder 64 texts at a time.
- `onnxruntime-gpu` stays out of `pyproject.toml` and `uv.lock`.
- Colab gets synthetic files and this branch's code only, never course material. Stop the machine when the checks end.
- An edit hook runs `ruff --fix` after every Python edit and strips unused imports: change the body first, add the import last.
- Comments state intent, never history.

The code and tests of Tasks 1 and 2 were tried on 24 December in a throwaway copy on the Mac, where the seven new tests passed and the two CUDA cases for OCR failed without the change.

## Review Focus

- The GPU package is installed but the GPU is hidden or broken: OCR falls back to the CPU and no file fails (Task 3, by hand, since CI has no GPU).
- A course with an OCR language set: the language survives next to the CUDA option (Task 2).
- A standalone scanned image, not only a PDF: it uses the GPU too (Task 2).
- PyTorch isn't loaded yet: the check says no and doesn't load it (Task 1).
- ONNX Runtime prints while it loads the CUDA libraries: the worker already sends stray output to stderr, so its replies stay readable (Task 3, by hand).

---

### Task 1: The two models follow the device

**Files:**
- Modify: `services/rag/src/groundly_rag/embedding/embeddings.py` (`FORWARD_BATCH` and its comment, `BgeM3Embedder.encode`, `encode_stream`)
- Modify: `services/rag/src/groundly_rag/reranker.py` (`BgeReranker._build`, `compute_score`, the import)
- Create: `tests/rag/test_cuda.py`

**Interfaces:**
- Produces, in `embeddings.py`: `cuda_available() -> bool` and `forward_batch() -> int`. `FORWARD_BATCH` is removed; only these two files use it.

- [ ] **Step 1: Write the failing tests**

A `torch_engine` fixture makes `mlx_available` return `False` in both modules. It puts a fake `FlagEmbedding` in `sys.modules`, whose `BGEM3FlagModel(path, use_fp16)` and `FlagReranker(path, use_fp16)` record what they receive in `calls`. It returns a `ModelStore` with both model folders created under `tmp_path`, and `calls`. The fake `encode` returns unit-length dense rows of `EMBEDDING_DIM` and one empty sparse map per text.

```python
def _fake_torch(monkeypatch, *, cuda):
    torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: cuda))
    monkeypatch.setitem(sys.modules, "torch", torch)


@pytest.mark.parametrize(("cuda", "batch"), [(True, 4), (False, 1)])
def test_torch_models_follow_the_device(monkeypatch, torch_engine, cuda, batch):
    store, calls = torch_engine
    _fake_torch(monkeypatch, cuda=cuda)
    embedder = BgeM3Embedder(store, idle_seconds=0)
    embedder.encode(["a"])
    list(embedder.encode_stream(["a", "b"]))
    BgeReranker(store, idle_seconds=0).compute_score([("q", "p")])
    assert calls == [
        ("embedder", True),
        ("encode", batch),
        ("encode", batch),
        ("reranker", cuda),
        ("score", batch),
    ]


def test_the_cuda_check_never_imports_torch(monkeypatch):
    monkeypatch.delitem(sys.modules, "torch", raising=False)
    assert cuda_available() is False
    assert forward_batch() == 1
    assert "torch" not in sys.modules
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run --locked pytest tests/rag/test_cuda.py -q`
Expected: an import error, because `cuda_available` doesn't exist.

- [ ] **Step 3: Implement `cuda_available()` and `forward_batch()`**

`cuda_available()` reads `sys.modules.get("torch")`, as `LazyModel.unload` does. `forward_batch()` returns 4 or 1. Keep the comment's first part, which explains why one input a pass is fastest on Apple's MPS. Replace its `ponytail:` note with the reason for 4: on a T4, larger batches were slower, because FlagEmbedding runs the longest batch twice and pads each batch to its longest input.

- [ ] **Step 4: Use them**

Both `encode` calls and `compute_score` pass `forward_batch()`, and `encode_stream`'s docstring names it instead of `FORWARD_BATCH`. The reranker is built with `use_fp16=cuda_available()`, after the `FlagEmbedding` import, which is what loads PyTorch.

- [ ] **Step 5: Run the RAG tests**

Run: `uv run --locked pytest tests/rag -q`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add services/rag/src/groundly_rag/embedding/embeddings.py services/rag/src/groundly_rag/reranker.py tests/rag/test_cuda.py
git commit -m "feat: tune embedding and reranking for CUDA"
```

### Task 2: OCR uses the GPU when ONNX Runtime offers it

**Files:**
- Modify: `services/rag/src/groundly_rag/extraction/extract_worker.py` (`_converter`)
- Modify: `README.md` (a new section after "Python development")
- Modify: `docs/superpowers/specs/2026-12-09-v2-architecture-design.md` (the "Embeddings pin" bullet)
- Test: `tests/rag/test_cuda.py`

**Interfaces:**
- Produces, in `extract_worker.py`: `_cuda_ocr_params() -> dict[str, Any]`, either `{"EngineConfig.onnxruntime.use_cuda": True}` or `{}`.

- [ ] **Step 1: Write the failing test**

```python
@pytest.mark.parametrize("lang", [None, "latin"])
@pytest.mark.parametrize("cuda", [True, False])
def test_ocr_uses_cuda_only_when_onnxruntime_offers_it(monkeypatch, lang, cuda):
    import onnxruntime
    from docling.datamodel.base_models import InputFormat

    providers = ["CUDAExecutionProvider"] * cuda + ["CPUExecutionProvider"]
    preloaded = []
    monkeypatch.setattr(onnxruntime, "get_available_providers", lambda: providers)
    monkeypatch.setattr(onnxruntime, "preload_dlls", lambda: preloaded.append(1))
    extract_worker._converter.cache_clear()
    try:
        converter = extract_worker._converter(lang)
    finally:
        extract_worker._converter.cache_clear()
    expected = {"Rec.lang_type": lang} if lang else {}
    if cuda:
        expected["EngineConfig.onnxruntime.use_cuda"] = True
    for fmt in (InputFormat.PDF, InputFormat.IMAGE):
        options = converter.format_to_options[fmt].pipeline_options.ocr_options
        assert options.rapidocr_params == expected
    assert len(preloaded) == cuda
```

- [ ] **Step 2: Run it to see it fail**

Run: `uv run --locked pytest tests/rag/test_cuda.py -q -k ocr`
Expected: the two CUDA cases fail and the two CPU cases pass.

- [ ] **Step 3: Implement `_cuda_ocr_params()` and use it in `_converter`**

It imports `onnxruntime` inside the function. When `get_available_providers()` lists `CUDAExecutionProvider`, it calls `onnxruntime.preload_dlls()` and returns the option. Both `RapidOcrOptions` calls get the result in `rapidocr_params`, next to `Rec.lang_type` when a language is set. Its docstring gives the two reasons from the design: docling doesn't set this option, and setting it without the provider makes RapidOCR log warnings.

- [ ] **Step 4: Update the documents**

- Architecture spec, "Embeddings pin", one sentence more: "With a CUDA device, both models run in fp16, and OCR runs on the GPU when the installed ONNX Runtime offers it."
- README, "NVIDIA GPU on Linux": embedding, reranking and layout use the card by themselves. For OCR, uninstall `onnxruntime` and install `onnxruntime-gpu` at the version `uv.lock` names, both with `uv pip … --python .venv/bin/python`. Without `--python`, uv can change another environment and OCR silently stays on the CPU. Give a one-line check that prints `get_available_providers()`. Say that `uv sync`, and `uv run` without `--no-sync`, put the CPU package back.

- [ ] **Step 5: Run every check**

The commands are in `AGENTS.md` under Checks.
Expected: all pass, and `git status --short` shows only this task's files.

- [ ] **Step 6: Commit**

```bash
git add services/rag/src/groundly_rag/extraction/extract_worker.py tests/rag/test_cuda.py README.md docs/superpowers/specs/2026-12-09-v2-architecture-design.md
git commit -m "feat: run OCR on the GPU when ONNX Runtime offers CUDA"
```

### Task 3: Check it on a Colab T4

Nothing here is committed. The inputs and scripts from the first test are in `/private/tmp/claude-501/s/338877475074/scratchpad/cuda`: `data.json` (384 texts, 240 pairs), `scan.pdf` (12 pages) with `truth.json`, `trial/course.tgz` (9 files), the MLX reference outputs `mlx_*`, `compare.py` and `bench_ocr.py`. If the folder was cleared, make synthetic inputs of the same size and record the MLX reference on the Mac first.

- [ ] **Step 1: Put the unedited branch on a T4**

`colab new -s groundly-cuda --gpu T4`. Upload the inputs and `git bundle create cuda.bundle origin/main..cuda-tuning`. On the machine, clone the public repository, fetch the bundle, check out the branch, run `uv sync --locked --no-dev`, and swap the ONNX Runtime package as the README says. Start long jobs detached and read their log: `colab ssh` hung last time.
Expected: `git rev-parse HEAD` matches the branch, `git status --short` is empty, and the README's check lists `CUDAExecutionProvider`.

- [ ] **Step 2: Index the course on the GPU**

A `sitecustomize.py` on `PYTHONPATH`, outside the repository, wraps `onnxruntime.InferenceSession` in the extraction worker only (`"groundly_rag.extraction.extract_worker" in sys.orig_argv`) and writes each session's `get_providers()` to a file. Sample `nvidia-smi --query-gpu=memory.used` twice a second.
Expected: 9 indexed, 0 failed, and every session lists `CUDAExecutionProvider` first. Record the time and the peak memory.

- [ ] **Step 3: Index it again with the GPU hidden**

Stop Groundly, start it with `CUDA_VISIBLE_DEVICES=""`, run `groundly remove` on the subject so the extraction cache goes too, then index. It takes about 4 minutes.
Expected: 9 indexed, 0 failed, and no session lists `CUDAExecutionProvider`.

- [ ] **Step 4: Compare the models with MLX**

Run `BgeM3Embedder.encode_stream` on the 384 texts and `BgeReranker.compute_score` on the 20 groups of 12 pairs, through the product's classes. Compare with `compare.py`.
Expected: dense cosine at least 0.9997, the same sparse top 10 for every text, the same rerank top 5 in 20 of 20, and no score more than 0.026 apart.

- [ ] **Step 5: Check OCR accuracy**

Run `bench_ocr.py` with the arm `asis`, which goes through the product's `_converter`. Point `HF_HUB_CACHE` and `GROUNDLY_DOCLING` at the installed docling folder and set `HF_HUB_OFFLINE=1`.
Expected: word F1 of at least 0.9163, the CPU's result on the same file and versions.

- [ ] **Step 6: Stop the machine and write the PR text**

`colab stop -s groundly-cuda`, then check that `colab sessions` lists nothing of ours. The PR text gives each result, the times, the peak memory and what wasn't checked: a small card, several cards, real course files. If a check fails, the PR waits for a fix or for Paul's decision.

## After the tasks

Ask Paul before pushing and opening the PR. At PR completion, run `/review` once with all ten reviewers. The Colab script gets its own design after this.
