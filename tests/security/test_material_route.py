"""Security and confinement tests for the inline PDF material route."""

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import pytest
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.modules.subjects import Manifest, Material, Source
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore

from tests.conftest import indexed

FIXTURE_PDF = Path(__file__).parents[1] / "fixtures/corpus/Lectures/01-processes.pdf"
SECRET_PDF = b"%PDF-1.4\n%SECRET_OUTSIDE_CONTENT\n%%EOF\n"


@dataclass(frozen=True)
class CorpusFixture:
    home: Path
    course: Path
    outside: Path
    pdf_bytes: bytes


def _material(
    source: str,
    relative_path: str,
    *,
    status: str | None = "indexed",
    available: bool = True,
) -> Material:
    return Material(
        source=source,
        relative_path=relative_path,
        sha256="0" * 64,
        size=10,
        mtime_ns=1,
        status=status,  # type: ignore[arg-type]
        available=available,
        pages=1,
        chunks=1,
        error=None,
        indexed_at="2026-01-01T00:00:00Z",
    )


def _material_url(subject: str, source: str, relative_path: str) -> str:
    encoded_path = "/".join(quote(part, safe="") for part in relative_path.split("/"))
    return f"/s/{quote(subject, safe='')}/materials/{quote(source, safe='')}/{encoded_path}"


@pytest.fixture
async def corpus(core, tmp_path: Path) -> CorpusFixture:
    _app, _client = core
    home = tmp_path / "home"
    course = tmp_path / "corpus"
    outside = tmp_path / "outside"
    (course / "Lectures").mkdir(parents=True)
    (course / "Labs").mkdir(parents=True)
    outside.mkdir(parents=True)

    pdf_target = course / "Lectures" / "01-processes.pdf"
    shutil.copy(FIXTURE_PDF, pdf_target)
    (course / "Lectures" / "fake.pdf").write_text("<html>not a pdf</html>")
    (course / "Labs" / "README.md").write_text("# Labs\n\nMarkdown material.\n")
    (outside / "secret.pdf").write_bytes(SECRET_PDF)
    (outside / "Lectures").mkdir()
    (outside / "Lectures" / "01-processes.pdf").write_bytes(SECRET_PDF)

    FileRegistry(home).write_manifest(Manifest("demo", None, "2026-01-01T00:00:00Z"))
    FileRegistry(home).write_sources("demo", [Source("corpus", course.resolve())])
    await SqlSubjectStore(SubjectDatabase(home)).save(
        "demo",
        "default",
        [
            _material("corpus", "Lectures/01-processes.pdf"),
            _material("corpus", "Lectures/fake.pdf", status="failed"),
            _material("corpus", "Labs/README.md"),
        ],
    )
    return CorpusFixture(
        home=home,
        course=course,
        outside=outside,
        pdf_bytes=pdf_target.read_bytes(),
    )


async def test_a_linked_pdf_is_served_inline(core, corpus: CorpusFixture) -> None:
    _app, client = core
    r = await client.get("/s/demo/materials/corpus/Lectures/01-processes.pdf")
    assert r.status_code == 200
    assert r.content == corpus.pdf_bytes
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-length"] == str(len(corpus.pdf_bytes))
    assert r.headers["content-disposition"] == "inline"
    assert r.headers["x-content-type-options"] == "nosniff"


async def test_an_indexed_pdf_is_served_inline(core, tmp_path: Path) -> None:
    _app, client = core
    folder = tmp_path / "course"
    (folder / "Lectures").mkdir(parents=True)
    pdf = folder / "Lectures" / "01-processes.pdf"
    shutil.copy(FIXTURE_PDF, pdf)
    job = await indexed(client, "demo", path=str(folder))
    assert job["state"] == "succeeded"

    r = await client.get("/s/demo/materials/course/Lectures/01-processes.pdf")
    assert r.status_code == 200
    assert r.content == pdf.read_bytes()
    assert r.headers["content-disposition"] == "inline"
    assert r.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    "make",
    [
        "symlinked_file",
        "symlinked_folder",
        "encoded_dotdot",
        "unknown_file",
        "not_a_pdf_named_pdf",
        "markdown_material",
        "unknown_subject",
        "file_swapped_for_symlink",
        "malformed_materials_prefix",
    ],
)
async def test_the_material_route_refuses(core, corpus: CorpusFixture, make: str) -> None:
    _app, client = core
    store = SqlSubjectStore(SubjectDatabase(corpus.home))
    if make == "symlinked_file":
        (corpus.course / "Lectures" / "link.pdf").symlink_to(corpus.outside / "secret.pdf")
        await store.save("demo", "default", [_material("corpus", "Lectures/link.pdf")])
        path = "/s/demo/materials/corpus/Lectures/link.pdf"
    elif make == "symlinked_folder":
        (corpus.course / "LinkedDir").symlink_to(corpus.outside, target_is_directory=True)
        await store.save("demo", "default", [_material("corpus", "LinkedDir/secret.pdf")])
        path = "/s/demo/materials/corpus/LinkedDir/secret.pdf"
    elif make == "encoded_dotdot":
        path = "/s/demo/materials/corpus/Lectures/..%2F..%2Foutside%2Fsecret.pdf"
    elif make == "unknown_file":
        path = "/s/demo/materials/corpus/Lectures/unknown.pdf"
    elif make == "not_a_pdf_named_pdf":
        path = "/s/demo/materials/corpus/Lectures/fake.pdf"
    elif make == "markdown_material":
        path = "/s/demo/materials/corpus/Labs/README.md"
    elif make == "unknown_subject":
        path = "/s/missing/materials/corpus/Lectures/01-processes.pdf"
    elif make == "file_swapped_for_symlink":
        target = corpus.course / "Lectures" / "01-processes.pdf"
        target.unlink()
        target.symlink_to(corpus.outside / "secret.pdf")
        path = "/s/demo/materials/corpus/Lectures/01-processes.pdf"
    elif make == "malformed_materials_prefix":
        path = "/s/demo/materials/corpus"
    else:
        raise AssertionError(make)

    r = await client.get(path)
    assert r.status_code == 404
    assert r.text == "unknown material"
    assert "<div" not in r.text.lower()
    assert b"SECRET_OUTSIDE_CONTENT" not in r.content


async def test_the_material_route_checks_the_host(core, corpus: CorpusFixture) -> None:
    _app, client = core
    r = await client.get(
        "/s/demo/materials/corpus/Lectures/01-processes.pdf",
        headers={"Host": "evil.example:8765"},
    )
    assert r.status_code == 400
    r_origin = await client.get(
        "/s/demo/materials/corpus/Lectures/01-processes.pdf",
        headers={"Origin": "http://evil.example"},
    )
    assert r_origin.status_code == 403


@pytest.mark.parametrize(
    ("status", "available", "served"),
    [
        (None, True, True),
        ("failed", True, True),
        ("skipped", True, True),
        ("indexed", True, True),
        ("indexed", False, False),
        ("failed", False, False),
    ],
)
async def test_a_pdf_is_served_while_the_last_scan_found_it(
    core, corpus: CorpusFixture, status: str | None, available: bool, served: bool
) -> None:
    _app, client = core
    payload = b"%PDF-1.4\n%valid body\n%%EOF\n"
    (corpus.course / "Lectures" / "extra.pdf").write_bytes(payload)
    await SqlSubjectStore(SubjectDatabase(corpus.home)).save(
        "demo",
        "default",
        [_material("corpus", "Lectures/extra.pdf", status=status, available=available)],
    )
    r = await client.get("/s/demo/materials/corpus/Lectures/extra.pdf")
    assert r.status_code == (200 if served else 404)
    assert r.content == (payload if served else b"unknown material")


async def test_unrecorded_pdf_and_unlisted_source_are_refused(core, corpus: CorpusFixture) -> None:
    _app, client = core
    (corpus.course / "Lectures" / "unrecorded.pdf").write_bytes(b"%PDF-1.4\nunrecorded\n")
    r_unrecorded = await client.get("/s/demo/materials/corpus/Lectures/unrecorded.pdf")
    assert r_unrecorded.status_code == 404 and r_unrecorded.text == "unknown material"

    FileRegistry(corpus.home).write_sources("demo", [])
    r_unlisted = await client.get("/s/demo/materials/corpus/Lectures/01-processes.pdf")
    assert r_unlisted.status_code == 404 and r_unlisted.text == "unknown material"


async def test_source_folder_swapped_for_symlink_is_refused(core, corpus: CorpusFixture) -> None:
    _app, client = core
    moved = corpus.course.parent / "moved"
    corpus.course.rename(moved)
    corpus.course.symlink_to(corpus.outside, target_is_directory=True)
    r = await client.get("/s/demo/materials/corpus/Lectures/01-processes.pdf")
    assert r.status_code == 404
    assert r.text == "unknown material"
    assert b"SECRET_OUTSIDE_CONTENT" not in r.content


@pytest.mark.parametrize(
    "bad_path",
    [
        "/s/demo/materials",
        "/s/demo/materials/",
        "/s/demo/materials/corpus",
        "/s/demo/materials/corpus/",
        "/s//materials/corpus/Lectures/01-processes.pdf",
        "/s/demo/materials//Lectures/01-processes.pdf",
        "/s/demo%2Fsub/materials/corpus/Lectures/01-processes.pdf",
        "/s/demo/materials/corpus/%2e%2e/outside/secret.pdf",
        "/s/demo/materials/corpus/%2E%2E%2Foutside%2Fsecret.pdf",
        "/s/demo/materials/corpus/%2e",
        "/s/demo/materials/corpus/%2e%2e",
        "/s/bad name/materials/corpus/Lectures/01-processes.pdf",
        "/s/demo/materials/bad source/Lectures/01-processes.pdf",
    ],
)
async def test_malformed_material_paths_never_return_index_html(
    core, corpus: CorpusFixture, bad_path: str
) -> None:
    _app, client = core
    r = await client.get(bad_path)
    assert r.status_code == 404
    assert r.text == "unknown material"


async def test_spa_routes_with_subject_named_materials_still_serve_index(core) -> None:
    _app, client = core
    for path in ("/s/materials", "/s/materials/test"):
        r = await client.get(path)
        assert r.status_code == 200
        assert "<div" in r.text and "groundly" in r.text.lower()


async def test_encoded_filenames_single_decode_only(core, corpus: CorpusFixture) -> None:
    _app, client = core
    store = SqlSubjectStore(SubjectDatabase(corpus.home))
    (corpus.course / "Curs ă").mkdir()
    samples = {
        "Curs ă/01 intro.pdf": b"%PDF-1.4\n%unicode\n",
        "a%20b.pdf": b"%PDF-1.4\n%percent\n",
        "a#b.pdf": b"%PDF-1.4\n%hash\n",
    }
    for rel, content in samples.items():
        (corpus.course / rel).write_bytes(content)
    await store.save("demo", "default", [_material("corpus", rel) for rel in samples])

    for rel, content in samples.items():
        r = await client.get(_material_url("demo", "corpus", rel))
        assert r.status_code == 200, rel
        assert r.content == content


def test_material_route_is_excluded_from_openapi(core) -> None:
    app, _client = core
    assert all("materials" not in path for path in app.openapi()["paths"])


def test_local_material_files_confinement_and_fd_hygiene(tmp_path: Path) -> None:
    from groundly_server.modules.subjects.adapters.material_files import LocalMaterialFiles
    from groundly_server.modules.subjects.ports import MaterialUnreadable

    files = LocalMaterialFiles()
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.pdf"
    secret.write_bytes(SECRET_PDF)

    valid_bytes = b"%PDF-1.4\nhello world\n"
    (root / "sub" / "ok.pdf").write_bytes(valid_bytes)
    (root / "empty.pdf").write_bytes(b"")
    (root / "short.pdf").write_bytes(b"%PDF")
    (root / "text.pdf").write_bytes(b"plain text")
    (root / "sub" / "link.pdf").symlink_to(secret)
    (root / "linkdir").symlink_to(outside, target_is_directory=True)
    fifo = root / "pipe.pdf"
    os.mkfifo(fifo)

    symlink_root = tmp_path / "symroot"
    symlink_root.symlink_to(root, target_is_directory=True)

    fd_dir = Path("/dev/fd") if Path("/dev/fd").is_dir() else Path("/proc/self/fd")
    before_fds = len(list(fd_dir.iterdir()))

    fh, size = files.open_pdf(root, "sub/ok.pdf")
    try:
        assert size == len(valid_bytes)
        assert fh.read() == valid_bytes
    finally:
        fh.close()

    for bad_root, bad_rel in [
        (root, ""),
        (root, "."),
        (root, ".."),
        (root, "/sub/ok.pdf"),
        (root, "sub/"),
        (root, "sub//ok.pdf"),
        (root, "sub/./ok.pdf"),
        (root, "sub/../sub/ok.pdf"),
        (root, "sub/ok\x00.pdf"),
        (root, "sub"),
        (root, "empty.pdf"),
        (root, "short.pdf"),
        (root, "text.pdf"),
        (root, "sub/link.pdf"),
        (root, "linkdir/secret.pdf"),
        (root, "pipe.pdf"),
        (symlink_root, "sub/ok.pdf"),
        (tmp_path / "missing", "ok.pdf"),
    ]:
        with pytest.raises(MaterialUnreadable, match="unknown material"):
            files.open_pdf(bad_root, bad_rel)

    after_fds = len(list(fd_dir.iterdir()))
    assert after_fds == before_fds


async def test_large_pdf_streams_in_multiple_chunks_and_closes_handle(
    core, corpus: CorpusFixture
) -> None:
    _app, client = core
    large_pdf = b"%PDF-1.4\n" + (b"0123456789abcdef" * 16_000) + b"\n%%EOF\n"
    assert len(large_pdf) > 65536 * 3
    (corpus.course / "Lectures" / "large.pdf").write_bytes(large_pdf)
    await SqlSubjectStore(SubjectDatabase(corpus.home)).save(
        "demo", "default", [_material("corpus", "Lectures/large.pdf")]
    )

    fd_dir = Path("/dev/fd") if Path("/dev/fd").is_dir() else Path("/proc/self/fd")
    before_fds = len(list(fd_dir.iterdir()))
    r = await client.get("/s/demo/materials/corpus/Lectures/large.pdf")
    after_fds = len(list(fd_dir.iterdir()))

    assert r.status_code == 200
    assert r.content == large_pdf
    assert r.headers["content-length"] == str(len(large_pdf))
    assert after_fds == before_fds


async def test_unnormalized_dotdot_in_raw_asgi_path_is_refused(core, corpus: CorpusFixture) -> None:
    app, _client = core
    sent: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/s/demo/materials/corpus/Lectures/../../outside/secret.pdf",
        "raw_path": b"/s/demo/materials/corpus/Lectures/../../outside/secret.pdf",
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1:8765")],
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", 8765),
    }
    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    assert start["status"] == 404
    assert body == b"unknown material"
    assert b"SECRET_OUTSIDE_CONTENT" not in body


async def test_open_material_handler_always_raises_material_unreadable(
    tmp_path: Path,
) -> None:
    from groundly_server.modules.subjects import MaterialUnreadable, OpenMaterial
    from groundly_server.modules.subjects.adapters import LocalMaterialFiles
    from groundly_server.modules.subjects.application import OpenMaterialHandler

    home = tmp_path / "home"
    course = tmp_path / "corpus"
    course.mkdir()
    registry = FileRegistry(home)
    store = SqlSubjectStore(SubjectDatabase(home))
    handler = OpenMaterialHandler(registry, store, LocalMaterialFiles())

    registry.write_manifest(Manifest("demo", None, "2026-01-01T00:00:00Z"))
    registry.write_sources("demo", [Source("corpus", course.resolve())])

    for q in [
        OpenMaterial("../bad", "corpus", "a.pdf"),
        OpenMaterial("demo", "../bad", "a.pdf"),
        OpenMaterial("missing", "corpus", "a.pdf"),
        OpenMaterial("demo", "other", "a.pdf"),
        OpenMaterial("demo", "corpus", "missing.pdf"),
    ]:
        with pytest.raises(MaterialUnreadable, match=r"^unknown material$"):
            await handler.handle(q)


async def test_symlink_above_the_linked_root_cannot_redirect_pdf_reads(core, corpus):
    _, client = core
    parent = corpus.home.parent.resolve() / "courses"
    parent.mkdir()
    root = parent / "course"
    corpus.course.rename(root)
    FileRegistry(corpus.home).write_sources("demo", [Source("corpus", root)])
    url = "/s/demo/materials/corpus/Lectures/01-processes.pdf"
    assert (await client.get(url)).content == corpus.pdf_bytes

    parent.rename(parent.with_name("original"))
    other = parent.with_name("other")
    other.mkdir()
    corpus.outside.rename(other / "course")
    parent.symlink_to(other, target_is_directory=True)
    response = await client.get(url)
    assert response.status_code == 404
    assert response.text == "unknown material"


async def test_no_confined_open_support_refuses_only_pdf_reads(core, corpus, monkeypatch):
    _, client = core
    monkeypatch.setattr(os, "supports_dir_fd", set())
    assert (
        await client.get("/s/demo/materials/corpus/Lectures/01-processes.pdf")
    ).status_code == 404
    assert (await client.get("/api/subjects/demo/outline")).status_code == 200


async def _copied(corpus: CorpusFixture, *paths: str) -> Path:
    """The demo subject with one copied source holding a PDF; returns the copy's folder."""
    registry = FileRegistry(corpus.home)
    root = registry.copy_path("demo", "notes")
    registry.write_sources("demo", [Source("notes", root, "copied")])
    root.mkdir(parents=True)
    (root / "own.pdf").write_bytes(corpus.pdf_bytes)
    await SqlSubjectStore(SubjectDatabase(corpus.home)).save(
        "demo", "default", [_material("notes", path) for path in ("own.pdf", *paths)]
    )
    return root


async def test_a_copied_pdf_is_served_from_the_subjects_own_folder(
    core, corpus: CorpusFixture
) -> None:
    _app, client = core
    root = await _copied(corpus)
    assert root == corpus.home.resolve() / "subjects/demo/materials/notes"

    r = await client.get("/s/demo/materials/notes/own.pdf")

    assert r.status_code == 200
    assert r.content == corpus.pdf_bytes


async def test_a_link_inside_the_copy_is_not_followed(core, corpus: CorpusFixture) -> None:
    _app, client = core
    root = await _copied(corpus, "link.pdf", "secret.pdf")
    (root / "link.pdf").symlink_to(corpus.outside / "secret.pdf")

    r = await client.get("/s/demo/materials/notes/link.pdf")
    assert r.status_code == 404 and r.text == "unknown material"

    shutil.rmtree(root)
    root.symlink_to(corpus.outside, target_is_directory=True)
    r = await client.get("/s/demo/materials/notes/secret.pdf")
    assert r.status_code == 404 and r.text == "unknown material"
