"""bge-m3 embedding: dense (1024-d, normalized) + learned sparse from one forward pass.

Local and key-free, lazy-loaded (never at MCP spawn), resolved at the pinned hf_revision.
The pin is the interchange contract: the same pin means shared vectors transfer as-is.
"""

import gc
import math
import os
import sys
import threading
import time
import weakref
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Literal, overload

import numpy as np
from groundly_telemetry import traced

from groundly_rag.embedding.mlx_xlmr import MlxBgeM3, mlx_available
from groundly_rag.pins import EMBEDDING_DIM, EMBEDDING_MODEL

if TYPE_CHECKING:
    from groundly_rag.models.store import ModelStore

# Silence transformers' advisory warnings. The env var, not logging.setLevel: transformers
# resets its logger level on first (lazy) import, while the env var is read per call.
os.environ.setdefault("TRANSFORMERS_NO_ADVISORY_WARNINGS", "1")

SparseWeights = dict[int, float]


class ModelDownloadError(Exception):
    """Loading or initializing a model failed; callers map this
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


# One lock for every LazyModel, so device cleanup never overlaps a load or the start of a
# use of any model. Reentrant: a finalized `encode_stream` generator ends its use under it.
_lock = threading.RLock()
_active = 0  # uses in progress across every LazyModel
# threading.Event.wait overflows C time types on huge 64-bit TOML ints; treat >10y as disabled.
_MAX_TIMER_SECONDS = 365 * 86400 * 10  # 315_360_000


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

    model_name: str | None = None

    def __init__(self, idle_seconds: float = 600) -> None:
        self.idle_seconds = idle_seconds
        self._model = None
        self._engine: str | None = None
        self._users = 0
        self._last_end = 0.0
        self._timer: threading.Timer | None = None

    def _engine_name(self) -> str | None:
        return None

    @property
    def loaded(self) -> bool:
        """Whether weights are currently resident, read without locking."""
        return self._model is not None

    def _build(self):
        raise NotImplementedError

    def _arm(self, delay: float) -> None:
        """Start the one idle timer; the caller holds `_lock`."""
        if not (0 < delay <= _MAX_TIMER_SECONDS):
            return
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
                engine = self._engine_name()
                with traced("model load", model=self.model_name, engine=engine):
                    self._model = self._build()
                self._engine = engine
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
                if 0 < self.idle_seconds <= _MAX_TIMER_SECONDS and self._timer is None:
                    # One timer per model, not one thread per use; 0 or huge values never arm a timer.
                    self._arm(self.idle_seconds)

    def _expire(self) -> None:
        """Unload if the model sat unused for the whole window, else wait out the rest."""
        with _lock:
            if self._timer is not threading.current_thread():
                return  # a stale timer: the current one decides
            self._timer = None
            if self._model is None or not (0 < self.idle_seconds <= _MAX_TIMER_SECONDS):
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
            with traced("model unload", model=self.model_name, engine=self._engine):
                self._model = None
                self._engine = None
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


def cuda_available() -> bool:
    """Whether torch sees a CUDA device. Only looks at a torch that is already loaded: on Apple
    Silicon no long-running process imports it."""
    torch = sys.modules.get("torch")
    return torch is not None and torch.cuda.is_available()


def forward_batch() -> int:
    """Inputs per forward pass: texts when embedding, query-passage pairs when reranking. A batch
    is padded to its longest input, and on Apple's MPS that padding costs more than batching
    saves: one input per pass is the fastest there. On CUDA (measured on a T4) four was
    the fastest of 1, 4 and 12 for reranking and as fast as eight for embedding. Larger batches
    lose again: they pad more, and FlagEmbedding runs the longest batch twice to check that it
    fits in memory."""
    return 4 if cuda_available() else 1


class BgeM3Embedder(LazyModel):
    model_name = "bge-m3"

    def __init__(self, models: "ModelStore", idle_seconds: float = 600) -> None:
        super().__init__(idle_seconds)
        self._models = models

    def _engine_name(self) -> str:
        return "mlx" if mlx_available() else "torch"

    def _build(self):
        local = self._models.path("bge-m3")
        try:
            if mlx_available():
                return MlxBgeM3(local, local / "tokenizer.json")
            from FlagEmbedding import BGEM3FlagModel

            return BGEM3FlagModel(str(local), use_fp16=True)
        except Exception as exc:
            raise ModelDownloadError(f"failed to load {EMBEDDING_MODEL}: {exc}") from exc

    def encode(self, texts: list[str]) -> tuple[list[list[float]], list[SparseWeights]]:
        with self._use() as model:
            out = model.encode(
                texts, batch_size=forward_batch(), return_dense=True, return_sparse=True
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
        so slicing caps peak RAM at one batch. Within a slice the model runs forward_batch()
        texts per pass. Dense rows stay numpy fp32, never boxed into list[float];
        sqlite_vec.serialize_float32 takes them directly."""
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        with self._use() as model:
            for start in range(0, len(texts), batch_size):
                batch = texts[start : start + batch_size]
                out = model.encode(
                    batch, batch_size=forward_batch(), return_dense=True, return_sparse=True
                )
                dense_vecs, lexical_weights = _extract_batch_outputs(out, len(batch))
                for vec, weights in zip(dense_vecs, lexical_weights, strict=True):
                    yield (
                        validate_dense_row(vec, expected_dim=EMBEDDING_DIM, as_numpy=True),
                        validate_sparse_map(weights, allow_str_keys=True),
                    )
