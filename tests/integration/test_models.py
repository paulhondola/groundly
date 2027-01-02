"""Integration tests for model listing, install, uninstall, and fetch-before-index."""

import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from groundly_cli.app import app as cli
from groundly_client import Client
from groundly_contracts import runtime
from groundly_contracts.api import ModelList
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedding.mlx_xlmr import mlx_available
from groundly_rag.models.catalog import catalog
from groundly_rag.models.store import ModelStore
from groundly_rag.presets import PRESETS
from typer.testing import CliRunner

from tests.presets import THROWAWAY, THROWAWAY_MODEL, THROWAWAY_PRESET

pytestmark = pytest.mark.slow

STUB_FETCHER = Path(__file__).parents[1] / "rag" / "stub_fetcher.py"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _until(check, what: str, timeout: float = 30):
    deadline = time.monotonic() + timeout
    while not (value := check()):
        assert time.monotonic() < deadline, f"timed out after {timeout} s waiting for {what}"
        time.sleep(0.05)
    return value


@pytest.fixture
def models_core(tmp_path, monkeypatch):
    """A real Core server with stub engines and the stub model fetcher in an isolated home."""
    home = tmp_path / "home"
    models_dir = home / "models"
    port = _free_port()
    env = {
        **os.environ,
        "GROUNDLY_HOME": str(home),
        "GROUNDLY_PORT": str(port),
        "GROUNDLY_RAG_EMBEDDER": "hash",
        "GROUNDLY_RAG_FETCHER": str(STUB_FETCHER),
    }
    monkeypatch.setenv("GROUNDLY_HOME", str(home))

    def groundly(*argv: str):
        return subprocess.run(
            ["groundly", *argv], env=env, capture_output=True, text=True, timeout=60, check=False
        )

    started = groundly("start")
    assert started.returncode == 0, started.stdout + started.stderr
    try:
        yield groundly, env, home, models_dir
    finally:
        info = runtime.read_start()
        if info is not None:
            groundly("stop")
            with contextlib.suppress(ProcessLookupError):
                os.kill(info.pid, signal.SIGKILL)


_REQUIRED = ("bge-m3", "bge-reranker-v2-m3", "docling")


def _by_kind(listed: str) -> tuple[list[str], str]:
    """The lines of `groundly models`: the three required models, and MinerU's."""
    lines = {line.split()[0]: line for line in listed.splitlines()}
    return [lines[name] for name in _REQUIRED], lines["mineru"]


def test_the_offered_names_are_minerus_alone(models_core):
    groundly, _env, _home, models_dir = models_core
    for name in ("nope", "granite"):
        refused = groundly("models", "install", name)
        assert refused.returncode == 1, refused.stdout
        assert "use one of: mineru" in refused.stderr
    assert not models_dir.exists() or not any(models_dir.iterdir())


def test_install_then_list_then_uninstall(models_core):
    groundly, _env, _home, _models_dir = models_core

    initial = groundly("models")
    assert initial.returncode == 0, initial.stdout + initial.stderr
    assert initial.output if hasattr(initial, "output") else True
    required, mineru = _by_kind(initial.stdout)
    assert len(initial.stdout.splitlines()) == 4
    assert all("missing" in line for line in required)
    assert "optional" in mineru

    installed = groundly("models", "install")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    assert "installed" in installed.stdout

    noop = groundly("models", "install")
    assert noop.returncode == 0, noop.stdout + noop.stderr
    assert noop.stdout.splitlines() == ["all models are installed"]

    listed = groundly("models")
    assert listed.returncode == 0
    required, mineru = _by_kind(listed.stdout)
    assert len(listed.stdout.splitlines()) == 4
    assert all("installed" in line for line in required)
    assert "optional" in mineru

    uninstalled = groundly("models", "uninstall", "-y")
    assert uninstalled.returncode == 0, uninstalled.stdout + uninstalled.stderr
    assert "deleted " in uninstalled.stdout
    assert "the next index or search downloads the required models again" in uninstalled.stdout

    after = groundly("models")
    assert after.returncode == 0
    required, mineru = _by_kind(after.stdout)
    assert all("missing" in line for line in required)
    assert "optional" in mineru


def test_ctrl_c_leaves_the_download_running(models_core):
    _groundly, env, _home, models_dir = models_core
    models_dir.mkdir(parents=True, exist_ok=True)
    (models_dir / "bge-m3.hold").touch()

    proc = subprocess.Popen(
        ["groundly", "models", "install"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _until(lambda: (models_dir / "bge-m3.started").exists(), "bge-m3 fetch to start")
        proc.send_signal(signal.SIGINT)
        stdout, stderr = proc.communicate(timeout=10)
        assert proc.returncode == 130, stdout + stderr
        assert "still downloading — see `groundly models`" in stdout
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
        (models_dir / "bge-m3.hold").unlink(missing_ok=True)

    info = runtime.read_start()
    assert info is not None
    client = Client(info.url)
    _until(
        lambda: (
            {m.name for m in client.models().models if m.state == "installed"} >= set(_REQUIRED)
        ),
        "all models to finish installing after Ctrl-C",
    )


def test_cancelling_a_job_during_its_fetch_leaves_the_fetch_running(models_core):
    _groundly, _env, home, models_dir = models_core
    models_dir.mkdir(parents=True, exist_ok=True)
    (models_dir / "docling.hold").touch()

    corpus = home.parent / "corpus"
    corpus.mkdir()
    (corpus / "notes.md").write_text("# Notes\n\nPage fault.\n", encoding="utf-8")

    info = runtime.read_start()
    assert info is not None
    client = Client(info.url)
    job = client.index("demo", corpus)

    try:
        _until(lambda: (models_dir / "docling.started").exists(), "docling fetch to start")
        cancelled = client.cancel_job(job.id)
        assert cancelled.state in ("cancelling", "cancelled")
        detail = _until(
            lambda: d if (d := client.job(job.id)).state == "cancelled" else None,
            "job to become cancelled",
        )
        assert detail.items == []
    finally:
        (models_dir / "docling.hold").unlink(missing_ok=True)

    _until(
        lambda: any(m.name == "docling" and m.state == "installed" for m in client.models().models),
        "docling to finish installing after job cancel",
    )


def test_a_failed_install_names_the_model_and_exits_1(models_core):
    groundly, _env, _home, models_dir = models_core
    models_dir.mkdir(parents=True, exist_ok=True)
    (models_dir / "docling.fail").write_text("no network", encoding="utf-8")

    r = groundly("models", "install")
    assert r.returncode == 1
    assert "docling" in r.stderr
    assert "no network" in r.stderr


async def test_no_request_fetches_an_optional_model(tmp_path, monkeypatch):
    """The requests Core sends for an index job on each preset, and for `models install`."""
    root = tmp_path / "models"
    pinned = catalog(mlx=mlx_available())  # the folders the stub fetcher makes
    required = ["bge-m3", "bge-reranker-v2-m3", "docling"]
    specs = {**pinned, "throwaway": THROWAWAY_MODEL}
    store = ModelStore(root, specs, [sys.executable, str(STUB_FETCHER)])
    rag = create_rag(
        models=store,
        token="t",
        home=tmp_path / "home",
        extra_presets=[THROWAWAY_PRESET],
        extra_engines=[replace(THROWAWAY, model="throwaway")],
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(rag),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as client:
        for preset, status in (("default", 200), ("throwaway", 409)):
            asked = {"subject": "s", "representation": preset}
            assert (await client.post("/indexed", json=asked)).status_code == status
            reply = await client.post("/models/install", json={"purpose": "index"})
            assert reply.status_code == 200, reply.text
        reply = await client.post("/models/install", json={"purpose": "all"})
        assert reply.status_code == 200, reply.text
        states = {m["name"]: m["state"] for m in reply.json()["models"]}
        assert states["throwaway"] == "optional"

    fetched = [json.loads(call.read_text())["name"] for call in (root / "calls").iterdir()]
    assert sorted(fetched) == sorted(required)

    listing = ModelList.model_validate(reply.json())

    class Listed:
        def models(self) -> ModelList:
            return listing

    monkeypatch.setattr("groundly_cli.app.Client", Listed)
    said = CliRunner().invoke(cli, ["models", "install"])
    assert said.output.splitlines() == ["all models are installed"], said.output


REQUIRED = ["bge-m3", "bge-reranker-v2-m3", "docling"]


@contextlib.asynccontextmanager
async def _named_rag(tmp_path, *, offered=True, all_presets=False, **kwargs):
    """A RAG whose own presets with a model aren't offered, beside a throwaway engine's preset.
    Yields its client and the model folder."""
    root = tmp_path / "models"
    specs = {**catalog(mlx=mlx_available()), "throwaway": THROWAWAY_MODEL}
    hidden = [replace(p, offered=False) for p in PRESETS if p.name in ("granite", "mineru")]
    rag = create_rag(
        models=ModelStore(root, specs, [sys.executable, str(STUB_FETCHER)]),
        token="t",
        home=tmp_path / "home",
        extra_presets=[replace(THROWAWAY_PRESET, offered=offered), *hidden],
        extra_engines=[replace(THROWAWAY, model="throwaway")],
        all_presets=all_presets,
        **kwargs,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(rag),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as client:
        yield client, root


def _fetched(root: Path) -> list[str]:
    return [json.loads(call.read_text())["name"] for call in (root / "calls").glob("*.json")]


def _named(name: str) -> dict:
    return {"purpose": "model", "model": name}


async def test_a_name_installs_only_that_model(tmp_path):
    async with _named_rag(tmp_path) as (client, root):
        for _ in range(2):  # an installed model downloads nothing
            reply = await client.post("/models/install", json=_named("throwaway"))
            assert reply.status_code == 200, reply.text
        states = {m["name"]: m["state"] for m in reply.json()["models"]}

    assert _fetched(root) == ["throwaway"]
    assert states == {**dict.fromkeys(REQUIRED, "missing"), "throwaway": "installed"}


@pytest.mark.parametrize("offered", [True, False], ids=["one_offered", "none_offered"])
async def test_a_refused_name_downloads_nothing(tmp_path, offered):
    ends = "use one of: throwaway" if offered else "this Groundly offers none"
    names = ["nonsense", "docling", "bge-m3", "granite", "mineru"]
    if not offered:
        names.append("throwaway")
    async with _named_rag(tmp_path, offered=offered, all_presets=True) as (client, root):
        for name in names:
            reply = await client.post("/models/install", json=_named(name))
            cause = f"there is no optional model `{name}` — {ends}"
            assert (reply.status_code, reply.json()["detail"]) == (422, cause)
        # An empty or very long name gets the same answer, and is not repeated in full.
        for name, said in (("", ""), ("x" * 5000, "x" * 100 + "…")):
            reply = await client.post("/models/install", json=_named(name))
            cause = f"there is no optional model `{said}` — {ends}"
            assert (reply.status_code, reply.json()["detail"]) == (422, cause)

    assert not root.exists()


async def test_the_model_of_an_unoffered_engine_is_never_listed(tmp_path):
    specs = {**catalog(mlx=mlx_available()), "throwaway": THROWAWAY_MODEL}
    async with _named_rag(tmp_path, offered=False, all_presets=True) as (client, root):
        for install in (False, True):
            if install:
                for name in ("granite", "mineru", "throwaway"):
                    (root / name / specs[name].folder).mkdir(parents=True)
            listing = (await client.get("/models")).json()
            assert [m["name"] for m in listing["models"]] == REQUIRED
        installed = await client.post("/models/install", json={"purpose": "all"})
        assert [m["name"] for m in installed.json()["models"]] == REQUIRED


async def test_a_missing_docling_names_no_engine_command(tmp_path):
    async with _named_rag(tmp_path) as (client, root):
        (root / "throwaway" / THROWAWAY_MODEL.folder).mkdir(parents=True)
        reply = await client.post(
            "/index",
            json={
                "subject": "s",
                "representation": "throwaway",
                "operation": "operation-1",
                "files": [],
            },
        )

    assert reply.status_code == 502
    assert reply.json()["detail"] == "docling is not installed — run `groundly models install`"
