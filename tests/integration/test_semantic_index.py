"""The preset `semantic` through Core: refused as students run it, and built and searched with
RAG's benchmark variable set."""

import json

import httpx
import pytest
from groundly_rag.app import create_app as create_rag
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.settings import Settings

from tests.conftest import indexed, running
from tests.integration.test_import_http import _imported, _transfers
from tests.integration.test_index_presets import Recorder, course, nothing_was_made
from tests.server.bundles import sound_bundle
from tests.worker import FixedWorker, no_agents

# Two sections of three sentences. The sentences of a section share their words and the two
# sections share none, and each section holds more tokens than the minimum of a passage.
RIVERS = (
    "broad brown river carries fine silt past old stone bridges and quiet wooden mills "
    "toward the distant salt marsh where patient herons wait"
)
BREAD = (
    "skilled baker folds sticky dough with wet hands until gluten strands stretch thin "
    "enough to trap bubbles which yeast releases while proofing"
)
SECTIONS = {
    heading: [
        f"The {common} {last}."
        for last in ("at dawn every morning", "at noon every day", "at dusk every evening")
    ]
    for heading, common in (("Rivers", RIVERS), ("Bread", BREAD))
}
NOTES = "".join(f"# {name}\n\n{' '.join(found)}\n\n" for name, found in SECTIONS.items())
# A unit is verbatim, so a sentence keeps the space after it.
UNITS = [
    unit
    for name, (first, second, third) in SECTIONS.items()
    for unit in (f"{name}\n{first} ", f"{second} ", third)
]


@pytest.fixture
async def semantic_core(tmp_path, cached_models):
    embedder = Recorder()
    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=embedder,
        reranker=OverlapReranker(),
        all_presets=True,
    )
    rag_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(rag_app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    app = build_app(
        Settings(home=tmp_path / "home", port=8765), FixedWorker(rag_client), *no_agents()
    )
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        yield client, embedder


def _notes(tmp_path):
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "notes.md").write_text(NOTES)
    return str(folder)


def _manifest(tmp_path):
    return tmp_path / "home/subjects/demo/representations/semantic/manifest.json"


async def test_semantic_is_refused_without_the_benchmark_variable(core, tmp_path):
    _app, client = core
    body = {"path": str(course(tmp_path)), "index": "semantic"}
    r = await client.post("/api/subjects/demo/index", json=body)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "there is no index `semantic` — use one of: default, fixed, mineru"
    await nothing_was_made(client, tmp_path)

    job = await _imported(client, sound_bundle(tmp_path, representation="semantic"))

    assert job["state"] == "failed", job
    assert (
        job["error"] == "the preset `semantic` isn't offered — use one of: default, fixed, mineru"
    )
    assert not (tmp_path / "home/subjects/apd").exists()
    assert _transfers(tmp_path) == []


async def test_semantic_is_built_through_core_and_searched(semantic_core, tmp_path):
    client, embedder = semantic_core
    first = await indexed(client, "demo", path=_notes(tmp_path), index="default")
    assert first["state"] == "succeeded", first
    before = len(embedder.encoded)

    job = await indexed(client, "demo", index="semantic")

    assert job["state"] == "succeeded", job
    assert (job["cache"]["hits"], job["cache"]["misses"]) == (1, 0), job["cache"]
    calls = embedder.encoded[before:]
    assert json.loads(_manifest(tmp_path).read_text())["built_with"] == {
        "chunker": "semantic",
        "version": 1,
        "settings": {"size": 512, "overlap": 0, "minimum": 64, "cutoff_percent": 43},
        "engine": "docling",
    }

    switched = await client.post("/api/subjects/demo/indexes/semantic/use", json={})
    assert switched.status_code == 200 and switched.json()["active"] is True, switched.text
    found = await client.get("/api/subjects/demo/search", params={"q": "sticky dough yeast"})
    hit = found.json()["hits"][0]
    page = (await client.get("/api/page", params={"uri": hit["uri"]})).json()
    passages = [chunk["text"] for chunk in page["chunks"]]
    assert len(passages) == 2, passages  # cut where the topic changes
    assert hit["text"] in passages

    # One embedder splits the file into its units and then embeds its passages.
    assert calls.index(UNITS) < len(calls) - 1, calls
    (embedded,) = calls[calls.index(UNITS) + 1 :]
    assert all(text in sent for text, sent in zip(passages, embedded, strict=True)), embedded


async def test_a_second_build_of_semantic_extracts_nothing(semantic_core, tmp_path):
    client, _embedder = semantic_core
    job = await indexed(client, "demo", path=_notes(tmp_path), index="semantic")
    assert job["state"] == "succeeded", job
    again = await indexed(client, "demo", index="semantic")
    assert [i["status"] for i in again["items"]] == ["unchanged"], again  # nothing changed
    manifest = json.loads(_manifest(tmp_path).read_text())
    manifest["built_with"]["settings"]["size"] = 256
    _manifest(tmp_path).write_text(json.dumps(manifest))

    rebuilt = await indexed(client, "demo", index="semantic")

    assert rebuilt["state"] == "succeeded", rebuilt
    assert [i["status"] for i in rebuilt["items"]] == ["indexed"], rebuilt
    assert (rebuilt["cache"]["hits"], rebuilt["cache"]["misses"]) == (1, 0), rebuilt["cache"]
    assert json.loads(_manifest(tmp_path).read_text())["built_with"]["settings"]["size"] == 512
