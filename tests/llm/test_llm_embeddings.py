"""groundly/llm/embeddings.py: lazy bge-m3 embedder. Construction-failure wrapping
mirrors test_llm_rerank.py's pattern for BgeReranker."""

import builtins
import time
import weakref
from pathlib import Path

import pytest

import groundly.llm.embeddings as embeddings_mod
from groundly.core.store import SubjectStore
from groundly.llm.embeddings import EMBEDDING_MODEL, BgeM3Embedder, ModelDownloadError


def test_bge_m3_load_wraps_construction_failure_in_model_download_error(monkeypatch):
    from pathlib import Path

    monkeypatch.setattr("groundly.llm.embeddings.ensure_downloaded", lambda *a, **k: Path("/fake"))
    monkeypatch.setattr("groundly.llm.embeddings.mlx_available", lambda: False)

    real_import = builtins.__import__

    def fail_flagembedding_import(name, *a, **k):
        if name == "FlagEmbedding":
            raise RuntimeError("boom")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fail_flagembedding_import)

    with pytest.raises(ModelDownloadError) as exc_info, BgeM3Embedder()._use():
        pass
    assert EMBEDDING_MODEL in str(exc_info.value)


def test_build_uses_mlx_when_available(monkeypatch):
    monkeypatch.setattr("groundly.llm.embeddings.ensure_downloaded", lambda *a, **k: Path("/fake"))
    monkeypatch.setattr("groundly.llm.embeddings.mlx_available", lambda: True)
    monkeypatch.setattr("groundly.llm.embeddings.ensure_converted", lambda *a, **k: Path("/conv"))
    built = []
    monkeypatch.setattr(
        "groundly.llm.embeddings.MlxBgeM3", lambda *a, **k: built.append(a) or "mlx-model"
    )
    with BgeM3Embedder()._use() as model:
        assert model == "mlx-model"
    assert built == [(Path("/conv"), Path("/fake/tokenizer.json"))]


def test_build_wraps_an_mlx_load_failure_in_model_download_error(monkeypatch):
    monkeypatch.setattr("groundly.llm.embeddings.ensure_downloaded", lambda *a, **k: Path("/fake"))
    monkeypatch.setattr("groundly.llm.embeddings.mlx_available", lambda: True)

    def fail(*a, **k):
        raise ModelDownloadError("converting bge-m3 weights failed: boom")

    monkeypatch.setattr("groundly.llm.embeddings.ensure_converted", fail)
    with pytest.raises(ModelDownloadError, match="boom"), BgeM3Embedder()._use():
        pass


def test_shared_embedder_is_a_process_singleton_used_by_vector_retriever_default(monkeypatch):
    """One resident bge-m3 model shared by every default production call site, not a
    fresh instance per retriever or per call, so `search` and the verifier's re-retrieval
    never hold duplicate GB-scale models in one process."""
    from groundly.retrieval.vector import VectorRetriever

    monkeypatch.setattr(embeddings_mod, "_shared", None)
    fake_instance = object()
    monkeypatch.setattr(embeddings_mod, "BgeM3Embedder", lambda: fake_instance)

    first = embeddings_mod.shared_embedder()
    second = embeddings_mod.shared_embedder()
    assert first is second is fake_instance

    store = SubjectStore(Path("/nonexistent/store.db"))
    retriever = VectorRetriever(store, rerank=False, top_k=1)
    assert retriever.embedder is fake_instance


class _Weights:
    """Stand-in weights; a class instance so a weakref can watch it die."""


class _CountingModel(embeddings_mod.LazyModel):
    """A LazyModel with stand-in weights, counting how often it builds."""

    def __init__(self) -> None:
        super().__init__()
        self.builds = 0

    def _build(self):
        self.builds += 1
        return _Weights()


def _wait_until_dead(ref: weakref.ref) -> None:
    deadline = time.monotonic() + 5
    while ref() is not None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert ref() is None, "weights still alive after the idle window"


def test_lazy_model_drops_its_weights_after_the_idle_window_and_reloads_on_next_use():
    """A long-lived process (`groundly start`, a host's stdio server) gives the memory
    back once the model sits unused, and the next call loads it again transparently."""
    model = _CountingModel()
    model.idle_seconds = 0.05
    with model._use() as weights:
        ref = weakref.ref(weights)
    del weights
    _wait_until_dead(ref)

    with model._use():
        pass
    assert model.builds == 2
    model.unload()


def test_lazy_model_counts_the_idle_window_from_the_end_of_a_use():
    """A use longer than the window (a big index run) keeps its model, and the window
    starts when it ends: dropping it mid-use would free the weights into the device
    cache only after unload() had already emptied it, stranding GBs there."""
    model = _CountingModel()
    model.idle_seconds = 0.05
    with model._use() as weights:
        time.sleep(0.2)
        assert model._model is weights, "unloaded while in use"
        ref = weakref.ref(weights)
    del weights
    _wait_until_dead(ref)
    assert model.builds == 1


def test_lazy_model_keeps_its_weights_while_in_use():
    model = _CountingModel()
    with model._use() as first, model._use() as second:
        assert first is second
        model.unload()  # refused: in use
        assert model._model is first
    assert model.builds == 1
    model.unload()
    assert model._model is None


def test_lazy_model_keeps_one_timer_and_never_pins_a_dropped_model():
    """Uses reuse one idle timer instead of a thread each, and the pending timer holds the
    model only weakly: a model its owner drops is freed at once, weights and all."""
    model = _CountingModel()
    with model._use():
        pass
    timer = model._timer
    with model._use() as weights:
        pass
    assert model._timer is timer
    ref, weights_ref = weakref.ref(model), weakref.ref(weights)
    del model, weights
    assert ref() is None and weights_ref() is None
    timer.cancel()


class _FakeBackend:
    def __init__(self, fn):
        self._fn = fn

    def encode(self, texts, batch_size=1, return_dense=True, return_sparse=True):
        return self._fn(texts)


def _embedder_with_backend(fn) -> BgeM3Embedder:
    emb = BgeM3Embedder()
    emb._model = _FakeBackend(fn)
    return emb


def _unit_row(val: float = 0.0):
    import numpy as np

    from groundly.core.manifest import EMBEDDING_DIM

    row = np.zeros(EMBEDDING_DIM, dtype=np.float32)
    row[0] = val
    return row


def test_model_output_error_is_value_error():
    from groundly.llm.embeddings import ModelOutputError

    assert issubclass(ModelOutputError, ValueError)


@pytest.mark.parametrize(
    "bad_fn",
    [
        # short dense rows
        lambda texts: {
            "dense_vecs": [_unit_row(1.0)][: max(0, len(texts) - 1)],
            "lexical_weights": [{1: 1.0} for _ in texts],
        },
        # extra dense rows
        lambda texts: {
            "dense_vecs": [_unit_row(1.0) for _ in range(len(texts) + 1)],
            "lexical_weights": [{1: 1.0} for _ in texts],
        },
        # short sparse maps
        lambda texts: {
            "dense_vecs": [_unit_row(1.0) for _ in texts],
            "lexical_weights": [{1: 1.0}][: max(0, len(texts) - 1)],
        },
        # extra sparse maps
        lambda texts: {
            "dense_vecs": [_unit_row(1.0) for _ in texts],
            "lexical_weights": [{1: 1.0} for _ in range(len(texts) + 1)],
        },
        # wrong dimension
        lambda texts: {
            "dense_vecs": [[1.0, 2.0] for _ in texts],
            "lexical_weights": [{1: 1.0} for _ in texts],
        },
        # non-finite dense (NaN)
        lambda texts: {
            "dense_vecs": [_unit_row(float("nan")) for _ in texts],
            "lexical_weights": [{1: 1.0} for _ in texts],
        },
        # non-finite dense (inf)
        lambda texts: {
            "dense_vecs": [_unit_row(float("inf")) for _ in texts],
            "lexical_weights": [{1: 1.0} for _ in texts],
        },
        # non-finite sparse weight
        lambda texts: {
            "dense_vecs": [_unit_row(1.0) for _ in texts],
            "lexical_weights": [{1: float("nan")} for _ in texts],
        },
        # malformed sparse token id (bool / float / non-int)
        lambda texts: {
            "dense_vecs": [_unit_row(1.0) for _ in texts],
            "lexical_weights": [{"not-an-int": 1.0} for _ in texts],
        },
        lambda texts: {
            "dense_vecs": [_unit_row(1.0) for _ in texts],
            "lexical_weights": [{True: 1.0} for _ in texts],
        },
        lambda texts: {
            "dense_vecs": [_unit_row(1.0) for _ in texts],
            "lexical_weights": [{1.5: 1.0} for _ in texts],
        },
    ],
)
def test_encode_and_encode_stream_reject_malformed_model_outputs(bad_fn):
    from groundly.llm.embeddings import ModelOutputError

    texts = ["alpha", "beta"]
    emb = _embedder_with_backend(bad_fn)
    with pytest.raises(ModelOutputError):
        emb.encode(texts)
    with pytest.raises(ModelOutputError):
        list(emb.encode_stream(texts, batch_size=2))


def test_encode_empty_validates_alignment():
    import numpy as np

    from groundly.core.manifest import EMBEDDING_DIM
    from groundly.llm.embeddings import ModelOutputError

    ok = _embedder_with_backend(
        lambda _texts: {
            "dense_vecs": np.zeros((0, EMBEDDING_DIM), dtype=np.float32),
            "lexical_weights": [],
        }
    )
    assert ok.encode([]) == ([], [])

    extra = _embedder_with_backend(
        lambda _texts: {"dense_vecs": [_unit_row(1.0)], "lexical_weights": [{1: 1.0}]}
    )
    with pytest.raises(ModelOutputError):
        extra.encode([])


def test_encode_stream_validates_per_batch_with_numpy_rows_and_late_failure():
    import numpy as np

    from groundly.core.manifest import EMBEDDING_DIM
    from groundly.llm.embeddings import ModelOutputError

    seen_batches: list[list[str]] = []

    def batch_fn(batch: list[str]):
        seen_batches.append(list(batch))
        if len(seen_batches) == 1:
            return {
                "dense_vecs": np.stack([_unit_row(1.0) for _ in batch]),
                "lexical_weights": [{1: 0.5} for _ in batch],
            }
        # Late failure in second batch: valid first row, non-finite second row
        bad = _unit_row(float("nan"))
        return {
            "dense_vecs": np.stack([_unit_row(1.0), bad]),
            "lexical_weights": [{1: 0.5}, {1: 0.5}],
        }

    emb = _embedder_with_backend(batch_fn)
    stream = emb.encode_stream(["a", "b", "c", "d"], batch_size=2)
    first_vec, first_sp = next(stream)
    assert isinstance(first_vec, np.ndarray) and first_vec.shape == (EMBEDDING_DIM,)
    assert first_sp == {1: 0.5}
    assert len(seen_batches) == 1  # second batch not evaluated yet

    second_vec, _ = next(stream)
    assert isinstance(second_vec, np.ndarray)
    with pytest.raises(ModelOutputError):
        list(stream)
    assert emb._users == 0


def test_encode_stream_idle_timer_does_not_unload_while_iterator_active_and_closing_releases_user():
    from contextlib import closing

    import numpy as np

    seen_idle = False

    def fn(batch):
        return {
            "dense_vecs": np.stack([_unit_row(1.0) for _ in batch]),
            "lexical_weights": [{1: 0.5} for _ in batch],
        }

    emb = _embedder_with_backend(fn)
    emb.idle_seconds = 0.05
    weights = emb._model

    with closing(emb.encode_stream(["a", "b", "c"], batch_size=1)) as stream:
        next(stream)
        assert emb._users == 1
        # Trigger an idle timer manually while the iterator is active
        emb._last_end = time.monotonic() - 1.0
        emb._arm(0.01)
        time.sleep(0.08)
        seen_idle = emb._model is weights
        assert seen_idle, "idle timer unloaded model while encode_stream iterator was active"

    # Early exit via closing() must decrement _users immediately
    assert emb._users == 0
    emb.unload()


def test_explicit_embedder_injection_does_not_populate_shared_singleton(monkeypatch, subject):
    from groundly.core.paths import subject_dir
    from groundly.core.store import SubjectStore
    from groundly.core.subject import Subject
    from groundly.ingestion.pipeline import IngestionPipeline
    from groundly.retrieval.vector import VectorRetriever

    monkeypatch.setattr(embeddings_mod, "_shared", None)
    custom_emb = _embedder_with_backend(lambda texts: {"dense_vecs": [], "lexical_weights": []})

    IngestionPipeline(subject=Subject(subject), embedder=custom_emb)
    VectorRetriever(
        SubjectStore(subject_dir(subject) / "store.db"), embedder=custom_emb, rerank=False
    )
    assert embeddings_mod._shared is None


def test_validate_dense_row_and_sparse_map_reject_complex_values():
    import numpy as np

    from groundly.core.manifest import EMBEDDING_DIM
    from groundly.llm.embeddings import (
        ModelOutputError,
        validate_dense_row,
        validate_sparse_map,
    )

    for dtype in (np.complex64, np.complex128):
        arr = np.ones(EMBEDDING_DIM, dtype=dtype)
        for as_numpy in (False, True):
            with pytest.raises(ModelOutputError):
                validate_dense_row(arr, expected_dim=EMBEDDING_DIM, as_numpy=as_numpy)

    for seq in (
        [1 + 2j] + [0.0] * (EMBEDDING_DIM - 1),
        [np.complex64(1 + 2j)] + [0.0] * (EMBEDDING_DIM - 1),
        [np.complex128(1 + 0j)] + [0.0] * (EMBEDDING_DIM - 1),
    ):
        for as_numpy in (False, True):
            with pytest.raises(ModelOutputError):
                validate_dense_row(seq, expected_dim=EMBEDDING_DIM, as_numpy=as_numpy)

    for bad_map in ({1: 1 + 2j}, {1: np.complex64(1 + 2j)}, {1: np.complex128(1 + 0j)}):
        with pytest.raises(ModelOutputError):
            validate_sparse_map(bad_map)

    emb_complex_dense = _embedder_with_backend(
        lambda texts: {
            "dense_vecs": np.ones((len(texts), EMBEDDING_DIM), dtype=np.complex64),
            "lexical_weights": [{1: 1.0} for _ in texts],
        }
    )
    with pytest.raises(ModelOutputError):
        emb_complex_dense.encode(["alpha"])
    with pytest.raises(ModelOutputError):
        list(emb_complex_dense.encode_stream(["alpha"]))

    emb_complex_sparse = _embedder_with_backend(
        lambda texts: {
            "dense_vecs": [_unit_row(1.0) for _ in texts],
            "lexical_weights": [{1: np.complex64(1 + 2j)} for _ in texts],
        }
    )
    with pytest.raises(ModelOutputError):
        emb_complex_sparse.encode(["alpha"])
    with pytest.raises(ModelOutputError):
        list(emb_complex_sparse.encode_stream(["alpha"]))


def test_shared_embedder_synchronizes_concurrent_cold_start(monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(embeddings_mod, "_shared", None)
    builds = 0

    def slow_build():
        nonlocal builds
        time.sleep(0.02)
        builds += 1
        return object()

    monkeypatch.setattr(embeddings_mod, "BgeM3Embedder", slow_build)
    barrier = threading.Barrier(4)

    def get_shared():
        barrier.wait(timeout=2.0)
        return embeddings_mod.shared_embedder()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: get_shared(), range(4)))

    assert builds == 1
    assert len({id(obj) for obj in results}) == 1
