import sys
from pathlib import Path

import httpx
import pytest
from groundly_rag.app import create_app
from groundly_rag.embedder import HashEmbedder

CORPUS = Path(__file__).parents[1] / "fixtures" / "corpus"
STUB = [sys.executable, str(Path(__file__).parent / "stub_worker.py")]


@pytest.fixture
def rag(tmp_path):
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder())
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )


async def test_every_route_needs_the_token(tmp_path):
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://rag") as c:
        for method, path in [("GET", "/health"), ("POST", "/index"), ("POST", "/search")]:
            r = await c.request(method, path, headers={"Authorization": "Bearer wrong"})
            assert r.status_code == 401, path


async def test_index_then_search_returns_the_cited_page(rag):
    pdf = CORPUS / "Lectures/01-processes.pdf"
    r = await rag.post(
        "/index",
        json={
            "subject": "demo",
            "files": [{"path": str(pdf), "relative_path": "Lectures/01-processes.pdf"}],
        },
    )
    assert r.json()["files"][0] | {"error": None} == {
        "relative_path": "Lectures/01-processes.pdf",
        "status": "indexed",
        "pages": 3,
        "chunks": r.json()["files"][0]["chunks"],
        "error": None,
    }
    hits = (
        await rag.post(
            "/search", json={"subject": "demo", "query": "circular wait deadlock conditions"}
        )
    ).json()["hits"]
    assert (hits[0]["relative_path"], hits[0]["page"]) == ("Lectures/01-processes.pdf", 3)


async def test_a_failed_file_does_not_stop_the_next(tmp_path):
    (tmp_path / "crash.pdf").write_text("x")
    (tmp_path / "ok.txt").write_text("x")
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder(), extractor_argv=STUB)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        files = [{"path": str(tmp_path / n), "relative_path": n} for n in ("crash.pdf", "ok.txt")]
        out = (await c.post("/index", json={"subject": "s", "files": files})).json()["files"]
    assert out[0]["status"] == "failed" and out[0]["error"].startswith("parser failed:")
    assert out[1]["status"] == "indexed"


async def test_search_of_an_unindexed_subject_is_a_named_404(rag):
    r = await rag.post("/search", json={"subject": "nope", "query": "x"})
    assert r.status_code == 404 and r.json()["detail"] == "subject nope has no index"
