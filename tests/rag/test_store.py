"""Tests for ModelStore: per-model deduplication, concurrency, allow-listed env, and failures."""

import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from groundly_rag.embedding.embeddings import LazyModel
from groundly_rag.models.catalog import ModelFile, ModelSpec
from groundly_rag.models.store import ModelFetchError, ModelMissing, ModelStore

STUB_FETCHER = [sys.executable, str(Path(__file__).parent / "stub_fetcher.py")]
REVISION = "000000000001"


def _spec(name: str) -> ModelSpec:
    return ModelSpec(
        name=name,
        files=(
            ModelFile(
                repo="test/repo",
                revision=REVISION,
                path="file.bin",
                size=1,
                sha256="0" * 64,
                dest="file.bin",
            ),
        ),
        finish=lambda _src, _out: None,
    )


def _store(root: Path, *names: str) -> ModelStore:
    return ModelStore(root, {name: _spec(name) for name in names}, STUB_FETCHER)


def _calls(root: Path) -> list[dict]:
    calls_dir = root / "calls"
    if not calls_dir.is_dir():
        return []
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(calls_dir.glob("*.json"))]


def _wait_for_file(path: Path, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not path.exists():
        assert time.monotonic() < deadline, f"timed out waiting for {path}"
        time.sleep(0.01)


def test_two_callers_cause_one_fetch_and_share_its_result(tmp_path):
    store = _store(tmp_path, "slow-ok", "slow-fail")

    (tmp_path / "slow-ok.hold").touch()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(store.ensure, ["slow-ok"])
        _wait_for_file(tmp_path / "slow-ok.started")
        assert store.fetching() == ["slow-ok"]
        second = pool.submit(store.ensure, ["slow-ok"])
        time.sleep(0.05)
        assert len([c for c in _calls(tmp_path) if c["name"] == "slow-ok"]) == 1
        (tmp_path / "slow-ok.hold").unlink()
        first.result(timeout=10)
        second.result(timeout=10)

    assert len([c for c in _calls(tmp_path) if c["name"] == "slow-ok"]) == 1
    assert store.path("slow-ok").is_dir()
    assert store.fetching() == []

    (tmp_path / "slow-fail.hold").touch()
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(store.ensure, ["slow-fail"])
        _wait_for_file(tmp_path / "slow-fail.started")
        assert store.fetching() == ["slow-fail"]
        f2 = pool.submit(store.ensure, ["slow-fail"])
        time.sleep(0.05)
        assert len([c for c in _calls(tmp_path) if c["name"] == "slow-fail"]) == 1
        (tmp_path / "slow-fail.hold").unlink()
        for fut in (f1, f2):
            with pytest.raises(ModelFetchError, match=r"^could not install slow-fail: boom$"):
                fut.result(timeout=10)

    assert len([c for c in _calls(tmp_path) if c["name"] == "slow-fail"]) == 1
    assert store.fetching() == []
    with pytest.raises(ModelMissing):
        store.path("slow-fail")


def test_different_models_are_fetched_at_the_same_time(tmp_path):
    store = _store(tmp_path, "pair-a", "pair-b")
    store.ensure(["pair-a", "pair-b"])
    assert store.path("pair-a").is_dir()
    assert store.path("pair-b").is_dir()
    assert {c["name"] for c in _calls(tmp_path)} == {"pair-a", "pair-b"}
    assert store.fetching() == []


def test_a_failed_fetch_is_named_and_the_next_call_tries_again(tmp_path):
    store = _store(tmp_path, "bad")
    with pytest.raises(ModelFetchError, match=r"^could not install bad: boom$"):
        store.ensure(["bad"])
    assert store.fetching() == []
    with pytest.raises(ModelMissing):
        store.path("bad")

    store.ensure(["bad"])
    assert store.path("bad").is_dir()
    assert len(_calls(tmp_path)) == 2


def test_a_killed_fetch_installs_nothing(tmp_path):
    store = _store(tmp_path, "kill")
    with pytest.raises(
        ModelFetchError,
        match=r"^could not install kill: the download process ended \(SIGKILL\)$",
    ):
        store.ensure(["kill"])
    assert store.fetching() == []
    with pytest.raises(
        ModelMissing, match=r"^kill is not installed — run `groundly models install`$"
    ):
        store.path("kill")


def test_the_fetch_process_gets_no_token_and_no_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_RAG_TOKEN", "secret-rag-token")
    monkeypatch.setenv("HF_TOKEN", "secret-hf-token")
    monkeypatch.setenv("HUGGING_FACE_HUB_TOKEN", "secret-hub-token")
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "secret-home"))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:8888")
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:8889")

    store = _store(tmp_path, "ok")
    store.ensure(["ok"])

    [call] = _calls(tmp_path)
    assert call["argv"] == ["ok", str(tmp_path)]
    env = call["env"]
    for forbidden in (
        "GROUNDLY_RAG_TOKEN",
        "HF_TOKEN",
        "HUGGING_FACE_HUB_TOKEN",
        "GROUNDLY_HOME",
        "HF_HUB_OFFLINE",
    ):
        assert forbidden not in env
    assert env["HTTPS_PROXY"] == "http://127.0.0.1:8888"
    assert env["https_proxy"] == "http://127.0.0.1:8889"


def test_waiting_for_a_fetch_does_not_block_another_models_load(tmp_path):
    class _DummyModel(LazyModel):
        def __init__(self) -> None:
            super().__init__(idle_seconds=0)
            self.builds = 0

        def _build(self):
            self.builds += 1
            return object()

    store = _store(tmp_path, "slow-reranker")
    (tmp_path / "slow-reranker.hold").touch()
    errors: list[BaseException] = []

    def run_fetch() -> None:
        try:
            store.ensure(["slow-reranker"])
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=run_fetch, daemon=True)
    thread.start()
    try:
        _wait_for_file(tmp_path / "slow-reranker.started")
        assert store.fetching() == ["slow-reranker"]

        model = _DummyModel()
        with model._use():
            assert model.loaded is True
        model.unload()
        assert model.loaded is False
        assert model.builds == 1
    finally:
        if (tmp_path / "slow-reranker.hold").exists():
            (tmp_path / "slow-reranker.hold").unlink()
        thread.join(timeout=10)

    assert not errors
    assert store.path("slow-reranker").is_dir()


def test_groundly_rag_engine_torch_forces_mlx_available_false(monkeypatch):
    from groundly_rag.embedding.mlx_xlmr import mlx_available

    mlx_available.cache_clear()
    try:
        monkeypatch.setenv("GROUNDLY_RAG_ENGINE", "torch")
        assert mlx_available() is False
    finally:
        mlx_available.cache_clear()


def test_default_store_respects_models_dir_and_fetcher_env(tmp_path, monkeypatch):
    from groundly_rag.models.store import default_store

    home = tmp_path / "home"
    custom_models = tmp_path / "custom-models"
    stub_path = Path(__file__).parent / "stub_fetcher.py"

    monkeypatch.setenv("GROUNDLY_RAG_ENGINE", "torch")
    monkeypatch.setenv("GROUNDLY_MODELS_DIR", str(custom_models))
    monkeypatch.setenv("GROUNDLY_RAG_FETCHER", str(stub_path))
    store = default_store(home)
    assert store.root == custom_models
    assert store._fetcher == [sys.executable, str(stub_path)]
    assert store.specs["bge-m3"].form == "torch"

    monkeypatch.delenv("GROUNDLY_MODELS_DIR")
    monkeypatch.delenv("GROUNDLY_RAG_FETCHER")
    prod_store = default_store(home)
    assert prod_store.root == home / "models"
    assert prod_store._fetcher == [
        sys.executable,
        "-m",
        "groundly_rag.models.fetch",
        "--engine",
        "torch",
    ]
