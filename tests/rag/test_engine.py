"""bge-m3 engine tests: MLX XLM-R forward, lazy embedder lifecycle, output validation,
and MLX-vs-torch numerical tolerance on the fixture corpus."""

import builtins
import subprocess
import sys
import time
import weakref
from contextlib import closing
from pathlib import Path

import groundly_rag.embedding.embeddings as embeddings_mod
import numpy as np
import pytest
from groundly_rag.embedding import mlx_xlmr
from groundly_rag.embedding.embeddings import (
    BgeM3Embedder,
    LazyModel,
    ModelDownloadError,
    ModelOutputError,
    validate_dense_row,
    validate_sparse_map,
)
from groundly_rag.embedding.mlx_xlmr import (
    CACHE_LIMIT_BYTES,
    MlxBgeM3,
    MlxReranker,
    _load,
    forward,
    forward_padded,
    mlx_available,
    pack_groups,
)
from groundly_rag.extraction.extract import SubprocessExtractor
from groundly_rag.models.catalog import catalog
from groundly_rag.models.store import ModelMissing, ModelStore, default_store
from groundly_rag.pins import EMBEDDING_DIM, EMBEDDING_MODEL

CORPUS = Path(__file__).parents[1] / "fixtures" / "corpus"

needs_mlx = pytest.mark.skipif(not mlx_available(), reason="MLX needs Apple Silicon")


def test_pack_groups_respects_the_budget_and_keeps_order():
    assert pack_groups([600, 400, 30, 2000, 10], budget=1024) == [[0, 1], [2], [3], [4]]
    assert pack_groups([], budget=1024) == []


def test_mlx_is_unavailable_when_metal_cannot_evaluate(monkeypatch):
    """A Metal that imports but cannot eval must fall back to torch, not fail every search."""
    pytest.importorskip("mlx.core")
    import mlx.core as mx

    def broken(*a, **k):
        raise RuntimeError("no Metal device")

    monkeypatch.setattr(mx, "eval", broken)
    mlx_available.cache_clear()
    try:
        assert mlx_available() is False
    finally:
        mlx_available.cache_clear()


def test_importing_the_embedding_layer_loads_no_framework():
    """Spawn stays cheap: the embedder and MLX modules import neither MLX nor torch."""
    code = (
        "import sys, groundly_rag.embedding.embeddings, groundly_rag.embedding.mlx_xlmr;"
        "bad = [m for m in ('mlx.core', 'torch', 'FlagEmbedding', 'sentence_transformers')"
        " if m in sys.modules]; print(bad); sys.exit(bool(bad))"
    )
    proc = subprocess.run([sys.executable, "-c", code], check=False, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def _tiny_weights(layers: int, hidden: int, vocab: int) -> dict:
    """A random XLM-R with bge-m3's key names."""
    import mlx.core as mx

    rng = np.random.default_rng(0)

    def t(*shape, scale=0.1):
        return mx.array((rng.standard_normal(shape) * scale).astype(np.float16))

    def ln(p):
        return {p + ".weight": mx.ones((hidden,), mx.float16), p + ".bias": t(hidden)}

    def lin(p, out, inp):
        return {p + ".weight": t(out, inp), p + ".bias": t(out)}

    w = {
        "embeddings.word_embeddings.weight": t(vocab, hidden),
        "embeddings.position_embeddings.weight": t(64, hidden),
        "embeddings.token_type_embeddings.weight": t(1, hidden),
        **ln("embeddings.LayerNorm"),
    }
    for i in range(layers):
        p = f"encoder.layer.{i}"
        for name in ("query", "key", "value"):
            w |= lin(f"{p}.attention.self.{name}", hidden, hidden)
        w |= lin(f"{p}.attention.output.dense", hidden, hidden)
        w |= ln(f"{p}.attention.output.LayerNorm")
        w |= lin(f"{p}.intermediate.dense", 4 * hidden, hidden)
        w |= lin(f"{p}.output.dense", hidden, 4 * hidden)
        w |= ln(f"{p}.output.LayerNorm")
    return w


@needs_mlx
def test_packed_forward_equals_one_input_per_pass():
    w = _tiny_weights(layers=2, hidden=32, vocab=50)
    a, b = [0, 5, 7, 2], [0, 9, 2]
    packed = np.array(forward(w, a + b, [4, 3], heads=2))
    alone = np.concatenate(
        [np.array(forward(w, a, [4], heads=2)), np.array(forward(w, b, [3], heads=2))]
    )
    assert packed.shape == (7, 32)
    assert np.allclose(packed, alone, atol=1e-2)


@needs_mlx
def test_load_mmaps_word_embeddings_from_safetensors_and_matches_mx_weights(tmp_path):
    from safetensors.numpy import save_file

    w_mx = _tiny_weights(layers=2, hidden=32, vocab=50)
    path = tmp_path / "model.safetensors"
    save_file({k: np.array(v) for k, v in w_mx.items()}, path)

    w_mmap = _load(path)
    assert isinstance(w_mmap["embeddings.word_embeddings.weight"], np.memmap)
    out_mmap = np.array(forward(w_mmap, [0, 5, 7, 2], [4], heads=2))
    out_mx = np.array(forward(w_mx, [0, 5, 7, 2], [4], heads=2))
    assert np.array_equal(out_mmap, out_mx)


def test_cache_limit_is_256_mib():
    assert CACHE_LIMIT_BYTES == 1 << 28


@needs_mlx
def test_padded_forward_equals_one_input_per_pass():
    w = _tiny_weights(layers=2, hidden=32, vocab=50)
    a, b = [0, 5, 7, 2], [0, 9, 2]
    cls_batched = np.array(forward_padded(w, [a, b], heads=2))
    cls_a = np.array(forward(w, a, [4], heads=2))[0]
    cls_b = np.array(forward(w, b, [3], heads=2))[0]
    assert cls_batched.shape == (2, 32)
    assert np.allclose(cls_batched[0], cls_a, atol=1e-2)
    assert np.allclose(cls_batched[1], cls_b, atol=1e-2)


def _tiny_tok():
    from tokenizers import Tokenizer, models, pre_tokenizers

    vocab = {
        "<s>": 0,
        "<pad>": 1,
        "</s>": 2,
        "<unk>": 3,
        **{f"w{i}": i + 4 for i in range(46)},
    }
    tok = Tokenizer(models.WordLevel(vocab, unk_token="<unk>"))
    tok.pre_tokenizer = pre_tokenizers.Whitespace()
    tok.no_truncation()
    tok.no_padding()
    return tok


@needs_mlx
def test_mlx_bge_m3_encode_sparse_mask_drops_special_ids_and_nonpositive_weights(monkeypatch):
    import mlx.core as mx

    rng = np.random.default_rng(2)
    w = _tiny_weights(layers=2, hidden=32, vocab=50)
    tok = _tiny_tok()
    tok.enable_truncation(512)

    embedder = object.__new__(MlxBgeM3)
    embedder._w = w
    embedder._sparse_w = mx.array((rng.standard_normal((1, 32)) * 0.5).astype(np.float16))
    embedder._sparse_b = mx.array([0.25], mx.float16)
    embedder._tok = tok

    monkeypatch.setattr(
        mlx_xlmr,
        "forward",
        lambda weights, ids, lens, heads=2: forward(weights, ids, lens, heads=2),
    )

    empty = embedder.encode([])
    assert empty["dense_vecs"].shape == (0, 32) and empty["lexical_weights"] == []

    out = embedder.encode(["<s> w4 w4 <unk> w5 </s>", "w6 unknown_word w7"])
    assert out["dense_vecs"].shape == (2, 32)
    norms = np.linalg.norm(out["dense_vecs"], axis=1)
    assert np.allclose(norms, 1.0, atol=1e-5)
    for weights in out["lexical_weights"]:
        assert all(tid > 3 and wt > 0.0 for tid, wt in weights.items())


def _installed_store(root: Path, name: str, *, mlx: bool) -> tuple[ModelStore, Path]:
    specs = catalog(mlx=mlx)
    folder = root / name / specs[name].folder
    folder.mkdir(parents=True, exist_ok=True)
    return ModelStore(root, specs, []), folder


def test_bge_m3_load_wraps_construction_failure_in_model_download_error(monkeypatch, tmp_path):
    store, _ = _installed_store(tmp_path, "bge-m3", mlx=False)
    monkeypatch.setattr(embeddings_mod, "mlx_available", lambda: False)

    real_import = builtins.__import__

    def fail_flagembedding_import(name, *a, **k):
        if name == "FlagEmbedding":
            raise RuntimeError("boom")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fail_flagembedding_import)

    with pytest.raises(ModelDownloadError) as exc_info, BgeM3Embedder(store)._use():
        pass
    assert EMBEDDING_MODEL in str(exc_info.value)


def test_build_uses_mlx_when_available(monkeypatch, tmp_path):
    store, model_dir = _installed_store(tmp_path, "bge-m3", mlx=True)
    monkeypatch.setattr(embeddings_mod, "mlx_available", lambda: True)
    built = []
    monkeypatch.setattr(embeddings_mod, "MlxBgeM3", lambda *a, **k: built.append(a) or "mlx-model")
    with BgeM3Embedder(store)._use() as model:
        assert model == "mlx-model"
    assert built == [(model_dir, model_dir / "tokenizer.json")]


def test_build_wraps_an_mlx_load_failure_in_model_download_error(monkeypatch, tmp_path):
    store, _ = _installed_store(tmp_path, "bge-m3", mlx=True)
    monkeypatch.setattr(embeddings_mod, "mlx_available", lambda: True)

    def fail(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(embeddings_mod, "MlxBgeM3", fail)
    with pytest.raises(ModelDownloadError, match="boom"), BgeM3Embedder(store)._use():
        pass


def test_bge_m3_raises_model_missing_when_not_installed(tmp_path):
    store = ModelStore(tmp_path, catalog(mlx=False), [])
    with pytest.raises(ModelMissing, match="bge-m3 is not installed"), BgeM3Embedder(store)._use():
        pass


class _Weights:
    """Stand-in weights; a class instance so a weakref can watch it die."""


class _CountingModel(LazyModel):
    """A LazyModel with stand-in weights, counting how often it builds."""

    def __init__(self, idle_seconds: float = 600) -> None:
        super().__init__(idle_seconds)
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
    """A long-lived process gives the memory back once the model sits unused, and the next
    call loads it again transparently."""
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
    """A use longer than the window keeps its model, and the window starts when it ends."""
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
    assert timer is not None
    with model._use() as weights:
        pass
    assert model._timer is timer
    ref, weights_ref = weakref.ref(model), weakref.ref(weights)
    del model, weights
    assert ref() is None and weights_ref() is None
    timer.cancel()


def test_lazy_model_treats_huge_idle_seconds_as_disabled() -> None:
    model = _CountingModel(idle_seconds=9223372036854775807)
    with model._use():
        pass
    assert model._timer is None
    assert model.loaded is True
    model.unload()


class _FakeBackend:
    def __init__(self, fn):
        self._fn = fn

    def encode(self, texts, batch_size=1, return_dense=True, return_sparse=True):
        return self._fn(texts)


def _embedder_with_backend(fn) -> BgeM3Embedder:
    emb = BgeM3Embedder(ModelStore(Path("/unused"), {}, []))
    emb._model = _FakeBackend(fn)
    return emb


def _unit_row(val: float = 0.0) -> np.ndarray:
    row = np.zeros(EMBEDDING_DIM, dtype=np.float32)
    row[0] = val
    return row


def test_model_output_error_is_value_error():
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
    texts = ["alpha", "beta"]
    emb = _embedder_with_backend(bad_fn)
    with pytest.raises(ModelOutputError):
        emb.encode(texts)
    with pytest.raises(ModelOutputError):
        list(emb.encode_stream(texts, batch_size=2))


def test_encode_empty_validates_alignment():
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
        assert emb._model is weights, "idle timer unloaded model while encode_stream was active"

    # Early exit via closing() must decrement _users immediately
    assert emb._users == 0
    emb.unload()


def test_validate_dense_row_and_sparse_map_reject_complex_values():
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


def test_a_zero_window_never_unloads():
    model = _CountingModel(idle_seconds=0)
    assert model.loaded is False
    with model._use():
        assert model.loaded is True
    assert model._timer is None
    assert model.loaded is True
    model.unload()
    assert model.loaded is False


def _top10(weights: dict[int, float]) -> list[int]:
    return [tid for tid, _ in sorted(weights.items(), key=lambda kv: (-kv[1], kv[0]))[:10]]


def _same_top10(a: dict[int, float], b: dict[int, float], tie: float = 1.1e-3) -> bool:
    """Top-10 token ids match, except near-ties within `tie` of the other side's 10th weight."""
    top_a, top_b = _top10(a), _top10(b)
    tenth_a = a[top_a[-1]] if len(top_a) == 10 else 0.0
    tenth_b = b[top_b[-1]] if len(top_b) == 10 else 0.0
    return all(
        abs(b.get(t, 0.0) - tenth_b) <= tie and (len(top_b) == 10 or a[t] <= tie)
        for t in set(top_a) - set(top_b)
    ) and all(
        abs(a.get(t, 0.0) - tenth_a) <= tie and (len(top_a) == 10 or b[t] <= tie)
        for t in set(top_b) - set(top_a)
    )


@pytest.mark.slow
@needs_mlx
def test_mlx_and_torch_agree_within_tolerance_on_the_fixture_corpus(docling_models):
    from FlagEmbedding import BGEM3FlagModel

    corpus_files = sorted(p for p in CORPUS.rglob("*") if p.is_file() and p.name != "expected.json")
    texts: list[str] = []
    with SubprocessExtractor(docling=docling_models) as extractor:
        for path in corpus_files:
            texts.extend(chunk.text for chunk in extractor.extract(path).chunks)
    assert texts

    mlx_store = default_store(Path.home() / ".cache" / "groundly-tests")
    mlx_store.ensure(["bge-m3"])
    mlx_dir = mlx_store.path("bge-m3")

    torch_store = ModelStore(
        Path.home() / ".cache" / "groundly-tests" / "models-torch",
        catalog(mlx=False),
        [sys.executable, "-m", "groundly_rag.models.fetch", "--engine", "torch"],
    )
    torch_store.ensure(["bge-m3"])
    torch_dir = torch_store.path("bge-m3")

    mlx_model = MlxBgeM3(mlx_dir, mlx_dir / "tokenizer.json")
    torch_model = BGEM3FlagModel(str(torch_dir), use_fp16=True)

    mlx_out = mlx_model.encode(texts)
    torch_out = torch_model.encode(texts, batch_size=1, return_dense=True, return_sparse=True)

    cosines = [
        float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))
        for a, b in zip(mlx_out["dense_vecs"], torch_out["dense_vecs"], strict=True)
    ]
    assert min(cosines) >= 0.9997

    for m_sp, t_sp in zip(mlx_out["lexical_weights"], torch_out["lexical_weights"], strict=True):
        assert _same_top10(m_sp, {int(k): float(v) for k, v in t_sp.items()})


@needs_mlx
def test_mlx_reranker_compute_score_batches_over_32_pairs_dedups_queries_and_preserves_order(
    monkeypatch,
):
    import mlx.core as mx

    rng = np.random.default_rng(1)
    w = _tiny_weights(layers=2, hidden=32, vocab=50)
    w["classifier.dense.weight"] = mx.array(
        (rng.standard_normal((32, 32)) * 0.1).astype(np.float16)
    )
    w["classifier.dense.bias"] = mx.zeros((32,), mx.float16)
    w["classifier.out_proj.weight"] = mx.array(
        (rng.standard_normal((1, 32)) * 0.1).astype(np.float16)
    )
    w["classifier.out_proj.bias"] = mx.zeros((1,), mx.float16)

    raw_tok = _tiny_tok()
    encode_batch_lengths = []

    class _SpyTokenizer:
        def encode_batch(self, texts, add_special_tokens=False):
            encode_batch_lengths.append(len(texts))
            return raw_tok.encode_batch(texts, add_special_tokens=add_special_tokens)

    reranker = object.__new__(MlxReranker)
    reranker._w = w
    reranker._tok = _SpyTokenizer()

    assert reranker.compute_score([]) == []

    batch_sizes = []
    real_forward_padded = mlx_xlmr.forward_padded

    def spy_forward_padded(weights, ids_batch, heads=2):
        batch_sizes.append(len(ids_batch))
        return real_forward_padded(weights, ids_batch, heads=2)

    monkeypatch.setattr(mlx_xlmr, "forward_padded", spy_forward_padded)

    pairs = [
        (
            "w4 w5" if i % 2 == 0 else "w6 w7",
            " ".join(f"w{4 + (j % 20)}" for j in range(1 + (i % 9))),
        )
        for i in range(35)
    ]
    scores = reranker.compute_score(pairs)
    assert encode_batch_lengths[:2] == [2, 35]
    assert batch_sizes == [8, 8, 8, 8, 3]
    single_scores = [reranker.compute_score([pair])[0] for pair in pairs]
    assert np.allclose(scores, single_scores, atol=1e-2)


@pytest.mark.slow
@needs_mlx
def test_mlx_and_torch_rerankers_agree_within_tolerance(docling_models):
    from FlagEmbedding import FlagReranker

    corpus_files = sorted(p for p in CORPUS.rglob("*") if p.is_file() and p.name != "expected.json")
    texts: list[str] = []
    with SubprocessExtractor(docling=docling_models) as extractor:
        for path in corpus_files:
            texts.extend(chunk.text for chunk in extractor.extract(path).chunks)
    extras = [
        "Semaphores use atomic wait and signal operations to coordinate threads.",
        "A mutex lock grants exclusive ownership to the thread that acquires it.",
        "Banker's algorithm checks whether granting a resource request leaves a safe state.",
        "The translation lookaside buffer caches recent virtual-to-physical translations.",
        "Copy-on-write defers duplicating memory pages until one process writes to them.",
        "An inode stores file metadata, permissions, and pointers to disk data blocks.",
    ]
    passages = (texts + extras)[:12]
    assert len(passages) == 12

    query = "circular wait deadlock conditions"
    pairs = [(query, p) for p in passages]

    mlx_store = default_store(Path.home() / ".cache" / "groundly-tests")
    mlx_store.ensure(["bge-reranker-v2-m3"])
    mlx_dir = mlx_store.path("bge-reranker-v2-m3")

    torch_store = ModelStore(
        Path.home() / ".cache" / "groundly-tests" / "models-torch",
        catalog(mlx=False),
        [sys.executable, "-m", "groundly_rag.models.fetch", "--engine", "torch"],
    )
    torch_store.ensure(["bge-reranker-v2-m3"])
    torch_dir = torch_store.path("bge-reranker-v2-m3")

    mlx_model = MlxReranker(mlx_dir, mlx_dir / "tokenizer.json")
    torch_model = FlagReranker(str(torch_dir), use_fp16=False)

    mlx_scores = mlx_model.compute_score(pairs)
    torch_scores = torch_model.compute_score(pairs, batch_size=1)

    diffs = [abs(float(m) - float(t)) for m, t in zip(mlx_scores, torch_scores, strict=True)]
    assert max(diffs) <= 0.026

    mlx_top5 = {
        idx for idx, _ in sorted(enumerate(mlx_scores), key=lambda kv: kv[1], reverse=True)[:5]
    }
    torch_top5 = {
        idx for idx, _ in sorted(enumerate(torch_scores), key=lambda kv: kv[1], reverse=True)[:5]
    }
    assert mlx_top5 == torch_top5
