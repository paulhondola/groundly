"""groundly_rag.reranker: lazy cross-encoder reranker, validation, OverlapReranker, and conversion."""

import builtins
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import groundly_rag.embedding.convert as convert_mod
import groundly_rag.reranker as reranker_mod
import httpx
import numpy as np
import pytest
from groundly_rag.app import create_app
from groundly_rag.embedder import HashEmbedder
from groundly_rag.embedding.convert import (
    ensure_reranker_converted,
    main_reranker,
    reranker_converted_dir,
)
from groundly_rag.embedding.embeddings import ModelDownloadError, ModelOutputError
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.index_store import IndexStore
from groundly_rag.pins import RERANKER_HF_REVISION, RERANKER_MODEL
from groundly_rag.reranker import BgeReranker, OverlapReranker, shared_reranker, validate_scores
from safetensors import safe_open
from safetensors.numpy import save_file


def test_bge_reranker_exposes_compute_score():
    assert callable(BgeReranker().compute_score)


def test_bge_reranker_does_not_load_model_on_construction(monkeypatch):
    real_import = builtins.__import__

    def must_not_import(name, *a, **k):
        if name == "FlagEmbedding":
            raise AssertionError("FlagEmbedding must not be imported at construction")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", must_not_import)
    BgeReranker()  # must not raise


def test_importing_reranker_loads_no_framework():
    """Spawn stays cheap: importing reranker and convert loads neither MLX nor torch."""
    code = (
        "import sys, groundly_rag.reranker, groundly_rag.embedding.convert;"
        "bad = [m for m in ('mlx.core', 'torch', 'FlagEmbedding', 'sentence_transformers')"
        " if m in sys.modules]; print(bad); sys.exit(bool(bad))"
    )
    proc = subprocess.run([sys.executable, "-c", code], check=False, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_reranker_pin_is_a_hex_revision():
    assert RERANKER_MODEL == "BAAI/bge-reranker-v2-m3"
    assert RERANKER_HF_REVISION == "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"
    assert len(RERANKER_HF_REVISION) == 40
    int(RERANKER_HF_REVISION, 16)  # valid hex sha


def test_bge_reranker_load_wraps_construction_failure_in_model_download_error(monkeypatch):
    monkeypatch.setattr(reranker_mod, "ensure_downloaded", lambda *a, **k: Path("/fake"))
    monkeypatch.setattr(reranker_mod, "mlx_available", lambda: False)

    real_import = builtins.__import__

    def fail_flagembedding_import(name, *a, **k):
        if name == "FlagEmbedding":
            raise RuntimeError("boom")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fail_flagembedding_import)

    with pytest.raises(ModelDownloadError) as exc_info, BgeReranker()._use():
        pass
    assert RERANKER_MODEL in str(exc_info.value)


def test_build_uses_mlx_when_available(monkeypatch):
    monkeypatch.setattr(reranker_mod, "ensure_downloaded", lambda *a, **k: Path("/fake"))
    monkeypatch.setattr(reranker_mod, "mlx_available", lambda: True)
    monkeypatch.setattr(
        reranker_mod, "ensure_reranker_converted", lambda *a, **k: Path("/conv-rer")
    )
    monkeypatch.setattr(reranker_mod, "MlxReranker", lambda *a, **k: ("mlx-model", a))
    with BgeReranker()._use() as model:
        assert model == ("mlx-model", (Path("/conv-rer"), Path("/fake/tokenizer.json")))


def test_build_wraps_reranker_conversion_failure_in_model_download_error(monkeypatch):
    monkeypatch.setattr(reranker_mod, "ensure_downloaded", lambda *a, **k: Path("/fake"))
    monkeypatch.setattr(reranker_mod, "mlx_available", lambda: True)

    def fail(*a, **k):
        raise ModelDownloadError("converting bge-reranker-v2-m3 weights failed: boom")

    monkeypatch.setattr(reranker_mod, "ensure_reranker_converted", fail)
    with pytest.raises(ModelDownloadError, match="boom"), BgeReranker()._use():
        pass


async def test_shared_reranker_is_a_process_singleton_used_by_app_default(tmp_path, monkeypatch):
    """One resident cross-encoder for every reranked search, resolved lazily on first use."""
    monkeypatch.setattr(reranker_mod, "_shared", None)
    builds = 0

    class _StubShared:
        def __init__(self) -> None:
            nonlocal builds
            builds += 1
            self.calls = 0

        def compute_score(self, pairs):
            self.calls += 1
            return [1.0 for _ in pairs]

    monkeypatch.setattr(reranker_mod, "BgeReranker", _StubShared)

    assert shared_reranker() is shared_reranker()
    assert builds == 1

    monkeypatch.setattr(reranker_mod, "_shared", None)
    builds = 0
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "subjects/demo/representations/default/index.db")
    store.replace_file(
        "lec",
        "L/01.pdf",
        "a" * 64,
        [ChunkData(text="deadlock circular wait", heading_path="1", page=1, token_count=3)],
        emb.encode(["deadlock circular wait"]),
    )
    store.close()

    app = create_app(token="t", home=tmp_path, embedder=emb)
    assert builds == 0  # app creation does not resolve shared_reranker()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as client:
        no_rerank = await client.post(
            "/search", json={"subject": "demo", "query": "deadlock", "rerank": False}
        )
        assert no_rerank.status_code == 200
        assert builds == 0  # rerank=False never resolves shared_reranker()

        reranked = await client.post("/search", json={"subject": "demo", "query": "deadlock"})
        assert reranked.status_code == 200
        assert builds == 1
        assert reranker_mod._shared.calls == 1

        again = await client.post("/search", json={"subject": "demo", "query": "deadlock"})
        assert again.status_code == 200
        assert builds == 1
        assert reranker_mod._shared.calls == 2


class _FakeScorer:
    def __init__(self, fn):
        self._fn = fn

    def compute_score(self, pairs, batch_size=1):
        return self._fn(pairs)


def _reranker_with_backend(fn) -> BgeReranker:
    rer = BgeReranker()
    rer._model = _FakeScorer(fn)
    return rer


def test_compute_score_handles_empty_pairs_without_loading(monkeypatch):
    monkeypatch.setattr(
        reranker_mod,
        "ensure_downloaded",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("must not load model for empty pairs")
        ),
    )
    assert BgeReranker().compute_score([]) == []


def test_compute_score_accepts_scalar_for_single_pair_and_preserves_order():
    single = _reranker_with_backend(lambda _pairs: 2.5)
    assert single.compute_score([("q", "p")]) == [2.5]

    multi = _reranker_with_backend(lambda pairs: [float(i) for i in range(len(pairs), 0, -1)])
    assert multi.compute_score([("q", "a"), ("q", "b"), ("q", "c")]) == [3.0, 2.0, 1.0]


@pytest.mark.parametrize(
    "bad_fn",
    [
        # short
        lambda pairs: [1.0][: len(pairs) - 1],
        # extra
        lambda pairs: [1.0] * (len(pairs) + 1),
        # scalar when len(pairs) > 1
        lambda _pairs: 1.0,
        # non-finite (NaN / inf / -inf)
        lambda _pairs: [1.0, float("nan")],
        lambda _pairs: [float("inf"), 1.0],
        lambda _pairs: [1.0, float("-inf")],
        # non-numeric / bool
        lambda _pairs: [True, False],
        lambda _pairs: ["1.0", "2.0"],
    ],
)
def test_compute_score_rejects_malformed_outputs(bad_fn):
    rer = _reranker_with_backend(bad_fn)
    with pytest.raises(ModelOutputError):
        rer.compute_score([("q", "p1"), ("q", "p2")])


def test_compute_score_serializes_concurrent_calls_and_isolates_outputs():
    active = 0
    overlap = False
    guard = threading.Lock()

    def fn(pairs):
        nonlocal active, overlap
        with guard:
            active += 1
            if active > 1:
                overlap = True
        try:
            time.sleep(0.02)
            return [float(len(p)) for _, p in pairs]
        finally:
            with guard:
                active -= 1

    rer = _reranker_with_backend(fn)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [
            pool.submit(rer.compute_score, [("q", "x" * i), ("q", "y" * (i + 1))])
            for i in range(1, 5)
        ]
        results = [f.result() for f in futs]

    assert not overlap
    assert results == [[float(i), float(i + 1)] for i in range(1, 5)]


async def test_explicit_reranker_injection_does_not_populate_shared_singleton(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(reranker_mod, "_shared", None)
    custom = _reranker_with_backend(lambda pairs: [1.0] * len(pairs))
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "subjects/demo/representations/default/index.db")
    store.replace_file(
        "lec",
        "L/01.pdf",
        "a" * 64,
        [ChunkData(text="deadlock circular wait", heading_path="1", page=1, token_count=3)],
        emb.encode(["deadlock circular wait"]),
    )
    store.close()

    app = create_app(token="t", home=tmp_path, embedder=emb, reranker=custom)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as client:
        r = await client.post("/search", json={"subject": "demo", "query": "deadlock"})
        assert r.status_code == 200
    assert reranker_mod._shared is None


def test_validate_scores_and_compute_score_reject_complex_values():
    for scalar in (1 + 2j, np.complex64(1 + 2j), np.array(1 + 2j, dtype=np.complex64)):
        with pytest.raises(ModelOutputError):
            validate_scores(scalar, 1, allow_scalar=True)
        with pytest.raises(ModelOutputError):
            _reranker_with_backend(lambda _pairs, s=scalar: s).compute_score([("q", "p")])

    for bad_seq in (
        np.array([1 + 2j, 3 + 4j], dtype=np.complex64),
        np.array([1 + 0j, 2 + 0j], dtype=np.complex128),
        [1 + 2j, 2.0],
        [np.complex64(1 + 0j), 2.0],
    ):
        with pytest.raises(ModelOutputError):
            validate_scores(bad_seq, 2)
        with pytest.raises(ModelOutputError):
            _reranker_with_backend(lambda _pairs, seq=bad_seq: seq).compute_score(
                [("q", "p1"), ("q", "p2")]
            )

    with pytest.raises(ModelOutputError):
        validate_scores(np.zeros((0,), dtype=np.complex64), 0)


def test_shared_reranker_synchronizes_concurrent_cold_start(monkeypatch):
    monkeypatch.setattr(reranker_mod, "_shared", None)
    builds = 0

    def slow_build():
        nonlocal builds
        time.sleep(0.02)
        builds += 1
        return object()

    monkeypatch.setattr(reranker_mod, "BgeReranker", slow_build)
    barrier = threading.Barrier(4)

    def get_shared():
        barrier.wait(timeout=2.0)
        return shared_reranker()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: get_shared(), range(4)))

    assert builds == 1
    assert len({id(obj) for obj in results}) == 1


def test_overlap_reranker_scores_lowercase_word_fraction():
    rer = OverlapReranker()
    assert rer.compute_score([]) == []
    scores = rer.compute_score(
        [
            ("Page Fault", "A page fault occurs on a missing page."),
            ("Page Fault", "Round-robin scheduling quantum."),
            ("alpha beta", "Only ALPHA is here."),
            ("", "anything"),
        ]
    )
    assert scores == pytest.approx([1.0, 0.0, 0.5, 0.0])


def test_reranker_converted_dir_and_main_reranker_convert_f16(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    assert reranker_converted_dir() == (
        tmp_path / "home" / "models" / f"bge-reranker-v2-m3-{RERANKER_HF_REVISION}"
    )

    snap = tmp_path / "snap"
    out = tmp_path / "out"
    snap.mkdir()
    out.mkdir()
    save_file(
        {
            "roberta.embeddings.word_embeddings.weight": np.array([[1.0, -2.0]], dtype=np.float32),
            "roberta.embeddings.position_ids": np.array([[0, 1]], dtype=np.int64),
        },
        snap / "model.safetensors",
    )

    main_reranker(snap, out)

    with safe_open(out / "model.safetensors", framework="np") as f:
        keys = set(f.keys())
        assert keys == {"roberta.embeddings.word_embeddings.weight"}
        arr = f.get_tensor("roberta.embeddings.word_embeddings.weight")
        assert arr.dtype == np.float16
        assert np.allclose(arr, np.array([[1.0, -2.0]], dtype=np.float16))


def test_ensure_reranker_converted_invokes_reranker_child(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    snap = tmp_path / "snap"
    snap.mkdir()
    seen = []

    def fake_run(cmd, **_kwargs):
        seen.append(cmd)
        Path(cmd[-1]).joinpath("model.safetensors").write_bytes(b"ok")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(convert_mod.subprocess, "run", fake_run)
    dest = ensure_reranker_converted(snap)
    assert dest == reranker_converted_dir()
    assert (dest / "model.safetensors").read_bytes() == b"ok"
    assert seen and seen[0][1:5] == [
        "-m",
        "groundly_rag.embedding.convert",
        "--reranker",
        str(snap),
    ]
