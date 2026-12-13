"""bge-m3 embedding: dense (1024-d, normalized) + learned sparse from one forward pass.

Local and key-free, lazy-loaded (never at MCP spawn), resolved at the pinned hf_revision.
The pin is the interchange contract: the same pin means shared vectors transfer as-is.
"""

import gc
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal, overload

import numpy as np

from groundly_rag.embedding.mlx_xlmr import MlxBgeM3, mlx_available
from groundly_rag.pins import (
    EMBEDDING_DIM,
    EMBEDDING_MODEL,
    HF_REVISION,
    RERANKER_HF_REVISION,
    home,
)

# Silence transformers' advisory warnings. The env var, not logging.setLevel: transformers
# resets its logger level on first (lazy) import, while the env var is read per call.
os.environ.setdefault("TRANSFORMERS_NO_ADVISORY_WARNINGS", "1")

SparseWeights = dict[int, float]


class ModelDownloadError(Exception):
    """snapshot_download failed fetching bge-m3 (network/HF error); callers map this
    to a named cause, never a raw traceback."""


class ModelOutputError(ValueError):
    """A model returned misaligned, wrong-dimension, non-finite, or malformed outputs."""


@overload
def validate_dense_row(
    vec: object,
    *,
    expected_dim: int | None = EMBEDDING_DIM,
    as_numpy: Literal[False] = False,
) -> list[float]: ...


@overload
def validate_dense_row(
    vec: object,
    *,
    expected_dim: int | None = EMBEDDING_DIM,
    as_numpy: Literal[True],
) -> np.ndarray: ...


@overload
def validate_dense_row(
    vec: object,
    *,
    expected_dim: int | None = EMBEDDING_DIM,
    as_numpy: bool,
) -> list[float] | np.ndarray: ...


def is_real_numeric_dtype(dtype: np.dtype[Any]) -> bool:
    """Return True only for real integer or floating NumPy dtypes (excluding bool and complex)."""
    return np.issubdtype(dtype, np.integer) or np.issubdtype(dtype, np.floating)


def validate_real_float(value: object, *, type_msg: str, nonfinite_msg: str) -> float:
    """Validate one scalar model output as a finite real float (rejecting bool and complex)."""
    if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)):
        raise ModelOutputError(f"{type_msg}, got {type(value).__name__}")
    out = float(value)
    if not math.isfinite(out):
        raise ModelOutputError(nonfinite_msg)
    return out


def validate_dense_row(
    vec: object,
    *,
    expected_dim: int | None = EMBEDDING_DIM,
    as_numpy: bool = False,
) -> list[float] | np.ndarray:
    """Validate one dense embedding row for 1-D shape, expected dimension, and finiteness."""
    if isinstance(vec, np.ndarray):
        if vec.ndim != 1:
            raise ModelOutputError(f"dense row must be 1-D, got {vec.ndim}-D")
        dim = int(vec.shape[0])
        if dim == 0:
            raise ModelOutputError("dense row must be non-empty")
        if expected_dim is not None and dim != expected_dim:
            raise ModelOutputError(f"dense row dimension {dim} != expected {expected_dim}")
        if not is_real_numeric_dtype(vec.dtype):
            raise ModelOutputError(f"dense row dtype {vec.dtype} is not numeric")
        if not np.isfinite(vec).all():
            raise ModelOutputError("dense row contains non-finite values")
        if as_numpy:
            row = vec.astype(np.float32, copy=False)
            if not np.isfinite(row).all():
                raise ModelOutputError("dense row overflows float32")
            return row
        return [float(x) for x in vec.tolist()]

    if isinstance(vec, (str, bytes, Mapping)) or not isinstance(vec, Sequence):
        raise ModelOutputError(f"dense row must be a 1-D sequence, got {type(vec).__name__}")
    dim = len(vec)
    if dim == 0:
        raise ModelOutputError("dense row must be non-empty")
    if expected_dim is not None and dim != expected_dim:
        raise ModelOutputError(f"dense row dimension {dim} != expected {expected_dim}")
    values = [
        validate_real_float(
            x,
            type_msg="dense row element must be numeric",
            nonfinite_msg="dense row contains non-finite values",
        )
        for x in vec
    ]
    if as_numpy:
        row = np.asarray(values, dtype=np.float32)
        if not np.isfinite(row).all():
            raise ModelOutputError("dense row overflows float32")
        return row
    return values


def validate_sparse_map(weights: object, *, allow_str_keys: bool = False) -> SparseWeights:
    """Validate and normalize one learned-sparse {token_id: weight} mapping."""
    if not isinstance(weights, Mapping):
        raise ModelOutputError(f"sparse weights must be a mapping, got {type(weights).__name__}")
    clean: SparseWeights = {}
    for token_id, weight in weights.items():
        if isinstance(token_id, bool):
            raise ModelOutputError("sparse token_id must be an int, got bool")
        if isinstance(token_id, (int, np.integer)):
            tid = int(token_id)
        elif allow_str_keys and isinstance(token_id, str):
            try:
                tid = int(token_id)
            except ValueError as exc:
                raise ModelOutputError(f"sparse token_id {token_id!r} is not an int") from exc
        else:
            raise ModelOutputError(f"sparse token_id must be an int, got {type(token_id).__name__}")
        clean[tid] = validate_real_float(
            weight,
            type_msg="sparse weight must be numeric",
            nonfinite_msg="sparse weight must be finite",
        )
    return clean


def validate_batch_alignment(
    dense_vecs: object,
    lexical_weights: object,
    expected_count: int,
    *,
    item_label: str = "texts",
) -> tuple[Sequence[object] | np.ndarray, Sequence[object]]:
    """Verify embedder dense/sparse outputs are aligned 2-D/sequence containers."""
    if isinstance(dense_vecs, (str, bytes, Mapping)) or not isinstance(
        dense_vecs, (Sequence, np.ndarray)
    ):
        raise ModelOutputError("embedder dense output must be a sequence or ndarray")
    if isinstance(lexical_weights, (str, bytes, Mapping)) or not isinstance(
        lexical_weights, Sequence
    ):
        raise ModelOutputError("embedder sparse output must be a sequence")
    if isinstance(dense_vecs, np.ndarray) and dense_vecs.ndim != 2:
        raise ModelOutputError(f"embedder dense output must be 2-D, got {dense_vecs.ndim}-D")
    if len(dense_vecs) != expected_count:
        raise ModelOutputError(
            f"embedder returned {len(dense_vecs)} dense rows for {expected_count} {item_label}"
        )
    if len(lexical_weights) != expected_count:
        raise ModelOutputError(
            f"embedder returned {len(lexical_weights)} sparse maps for {expected_count} {item_label}"
        )
    return dense_vecs, lexical_weights


def _extract_batch_outputs(
    out: object, expected_count: int
) -> tuple[Sequence[object] | np.ndarray, Sequence[object]]:
    if not isinstance(out, Mapping) or "dense_vecs" not in out or "lexical_weights" not in out:
        raise ModelOutputError("embedder output missing 'dense_vecs' or 'lexical_weights'")
    return validate_batch_alignment(
        out["dense_vecs"], out["lexical_weights"], expected_count, item_label="texts"
    )


def cached_snapshot(model: str = EMBEDDING_MODEL, revision: str = HF_REVISION) -> Path | None:
    """Return the local snapshot dir if `model`'s weights are already cached, else None.

    Defaults to bge-m3; rerank.py passes the reranker's own (model, revision) pin to
    reuse this same cache-check logic."""
    from huggingface_hub import snapshot_download

    try:
        # a snapshot can exist with only tokenizer files (the extraction
        # worker caches those) — "cached" means the weights are present
        local = snapshot_download(model, revision=revision, local_files_only=True)
    except Exception:  # noqa: BLE001 - any hub failure means "not cached"
        return None
    if not any(
        (Path(local) / name).exists() for name in ("model.safetensors", "pytorch_model.bin")
    ):
        return None
    return Path(local)


def ensure_downloaded(
    model: str = EMBEDDING_MODEL, revision: str = HF_REVISION, force: bool = False
) -> Path:
    """Ensure `model`'s weights are present in the local HF cache; return the snapshot dir.

    force=True skips the cache-hit fast path and always re-fetches — HF's own cache
    dedupes unchanged files, so this re-verifies rather than wiping and refetching.
    """
    from huggingface_hub import snapshot_download

    if not force:
        cached = cached_snapshot(model, revision)
        if cached is not None:
            return cached

    print(f"downloading {model} (one-time) …", file=sys.stderr)
    try:
        local = snapshot_download(model, revision=revision)
    except Exception as exc:
        raise ModelDownloadError(f"failed to download {model}: {exc}") from exc
    return Path(local)


def remove_cached(model: str = EMBEDDING_MODEL) -> None:
    """Delete `model` from the local Hugging Face cache."""
    import shutil

    from huggingface_hub import scan_cache_dir

    for repo in scan_cache_dir().repos:
        if repo.repo_id == model:
            shutil.rmtree(repo.repo_path, ignore_errors=True)


def _run_convert(final: Path, model_label: str, fn_name: str, snapshot: Path) -> Path:
    """Temporary bridge until ModelStore migration: convert weights in a child process."""
    if final.is_dir():
        return final
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f"{final.name}.tmp-", dir=final.parent))
    code = (
        "import sys; from pathlib import Path; "
        f"from groundly_rag.embedding.convert import {fn_name}; "
        f"{fn_name}(Path(sys.argv[1]), Path(sys.argv[2]))"
    )
    print(f"converting {model_label} weights to safetensors (one-time) …", file=sys.stderr)
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code, str(snapshot), str(tmp)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            detail = proc.stderr.strip().splitlines()[-1:] or [f"exit code {proc.returncode}"]
            raise ModelDownloadError(f"converting {model_label} weights failed: {detail[0]}")
        try:
            os.replace(tmp, final)
        except OSError:
            if not final.is_dir():
                raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return final


def ensure_converted(snapshot: Path, revision: str = HF_REVISION) -> Path:
    """Temporary bridge until ModelStore migration: convert bge-m3 weights for MLX."""
    return _run_convert(home() / "models" / f"bge-m3-{revision}", "bge-m3", "main", snapshot)


def ensure_reranker_converted(snapshot: Path, revision: str | None = None) -> Path:
    """Temporary bridge until ModelStore migration: convert reranker weights for MLX."""
    rev = RERANKER_HF_REVISION if revision is None else revision
    return _run_convert(
        home() / "models" / f"bge-reranker-v2-m3-{rev}",
        "bge-reranker-v2-m3",
        "main_reranker",
        snapshot,
    )


# One lock for every LazyModel, so device cleanup never overlaps a load or the start of a
# use of any model. Reentrant: a finalized `encode_stream` generator ends its use under it.
_lock = threading.RLock()
_active = 0  # uses in progress across every LazyModel


def _expire(ref: "weakref.ref[LazyModel]") -> None:
    """Timer callback. Holds only a weak reference, so a dropped model is freed at once
    instead of living on until its timer fires."""
    model = ref()
    if model is not None:
        model._expire()


class LazyModel:
    """A model loaded on first use and dropped `idle_seconds` after its last use ends, so
    a long-lived process (`groundly start`, a host's stdio `groundly mcp`) does not hold
    GBs of weights between study sessions. Subclasses implement `_build()` and reach the
    model only through `with self._use() as model:`."""

    def __init__(self, idle_seconds: float = 600) -> None:
        self.idle_seconds = idle_seconds
        self._model = None
        self._users = 0
        self._last_end = 0.0
        self._timer: threading.Timer | None = None

    @property
    def loaded(self) -> bool:
        """Whether weights are currently resident, read without locking."""
        return self._model is not None

    def _build(self):
        raise NotImplementedError

    def _arm(self, delay: float) -> None:
        """Start the one idle timer; the caller holds `_lock`."""
        self._timer = threading.Timer(delay, _expire, (weakref.ref(self),))
        self._timer.daemon = True  # never keeps a one-shot CLI process alive
        self._timer.start()

    @contextmanager
    def _use(self):
        """Hold the model for one use. The idle window starts when the last use ends, and
        unload() never drops a model in use: freeing weights after the cache was emptied
        would strand them in it."""
        global _active
        with _lock:
            if self._model is None:
                self._model = self._build()
            self._users += 1
            _active += 1
            model = self._model
        try:
            yield model
        finally:
            with _lock:
                self._users -= 1
                _active -= 1
                self._last_end = time.monotonic()
                if self.idle_seconds > 0 and self._timer is None:
                    # One timer per model, not one thread per use; 0 never arms a timer.
                    self._arm(self.idle_seconds)

    def _expire(self) -> None:
        """Unload if the model sat unused for the whole window, else wait out the rest."""
        with _lock:
            if self._timer is not threading.current_thread():
                return  # a stale timer: the current one decides
            self._timer = None
            if self._model is None or self.idle_seconds <= 0:
                return
            if self._users:
                self._arm(self.idle_seconds)
                return
            left = self._last_end + self.idle_seconds - time.monotonic()
            if left > 0:
                self._arm(left)
                return
            self.unload()

    def unload(self) -> None:
        """Drop the weights now and return the freed device memory to the system."""
        with _lock:
            if self._model is None or self._users:
                return  # in use: the end of that use re-arms the timer
            self._model = None
            if _active:
                return  # another model is mid-use; its own unload empties the cache
            gc.collect()
            torch = sys.modules.get("torch")  # imported only when a model runs on torch
            if torch is not None:
                # the caching allocators keep freed blocks until asked; this is what
                # actually shrinks the process
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
                if torch.backends.mps.is_available():
                    torch.mps.empty_cache()
            mlx_core = sys.modules.get("mlx.core")
            if mlx_core is not None:
                mlx_core.clear_cache()


# Inputs per forward pass: texts when embedding, query-passage pairs when reranking. A batch is
# padded to its longest input, and on Apple's MPS that padding costs more than batching saves:
# one input per pass is the fastest there.
# ponytail: one value for every device; CUDA likely prefers larger batches — make it
# per-device once one is measured.
FORWARD_BATCH = 1


class BgeM3Embedder(LazyModel):
    def __init__(self, idle_seconds: float = 600) -> None:
        super().__init__(idle_seconds)

    def _build(self):
        local = ensure_downloaded()
        try:
            if mlx_available():
                return MlxBgeM3(ensure_converted(local), local / "tokenizer.json")
            from FlagEmbedding import BGEM3FlagModel

            return BGEM3FlagModel(str(local), use_fp16=True)
        except Exception as exc:
            raise ModelDownloadError(f"failed to load {EMBEDDING_MODEL}: {exc}") from exc

    def encode(self, texts: list[str]) -> tuple[list[list[float]], list[SparseWeights]]:
        with self._use() as model:
            out = model.encode(
                texts, batch_size=FORWARD_BATCH, return_dense=True, return_sparse=True
            )
        dense_vecs, lexical_weights = _extract_batch_outputs(out, len(texts))
        dense: list[list[float]] = [
            list(validate_dense_row(vec, expected_dim=EMBEDDING_DIM, as_numpy=False))
            for vec in dense_vecs
        ]
        sparse: list[SparseWeights] = [
            validate_sparse_map(weights, allow_str_keys=True) for weights in lexical_weights
        ]
        return dense, sparse

    def encode_stream(
        self, texts: list[str], batch_size: int = 64
    ) -> Iterator[tuple[np.ndarray, SparseWeights]]:
        """Memory-bounded index path: yield (dense_row, sparse) per text, encoding batch_size
        texts at a time. FlagEmbedding accumulates results for whatever list it is handed,
        so slicing caps peak RAM at one batch. Within a slice the model runs FORWARD_BATCH
        texts per pass. Dense rows stay numpy fp32, never boxed into list[float];
        sqlite_vec.serialize_float32 takes them directly."""
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        with self._use() as model:
            for start in range(0, len(texts), batch_size):
                batch = texts[start : start + batch_size]
                out = model.encode(
                    batch, batch_size=FORWARD_BATCH, return_dense=True, return_sparse=True
                )
                dense_vecs, lexical_weights = _extract_batch_outputs(out, len(batch))
                for vec, weights in zip(dense_vecs, lexical_weights, strict=True):
                    yield (
                        validate_dense_row(vec, expected_dim=EMBEDDING_DIM, as_numpy=True),
                        validate_sparse_map(weights, allow_str_keys=True),
                    )
