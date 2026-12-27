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

    from tests.server.fakes import InMemorySubjectStore, RecordingRevalidator
    from tests.server.test_handlers import FakeRag

    corpus, private = tmp_path / "corpus", tmp_path / "private"
    corpus.mkdir()
    private.mkdir()
    (corpus / "notes.md").write_text("# Notes")
    (private / "private.md").write_text("# Not course material")
    registry, rag = FileRegistry(tmp_path / "home"), FakeRag()
    link_source(registry, "os", corpus, None)
    indexer = SourceIndexer(
        SubjectCatalog(registry, InMemorySubjectStore()), rag, RecordingRevalidator()
    )
    await indexer.run("os", "default", None)
    corpus.rename(tmp_path / "moved")
    corpus.symlink_to(private)
    run = await indexer.run("os", "default", None)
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
        await rag.indexed("demo", "default")
    request = RagIndexRequest(
        representation="default", subject="demo", operation="op-00001", files=[]
    )
    with pytest.raises(RagFailed, match="symlink"):
        [event async for event in rag.index(request)]
    assert manifest.read_text() == "[]"
    assert not (target / "index.db").exists()


async def test_replace_then_restore_during_parse(tmp_path):
    import asyncio
    import json
    import sys

    scanned_bytes = b"# Original\n\nscanned content\n"
    tampered_bytes = b"# Tampered\n\nreplaced during parse\n"
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    original = corpus / "notes.md"
    original.write_bytes(scanned_bytes)
    scanned_sha = hashlib.sha256(scanned_bytes).hexdigest()

    sync_dir = tmp_path / "sync"
    sync_dir.mkdir()
    worker = tmp_path / "sync_worker.py"
    worker.write_text(
        "\n".join(
            [
                "import json, sys, time",
                "from pathlib import Path",
                "from groundly_rag.document import Block, Locator, Page",
                "from groundly_rag.document_io import _parse_key, write_document",
                "from groundly_rag.lifeline import parent_requests",
                f"sync = Path({str(sync_dir)!r})",
                "for line in parent_requests(sys.stdin):",
                "    req = json.loads(line)",
                "    (sync / 'parser_path.txt').write_text(req['in'])",
                "    (sync / 'before_read').write_text('1')",
                "    deadline = time.monotonic() + 10",
                "    while not (sync / 'ready_to_read').exists():",
                "        assert time.monotonic() < deadline, 'timed out waiting for swap'",
                "        time.sleep(0.01)",
                "    data = Path(req['in']).read_bytes()",
                "    (sync / 'parsed.bin').write_bytes(data)",
                "    (sync / 'done_read').write_text('1')",
                "    deadline = time.monotonic() + 10",
                "    while not (sync / 'done_restore').exists():",
                "        assert time.monotonic() < deadline, 'timed out waiting for restore'",
                "        time.sleep(0.01)",
                "    text = data.decode()",
                "    if req.get('mode') == 'document':",
                "        doc_key = _parse_key(req['key'])",
                (
                    "        pages = [Page(ordinal=0, physical_page=None, blocks=(Block("
                    "kind='text', text=text, heading_path=(), order=0, "
                    "locator=Locator(page=None, char_start=0, char_end=len(text))),))]"
                ),
                "        with Path(req['out']).open('wb') as fh:",
                "            write_document(fh, doc_key, pages)",
                "    else:",
                "        chunk = {'text': text, 'heading_path': None, 'page': 1, 'token_count': 1}",
                "        Path(req['out']).write_text(json.dumps({'pages': 1, 'chunks': [chunk]}))",
                "    reply = {'status': 'ok'}",
                "    if 'v' in req:",
                "        reply['v'] = req['v']",
                "    sys.stdout.write(json.dumps(reply) + '\\n')",
                "    sys.stdout.flush()",
            ]
        )
    )

    home = tmp_path / "home"
    app = create_rag(
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=[sys.executable, str(worker)],
    )
    body = {
        "subject": "demo",
        "representation": "default",
        "operation": "op-swap0001",
        "files": [
            {
                "source": "lec",
                "path": str(original),
                "relative_path": "notes.md",
                "sha256": scanned_sha,
            }
        ],
    }

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as client:
        task = asyncio.create_task(client.post("/index", json=body))
        for _ in range(1000):
            if (sync_dir / "before_read").exists():
                break
            await asyncio.sleep(0.01)
        assert (sync_dir / "before_read").exists()

        original.write_bytes(tampered_bytes)
        (sync_dir / "ready_to_read").write_text("1")

        for _ in range(1000):
            if (sync_dir / "done_read").exists():
                break
            await asyncio.sleep(0.01)
        assert (sync_dir / "done_read").exists()

        original.write_bytes(scanned_bytes)
        (sync_dir / "done_restore").write_text("1")

        resp = await task

    *outcomes, done = [json.loads(line) for line in resp.text.splitlines()]
    assert done == {"done": True, "cancelled": False}
    assert outcomes[0]["status"] == "indexed"
    parser_path = Path((sync_dir / "parser_path.txt").read_text())
    parsed = (sync_dir / "parsed.bin").read_bytes()
    assert parsed == scanned_bytes
    assert parser_path != original


@pytest.mark.parametrize(
    "linked_part",
    ["subjects", "demo", "extraction-cache", "prefix", "entry"],
)
def test_extraction_cache_never_follows_symlinks(tmp_path: Path, linked_part: str) -> None:
    import io

    from groundly_rag.document import Block, DocumentKey, Locator, Page
    from groundly_rag.document_io import write_document
    from groundly_rag.extraction_cache import CacheUnsafePathError, ExtractionCache

    key = DocumentKey(
        source="lec",
        relative_path="notes.md",
        source_sha256="a" * 64,
        adapter="docling",
        adapter_version="1.0.0",
        model_revisions={"docling-layout": "rev1"},
        format="md",
        settings={"ocr_lang": None},
    )
    digest = key.digest()
    prefix = digest[:2]
    filename = f"{digest}.jsonl.zst"

    buf = io.BytesIO()
    write_document(
        buf,
        key,
        [
            Page(
                ordinal=0,
                physical_page=1,
                blocks=(
                    Block(
                        kind="text",
                        text="outside",
                        heading_path=(),
                        order=0,
                        locator=Locator(page=1),
                    ),
                ),
            )
        ],
    )
    valid_bytes = buf.getvalue()

    home = tmp_path / "home"
    outside = tmp_path / "outside"
    outside.mkdir(parents=True)

    parts = ["subjects", "demo", "extraction-cache", prefix, filename]
    idx = {"subjects": 0, "demo": 1, "extraction-cache": 2, "prefix": 3, "entry": 4}[linked_part]
    link = home.joinpath(*parts[: idx + 1])
    link.parent.mkdir(parents=True, exist_ok=True)

    if linked_part == "entry":
        target = outside / filename
        target.write_bytes(valid_bytes)
        link.symlink_to(target)
    else:
        target_file = outside.joinpath(*parts[idx + 1 :])
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_bytes(valid_bytes)
        link.symlink_to(outside, target_is_directory=True)

    cache = ExtractionCache(home / "subjects" / "demo" / "extraction-cache")
    with pytest.raises(CacheUnsafePathError), cache.open(key):
        pass

    if linked_part != "entry":
        # Remove the outside file so we can verify publish never writes into outside.
        target_file.unlink()
        with pytest.raises(CacheUnsafePathError):
            cache.publish(key, io.BytesIO(valid_bytes))
        assert not target_file.exists()


def test_extraction_cache_rejects_hardlinked_entry(tmp_path: Path) -> None:
    import io

    from groundly_rag.document import Block, DocumentKey, Locator, Page
    from groundly_rag.document_io import write_document
    from groundly_rag.extraction_cache import CacheUnsafePathError, ExtractionCache

    key = DocumentKey(
        source="lec",
        relative_path="notes.md",
        source_sha256="b" * 64,
        adapter="docling",
        adapter_version="1.0.0",
        model_revisions={"docling-layout": "rev1"},
        format="md",
        settings={"ocr_lang": None},
    )
    buf = io.BytesIO()
    write_document(
        buf,
        key,
        [
            Page(
                ordinal=0,
                physical_page=1,
                blocks=(
                    Block(
                        kind="text",
                        text="hardlinked",
                        heading_path=(),
                        order=0,
                        locator=Locator(page=1),
                    ),
                ),
            )
        ],
    )
    buf.seek(0)

    cache_root = tmp_path / "subjects" / "demo" / "extraction-cache"
    cache = ExtractionCache(cache_root)
    cache.publish(key, buf)

    digest = key.digest()
    entry = cache_root / digest[:2] / f"{digest}.jsonl.zst"
    extra = tmp_path / "extra_hardlink"
    os.link(entry, extra)

    with pytest.raises(CacheUnsafePathError), cache.open(key):
        pass


def test_formats_skip_reason_and_sha256_refuse_symlinks_and_fifos(tmp_path: Path) -> None:
    import errno
    import threading

    from groundly_rag.extraction import formats
    from groundly_rag.pipeline import _sha256

    target = tmp_path / "secret.txt"
    target.write_text("private secret text")
    link_txt = tmp_path / "link.txt"
    link_txt.symlink_to(target)

    with pytest.raises(OSError) as link_err:
        formats.skip_reason(link_txt)
    assert link_err.value.errno == errno.ELOOP

    with pytest.raises(OSError) as sha_err:
        _sha256(link_txt)
    assert sha_err.value.errno == errno.ELOOP

    # Hardlinked regular user source files must continue to work.
    hardlink = tmp_path / "hardlink.txt"
    os.link(target, hardlink)
    assert formats.skip_reason(hardlink) is None
    assert _sha256(hardlink) == hashlib.sha256(b"private secret text").hexdigest()

    if hasattr(os, "mkfifo"):
        fifo_txt = tmp_path / "pipe.txt"
        os.mkfifo(fifo_txt)

        results: list[object] = []

        def run_skip() -> None:
            try:
                results.append(formats.skip_reason(fifo_txt))
            except OSError as exc:
                results.append(exc)

        def run_sha() -> None:
            try:
                results.append(_sha256(fifo_txt))
            except OSError as exc:
                results.append(exc)

        t_skip = threading.Thread(target=run_skip, daemon=True)
        t_skip.start()
        t_skip.join(timeout=0.5)
        assert not t_skip.is_alive(), "formats.skip_reason blocked on FIFO"
        assert [r.strerror for r in results] == ["not a regular file"]

        results.clear()
        t_sha = threading.Thread(target=run_sha, daemon=True)
        t_sha.start()
        t_sha.join(timeout=0.5)
        if t_sha.is_alive():
            # Unblock a hanging open(FIFO) on RED so the daemon thread exits cleanly.
            fd = os.open(fifo_txt, os.O_WRONLY | os.O_NONBLOCK)
            os.close(fd)
            pytest.fail("_sha256 blocked on FIFO")
        assert len(results) == 1 and isinstance(results[0], OSError)


async def test_removing_a_subject_deletes_its_copies_and_leaves_its_linked_folder(core, tmp_path):
    _app, client = core
    linked, copied = tmp_path / "linked", tmp_path / "copied"
    for folder in (linked, copied):
        folder.mkdir()
        (folder / "notes.md").write_text(f"# {folder.name}\n\nA page fault occurs.")
    assert (await indexed(client, "demo", path=str(linked)))["state"] == "succeeded"
    assert (await indexed(client, "demo", path=str(copied), copy=True))["state"] == "succeeded"
    assert (tmp_path / "home/subjects/demo/materials/copied/notes.md").is_file()
    before = (_tree_digest(linked), _tree_digest(copied))
    r = await client.post("/api/subjects/demo/remove", json={})
    assert r.status_code == 200, r.text
    assert (_tree_digest(linked), _tree_digest(copied)) == before
    assert not (tmp_path / "home/subjects/demo").exists()
