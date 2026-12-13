"""Removing a subject deletes Groundly's own data only: a linked folder is never touched."""

import hashlib
import os
from pathlib import Path

import httpx
import pytest
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.reranker import OverlapReranker
from groundly_server.infra.rag import HttpRag
from groundly_server.infra.workers import RagFailed

from tests.conftest import indexed
from tests.worker import FixedWorker


def _tree_digest(root: Path) -> str:
    """Every path, kind, mode and content below `root`, symlinks read as links."""
    h = hashlib.sha256()
    for dirpath, dirnames, filenames in sorted(os.walk(root)):
        for name in sorted(dirnames + filenames):
            path = Path(dirpath) / name
            st = path.lstat()
            h.update(f"{path.relative_to(root)}\0{st.st_mode}\0".encode())
            if path.is_symlink():
                h.update(os.readlink(path).encode())
            elif path.is_file():
                h.update(path.read_bytes())
    return h.hexdigest()


async def test_remove_leaves_the_linked_folder_byte_identical(core, tmp_path):
    _app, client = core
    corpus = tmp_path / "corpus"
    (corpus / "Labs").mkdir(parents=True)
    (corpus / "Labs" / "README.md").write_text("# Shell\n\nfork and execvp.")
    (corpus / "notes.md").write_text("# Faults\n\nA page fault occurs.")
    (corpus / "link.md").symlink_to(corpus / "notes.md")
    assert (await indexed(client, "demo", path=str(corpus)))["state"] == "succeeded"
    before = _tree_digest(corpus)
    r = await client.post("/api/subjects/demo/remove", json={})
    assert r.status_code == 200
    assert _tree_digest(corpus) == before
    assert not (tmp_path / "home/subjects/demo").exists()


async def test_remove_refuses_names_that_leave_the_subjects_folder(core, tmp_path):
    _app, client = core
    (tmp_path / "home/subjects").mkdir()
    keep = tmp_path / "keep.txt"
    keep.write_text("x")
    for raw in ("%2E%2E", ".x", "a%20b"):
        r = await client.post(f"/api/subjects/{raw}/remove", json={})
        assert r.status_code == 422 and "invalid subject name" in r.json()["detail"], raw
    r = await client.post("/api/subjects/..%2F..%2Fx/remove", json={})
    assert r.status_code in (404, 422)
    assert keep.read_text() == "x" and (tmp_path / "home/subjects").is_dir()


async def test_remove_of_an_unknown_subject_is_named(core):
    _app, client = core
    r = await client.post("/api/subjects/demo/remove", json={})
    assert r.status_code == 404 and "no subject named demo" in r.json()["detail"]


async def test_remove_is_a_json_post(core):
    _app, client = core
    r = await client.get("/api/subjects/demo/remove")
    assert r.status_code in (404, 405)
    r = await client.post(
        "/api/subjects/demo/remove", content="", headers={"Content-Type": "text/plain"}
    )
    assert r.status_code == 415


def _rag(home: Path) -> HttpRag:
    app = create_rag(token="t", home=home, embedder=HashEmbedder(), reranker=OverlapReranker())
    return HttpRag(
        FixedWorker(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app),
                base_url="http://rag",
                headers={"Authorization": "Bearer t"},
            )
        )
    )


@pytest.mark.parametrize("link", ["subjects", "subjects/os", "subjects/os/representations"])
async def test_the_rag_drop_never_follows_a_symlink(tmp_path, link):
    outside = tmp_path / "outside"
    (outside / "os/representations/default").mkdir(parents=True)
    (outside / "representations/default").mkdir(parents=True)
    home = tmp_path / "home"
    target = {
        "subjects": outside,
        "subjects/os": outside / "os",
        "subjects/os/representations": outside / "representations",
    }[link]
    (home / link).parent.mkdir(parents=True, exist_ok=True)
    (home / link).symlink_to(target, target_is_directory=True)
    with pytest.raises(RagFailed, match=f"{link} is a symlink"):
        await _rag(home).drop("os")
    assert (outside / "os/representations/default").is_dir()
    assert (outside / "representations/default").is_dir()


async def test_a_failed_rag_drop_is_named(tmp_path):
    reps = tmp_path / "subjects/os/representations"
    (reps / "default").mkdir(parents=True)
    (reps / "default/index.db").write_text("x")
    (reps / "default").chmod(0o500)
    try:
        with pytest.raises(RagFailed, match="could not delete the index of os"):
            await _rag(tmp_path).drop("os")
    finally:
        (reps / "default").chmod(0o700)


async def test_a_linked_folder_replaced_by_a_symlink_is_not_followed(tmp_path):
    from groundly_server.modules.indexing.application import SourceIndexer
    from groundly_server.modules.subjects.adapters import FileRegistry
    from groundly_server.modules.subjects.application import SubjectCatalog, link_source

    from tests.server.fakes import InMemorySubjectStore
    from tests.server.test_handlers import FakeRag

    corpus, private = tmp_path / "corpus", tmp_path / "private"
    corpus.mkdir()
    private.mkdir()
    (corpus / "notes.md").write_text("# Notes")
    (private / "private.md").write_text("# Not course material")
    registry, rag = FileRegistry(tmp_path / "home"), FakeRag()
    link_source(registry, "os", corpus, None)
    indexer = SourceIndexer(SubjectCatalog(registry, InMemorySubjectStore()), rag)
    await indexer.run("os", None)
    corpus.rename(tmp_path / "moved")
    corpus.symlink_to(private)
    run = await indexer.run("os", None)
    sent = [f.relative_path for r in rag.requests for f in r.files]
    assert sent == ["notes.md"]  # private.md never reached the RAG service
    [refused] = run.result.files
    assert refused.status == "failed" and "now leads to" in refused.error
    assert run.result.unavailable_sources == ["corpus"]


@pytest.mark.parametrize("linked_part", ["subjects", "demo", "representations", "default"])
async def test_index_never_opens_a_redirected_representation(tmp_path, linked_part):
    from groundly_contracts.rag import RagIndexRequest

    home = tmp_path / "home"
    parts = ["subjects", "demo", "representations", "default"]
    split = parts.index(linked_part) + 1
    link = home.joinpath(*parts[:split])
    link.parent.mkdir(parents=True)
    outside = tmp_path / "outside"
    target = outside.joinpath(*parts[split:])
    target.mkdir(parents=True)
    manifest = target / "manifest.json"
    manifest.write_text("[]")
    link.symlink_to(outside, target_is_directory=True)
    rag = _rag(home)
    with pytest.raises(RagFailed, match="symlink"):
        await rag.indexed("demo")
    request = RagIndexRequest(subject="demo", operation="op-00001", files=[])
    with pytest.raises(RagFailed, match="symlink"):
        [event async for event in rag.index(request)]
    assert manifest.read_text() == "[]"
    assert not (target / "index.db").exists()
