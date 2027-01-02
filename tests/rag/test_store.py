"""Tests for ModelStore: per-model deduplication, concurrency, allow-listed env, and failures."""

import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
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


def test_default_store_never_redirects_model_deletion(tmp_path, monkeypatch):
    from groundly_rag.models.store import default_store

    home = tmp_path / "home"
    custom_models = tmp_path / "custom-models"
    stub_path = Path(__file__).parent / "stub_fetcher.py"

    monkeypatch.setenv("GROUNDLY_RAG_ENGINE", "torch")
    monkeypatch.setenv("GROUNDLY_MODELS_DIR", str(custom_models))
    monkeypatch.setenv("GROUNDLY_RAG_FETCHER", str(stub_path))
    store = default_store(home)
    custom_models.mkdir()
    note = custom_models / "keep.txt"
    note.write_text("course")
    assert store.root == home / "models"
    assert store.uninstall() == 0
    assert note.read_text() == "course"
    assert store._fetcher == [sys.executable, str(stub_path)]
    assert store.specs["bge-m3"].form == "torch"

    monkeypatch.delenv("GROUNDLY_MODELS_DIR")
    monkeypatch.delenv("GROUNDLY_RAG_FETCHER")
    prod_store = default_store(home)
    assert prod_store.root == home / "models"
    assert prod_store._fetcher == [
        sys.executable,
        "-P",
        "-m",
        "groundly_rag.models.fetch",
        "--engine",
        "torch",
    ]


def test_uninstall_deletes_everything_under_models_and_nothing_else(tmp_path):
    from groundly_rag.models.fetch import staging_dir

    models_root = tmp_path / "models"
    store = _store(models_root, "m1", "m2")
    store.ensure(["m1", "m2"])

    staging = staging_dir(models_root, store.specs["m1"]) / "source"
    staging.mkdir(parents=True, exist_ok=True)
    (staging / "partial.bin").write_bytes(b"12345")
    unknown = models_root / "unknown"
    unknown.mkdir(parents=True, exist_ok=True)
    (unknown / "junk.bin").write_bytes(b"67890")

    subject_db = tmp_path / "subjects" / "os" / "subject.db"
    subject_db.parent.mkdir(parents=True)
    subject_db.write_text("keep-subject", encoding="utf-8")

    hf_cache = tmp_path / "huggingface" / "hub" / "weights.bin"
    hf_cache.parent.mkdir(parents=True)
    hf_cache.write_text("keep-hf", encoding="utf-8")

    before = store.listing()
    assert before.disk > 0
    assert [m.state for m in before.models] == ["installed", "installed"]

    freed = store.uninstall()
    assert freed == before.disk
    assert list(models_root.iterdir()) == []
    after = store.listing()
    assert after.disk == 0
    assert [m.state for m in after.models] == ["missing", "missing"]
    assert subject_db.read_text(encoding="utf-8") == "keep-subject"
    assert hf_cache.read_text(encoding="utf-8") == "keep-hf"


def test_uninstall_refuses_a_symlinked_models_folder(tmp_path):
    target = tmp_path / "outside"
    target.mkdir()
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    models_link = tmp_path / "models"
    models_link.symlink_to(target)

    store = _store(models_link, "m1")
    with pytest.raises(OSError, match="models"):
        store.uninstall()
    assert (target / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_a_download_in_progress_shows_its_bytes(tmp_path):
    from groundly_rag.models.fetch import staging_dir

    spec = ModelSpec(
        name="slow-part",
        files=(
            ModelFile(
                repo="test/repo",
                revision=REVISION,
                path="file.bin",
                size=1000,
                sha256="0" * 64,
                dest="file.bin",
            ),
        ),
        finish=lambda _src, _out: None,
    )
    store = ModelStore(tmp_path, {"slow-part": spec}, STUB_FETCHER)
    (tmp_path / "slow-part.hold").touch()
    errors: list[BaseException] = []

    def run_fetch() -> None:
        try:
            store.ensure(["slow-part"])
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=run_fetch, daemon=True)
    thread.start()
    try:
        _wait_for_file(tmp_path / "slow-part.started")
        staged = staging_dir(tmp_path, spec) / "source" / "file.bin"
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(b"x" * 400)

        listing = store.listing()
        [info] = listing.models
        assert info.name == "slow-part"
        assert info.state == "downloading"
        assert info.downloaded == 400
        assert info.total == 1000
        assert 0 < info.downloaded < info.total
    finally:
        (tmp_path / "slow-part.hold").unlink(missing_ok=True)
        thread.join(timeout=10)

    assert not errors
    [installed] = store.listing().models
    assert installed.state == "installed"


def test_interrupted_uninstall_unpublishes_before_deleting(tmp_path, monkeypatch):
    store = _store(tmp_path, "ok")
    store.ensure(["ok"])

    import shutil

    remove = shutil.rmtree

    def interrupt(folder):
        marker = next(folder.rglob("marker.txt"), None)
        if marker is None:
            return remove(folder)
        marker.unlink()
        raise OSError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr("shutil.rmtree", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            store.uninstall()
    assert store.listing().models[0].state == "missing"
    store.ensure(["ok"])
    assert (store.path("ok") / "marker.txt").exists()
    store.uninstall()
    assert not list(tmp_path.iterdir())


def test_store_never_uses_a_redirected_revision(tmp_path):
    store = _store(tmp_path / "models", "ok")
    external = tmp_path / "outside"
    external.mkdir()
    link = store.root / "ok" / REVISION
    link.parent.mkdir(parents=True)
    link.symlink_to(external, target_is_directory=True)
    assert store.listing().models[0].state == "missing"
    with pytest.raises(ModelMissing):
        store.path("ok")
    with pytest.raises(ModelFetchError, match="link"):
        store.ensure(["ok"])
    assert not list(external.iterdir())


def test_an_optional_model_is_listed_as_optional_until_installed(tmp_path):
    specs = {"needed": _spec("needed"), "extra": replace(_spec("extra"), engine_title="Extra")}
    store = ModelStore(tmp_path, specs, STUB_FETCHER)

    def states(leave_out=()):
        return [(m.name, m.state, m.total) for m in store.listing(leave_out).models]

    total = specs["extra"].total
    assert states() == [("needed", "missing", total), ("extra", "optional", total)]
    assert [name for name, *_ in states({"extra"})] == ["needed"]
    with pytest.raises(ModelMissing) as missing:
        store.path("extra")
    assert str(missing.value) == "Extra's model isn't installed"
    assert missing.value.reason is None

    store.ensure(["extra"])
    assert [(name, state) for name, state, _ in states()] == [
        ("needed", "missing"),
        ("extra", "installed"),
    ]
    assert [name for name, *_ in states({"extra"})] == ["needed"]
    assert store.uninstall() > 0
    assert not (tmp_path / "extra").exists()
    assert [state for _, state, _ in states()] == ["missing", "optional"]


def test_an_optional_model_shows_as_downloading_while_it_is_fetched(tmp_path):
    specs = {"slow-extra": replace(_spec("slow-extra"), engine_title="Extra")}
    store = ModelStore(tmp_path, specs, STUB_FETCHER)
    (tmp_path / "slow-extra.hold").touch()
    with ThreadPoolExecutor(max_workers=1) as pool:
        fetch = pool.submit(store.ensure, ["slow-extra"])
        _wait_for_file(tmp_path / "slow-extra.started")
        [listed] = store.listing().models
        left_out = store.listing({"slow-extra"}).models
        (tmp_path / "slow-extra.hold").unlink()
        fetch.result(timeout=10)

    assert (listed.state, listed.total) == ("downloading", specs["slow-extra"].total)
    assert left_out == []
