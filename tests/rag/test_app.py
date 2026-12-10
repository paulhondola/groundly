import asyncio
import sys
import threading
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
        for method, path in [
            ("GET", "/health"),
            ("POST", "/index"),
            ("POST", "/search"),
            ("POST", "/subjects/os/drop"),
        ]:
            r = await c.request(method, path, headers={"Authorization": "Bearer wrong"})
            assert r.status_code == 401, path


async def test_index_then_search_returns_the_cited_page(rag):
    pdf = CORPUS / "Lectures/01-processes.pdf"
    r = await rag.post(
        "/index",
        json={
            "subject": "demo",
            "files": [
                {"source": "lec", "path": str(pdf), "relative_path": "Lectures/01-processes.pdf"}
            ],
        },
    )
    assert r.json()["files"][0] | {"error": None} == {
        "source": "lec",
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
    assert (hits[0]["source"], hits[0]["relative_path"], hits[0]["page"]) == (
        "lec",
        "Lectures/01-processes.pdf",
        3,
    )


async def test_a_failed_file_does_not_stop_the_next(tmp_path):
    (tmp_path / "crash.pdf").write_text("x")
    (tmp_path / "ok.txt").write_text("x")
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder(), extractor_argv=STUB)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        files = [
            {"source": "x", "path": str(tmp_path / n), "relative_path": n}
            for n in ("crash.pdf", "ok.txt")
        ]
        out = (await c.post("/index", json={"subject": "s", "files": files})).json()["files"]
    assert out[0]["status"] == "failed" and out[0]["error"].startswith("parser failed:")
    assert out[1]["status"] == "indexed"


async def test_search_of_an_unindexed_subject_is_a_named_404(rag):
    r = await rag.post("/search", json={"subject": "nope", "query": "x"})
    assert r.status_code == 404 and r.json()["detail"] == "subject nope has no index"


class _FailsOnce(HashEmbedder):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def encode_dense(self, texts):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("out of memory")
        return super().encode_dense(texts)


async def test_any_error_in_one_file_fails_only_that_file(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "b.txt").write_text("x")
    app = create_app(token="t", home=tmp_path, embedder=_FailsOnce(), extractor_argv=STUB)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        files = [
            {"source": "x", "path": str(tmp_path / n), "relative_path": n}
            for n in ("a.txt", "b.txt")
        ]
        out = (await c.post("/index", json={"subject": "s", "files": files})).json()["files"]
    assert out[0]["status"] == "failed" and "out of memory" in out[0]["error"]
    assert out[1]["status"] == "indexed"


async def test_a_file_that_now_fails_stops_being_citable(tmp_path):
    note = tmp_path / "note.txt"
    note.write_text("round robin quantum")
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder(), extractor_argv=STUB)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        body = {
            "subject": "s",
            "files": [{"source": "x", "path": str(note), "relative_path": "note.txt"}],
        }
        assert (await c.post("/index", json=body)).json()["files"][0]["status"] == "indexed"
        note.write_bytes(b"\x00\x01binary")  # now skipped as binary content
        assert (await c.post("/index", json=body)).json()["files"][0]["status"] == "skipped"
        hits = (await c.post("/search", json={"subject": "s", "query": "quantum"})).json()
    assert hits["hits"] == []


async def _index_note(client, subject, home):
    note = home / f"{subject}.txt"
    note.write_text("round robin quantum")
    body = {"subject": subject, "files": [{"source": "x", "path": str(note), "relative_path": "n"}]}
    assert (await client.post("/index", json=body)).json()["files"][0]["status"] == "indexed"


async def test_drop_removes_only_that_subjects_representations(tmp_path):
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder(), extractor_argv=STUB)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        for subject in ("os", "ml"):
            await _index_note(c, subject, tmp_path)
        (tmp_path / "subjects/os/subject.db").write_text("keep")
        r = await c.post("/subjects/os/drop")
        assert (r.status_code, r.json()) == (200, {"subject": "os", "removed": True})
        assert not (tmp_path / "subjects/os/representations").exists()
        assert (tmp_path / "subjects/os/subject.db").read_text() == "keep"
        assert (tmp_path / "subjects/ml/representations").is_dir()
        assert (await c.post("/subjects/os/drop")).json() == {"subject": "os", "removed": False}
        assert (await c.post("/subjects/..%2Fx/drop")).status_code in (404, 422)
        assert (await c.post("/subjects/bad.name/drop")).status_code == 422


class _Blocks(HashEmbedder):
    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    def encode_dense(self, texts):
        self.entered.set()
        self.release.wait(5)
        return super().encode_dense(texts)


async def test_drop_during_an_index_of_that_subject_is_a_409(tmp_path):
    emb = _Blocks()
    app = create_app(token="t", home=tmp_path, embedder=emb, extractor_argv=STUB)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        note = tmp_path / "n.txt"
        note.write_text("x")
        body = {
            "subject": "os",
            "files": [{"source": "x", "path": str(note), "relative_path": "n"}],
        }
        task = asyncio.create_task(c.post("/index", json=body))
        await asyncio.to_thread(emb.entered.wait, 5)
        r = await c.post("/subjects/os/drop")
        assert (r.status_code, r.json()["detail"]) == (409, "subject os is being indexed")
        emb.release.set()
        assert (await task).status_code == 200
