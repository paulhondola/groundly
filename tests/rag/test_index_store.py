import contextlib
import hashlib
import json
import random
import re
import sqlite3
import struct
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from groundly_contracts.rag import RagFile
from groundly_rag.app import create_app
from groundly_rag.channels import CHANNELS
from groundly_rag.chunking import Passage, SourceSpan
from groundly_rag.document import Block, Locator, Page
from groundly_rag.embedder import HashEmbedder
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.index_store import (
    CLEAN,
    SCHEMA_VERSION,
    IndexMissing,
    IndexOutdated,
    IndexStore,
    RepresentationMismatch,
    passage_handle,
)
from groundly_rag.reranker import OverlapReranker
from groundly_rag.retrieval import encode_queries, search
from groundly_rag.spool import stage_vectors

A, B = "a" * 64, "b" * 64


def _chunks(*texts, page=1):
    return [ChunkData(text=t, heading_path="1 Processes", page=page, token_count=5) for t in texts]


def test_a_handle_names_one_passage_of_one_revision():
    base = ("lec", "L/01.pdf", A, 0, 2, "round robin")
    h = passage_handle(*base)
    assert re.fullmatch(r"[0-9a-f]{16}", h) and passage_handle(*base) == h
    changed = [
        ("x", *base[1:]),
        ("lec", "L/02.pdf", *base[2:]),
        ("lec", "L/01.pdf", B, 0, 2, "round robin"),
        (*base[:3], 1, 2, "round robin"),
        (*base[:4], 3, "round robin"),
        (*base[:5], "round robin."),
    ]
    assert len({h, *(passage_handle(*c) for c in changed)}) == 7


def test_identical_passages_on_one_page_get_different_handles(tmp_path):
    store, emb = IndexStore(tmp_path / "index.db"), HashEmbedder()
    twice = _chunks("same words", "same words", page=1)
    store.replace_file("lec", "a.pdf", A, twice, emb.encode([c.text for c in twice]))
    chunks = store.page_chunks("lec", "a.pdf", 1)
    assert len({c.handle for c in chunks}) == 2
    assert [c.handle for c in chunks] == [
        passage_handle("lec", "a.pdf", A, i, 1, "same words") for i in range(2)
    ]
    store.close()


def test_replace_file_stores_and_replaces_chunks_and_channels(tmp_path):
    events = []

    class RecordingChannel:
        name = "rec"
        ddl = ("CREATE TABLE IF NOT EXISTS rec_marks(chunk_id INTEGER PRIMARY KEY)",)

        def write(self, conn, chunk_id, text, encoded) -> None:
            events.append(("write", chunk_id, text))
            conn.execute("INSERT INTO rec_marks(chunk_id) VALUES (?)", (chunk_id,))

        def delete(self, conn, chunk_ids) -> None:
            events.append(("delete", list(chunk_ids)))
            conn.executemany("DELETE FROM rec_marks WHERE chunk_id = ?", [(i,) for i in chunk_ids])

        def search(self, conn, query, k, filtered=False) -> list[int]:
            return []

    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db", channels=(RecordingChannel(),))
    a = _chunks("round-robin gives a fixed time quantum", page=2)
    b = _chunks("deadlock needs circular wait", page=3)
    store.replace_file("lec", "L/01.pdf", A, a + b, emb.encode([c.text for c in a + b]))
    assert events == [
        ("delete", []),
        ("write", 1, "round-robin gives a fixed time quantum"),
        ("write", 2, "deadlock needs circular wait"),
    ]
    assert store.chunks([]) == {}
    resolved = store.chunks([1, 2, 1])
    assert resolved[2][0] == "lec"
    assert resolved[2][1] == "L/01.pdf"
    assert (resolved[2][2].page, resolved[2][2].sha256) == (3, A)
    assert store.conn.execute("SELECT COUNT(*) FROM rec_marks").fetchone()[0] == 2

    events.clear()
    store.replace_file("lec", "L/01.pdf", B, a, emb.encode([a[0].text]))
    assert events == [
        ("delete", [1, 2]),
        ("write", 1, "round-robin gives a fixed time quantum"),
    ]
    assert [(f.relative_path, f.sha256) for f in store.indexed()] == [("L/01.pdf", B)]
    assert store.conn.execute("SELECT COUNT(*) FROM rec_marks").fetchone()[0] == 1
    store.close()


def test_index_db_is_wal_versioned_and_names_its_model(tmp_path):
    IndexStore(tmp_path / "index.db").close()
    with sqlite3.connect(tmp_path / "index.db") as c:
        assert c.execute("pragma journal_mode").fetchone()[0] == "wal"
        assert c.execute("pragma user_version").fetchone()[0] == SCHEMA_VERSION
    assert json.loads((tmp_path / "manifest.json").read_text())["hf_revision"]


def test_a_newer_index_db_is_refused_by_name(tmp_path):
    IndexStore(tmp_path / "index.db").close()
    newer = SCHEMA_VERSION + 1
    with sqlite3.connect(tmp_path / "index.db") as c:
        c.execute(f"pragma user_version = {newer}")
    with pytest.raises(
        RuntimeError, match=rf"index\.db was written by a newer Groundly \(schema {newer}\)"
    ):
        IndexStore(tmp_path / "index.db")


def test_an_index_from_an_earlier_schema_is_outdated_and_rebuilt_on_write(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db")
    store.replace_file("a", "x.md", A, _chunks("alpha"), emb.encode(["alpha"]))
    store.close()
    with sqlite3.connect(tmp_path / "index.db") as c:
        c.execute(f"pragma user_version = {SCHEMA_VERSION - 1}")
    with pytest.raises(IndexOutdated):
        IndexStore(tmp_path / "index.db", read_only=True)
    store = IndexStore(tmp_path / "index.db")
    assert store.indexed() == []  # derived data, rebuilt from empty by the run that opened it
    store.close()
    IndexStore(tmp_path / "index.db", read_only=True).close()


def test_an_index_built_by_another_embedding_model_is_outdated(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db")
    store.replace_file("a", "x.md", A, _chunks("alpha"), emb.encode(["alpha"]))
    store.close()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({**json.loads(manifest.read_text()), "hf_revision": "other"}))
    with pytest.raises(IndexOutdated):
        IndexStore(tmp_path / "index.db", read_only=True)
    store = IndexStore(tmp_path / "index.db")
    assert store.indexed() == []
    assert json.loads(manifest.read_text())["hf_revision"] != "other"
    store.close()


def test_a_read_only_store_never_creates_files(tmp_path):
    with pytest.raises(IndexMissing):
        IndexStore(tmp_path / "gone" / "index.db", read_only=True)
    assert list(tmp_path.iterdir()) == []


def test_two_sources_with_the_same_path_keep_separate_chunks(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db")
    for source, text in (("a", "alpha"), ("b", "beta")):
        store.replace_file(source, "README.md", A, _chunks(text), emb.encode([text]))
    store.replace_file("a", "README.md", None, [], [])
    assert {h.source for h in search(store, emb, OverlapReranker(), "beta", 8)} == {"b"}
    store.close()


def test_page_chunks_returns_one_page_in_order_or_the_whole_file(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db")
    a_chunks = _chunks("p1a", "p1b", page=1) + _chunks("p2", page=2)
    b_chunks = _chunks("other", page=1)
    store.replace_file("s", "a.pdf", A, a_chunks, emb.encode([c.text for c in a_chunks]))
    store.replace_file("s", "b.pdf", B, b_chunks, emb.encode([c.text for c in b_chunks]))

    p1 = store.page_chunks("s", "a.pdf", 1)
    assert [c.text for c in p1] == ["p1a", "p1b"]
    assert all(c.page == 1 and c.sha256 == A for c in p1)

    whole = store.page_chunks("s", "a.pdf", None)
    assert [c.text for c in whole] == ["p1a", "p1b", "p2"]
    assert [c.page for c in whole] == [1, 1, 2]
    assert all(c.sha256 == A for c in whole)

    assert store.page_chunks("s", "a.pdf", 3) == []
    assert store.page_chunks("s", "a.pdf", 2**63) == []
    assert store.page_chunks("s", "zz.pdf", 1) == []
    assert store.page_chunks("other", "a.pdf", 1) == []
    store.close()


def test_passages_are_found_by_handle(tmp_path):
    store, emb = IndexStore(tmp_path / "index.db"), HashEmbedder()
    a_chunks = [ChunkData(text="alpha", heading_path="H1", page=3, token_count=1)]
    b_chunks = [ChunkData(text="beta", heading_path=None, page=None, token_count=1)]
    store.replace_file("s", "a.pdf", A, a_chunks, emb.encode(["alpha"]))
    store.replace_file("t", "b.md", B, b_chunks, emb.encode(["beta"]))
    ha = passage_handle("s", "a.pdf", A, 0, 3, "alpha")
    hb = passage_handle("t", "b.md", B, 0, None, "beta")

    found = {p.handle: p for p in store.passages([ha, "0" * 16, hb])}
    assert set(found) == {ha, hb}
    a, b = found[ha], found[hb]
    assert (a.source, a.relative_path, a.sha256, a.page, a.heading_path, a.text) == (
        "s", "a.pdf", A, 3, "H1", "alpha"
    )  # fmt: skip
    assert (b.source, b.relative_path, b.sha256, b.page, b.text) == ("t", "b.md", B, None, "beta")

    other = [ChunkData(text="alpha", heading_path="H1", page=3, token_count=1)]
    store.replace_file("s", "a.pdf", B, other, emb.encode(["alpha"]))
    assert [p.handle for p in store.passages([ha])] == []
    store.close()


def test_headings_list_each_files_pages_in_order(tmp_path):
    store, emb = IndexStore(tmp_path / "index.db"), HashEmbedder()

    def add(relative_path, *passages):
        chunks = [ChunkData(text="t", heading_path=h, page=p, token_count=1) for p, h in passages]
        store.replace_file("src", relative_path, A, chunks, emb.encode([c.text for c in chunks]))

    add("week_1/a.md", (1, "B"), (1, "A"), (1, "B"), (1, None), (2, "B"), (2, ""))
    add("weekX1/b.md", (None, "X"))
    add("week_1.md", (1, None))

    def paths(prefix):
        return [f.relative_path for f in store.headings("src", prefix)]

    assert paths(None) == ["weekX1/b.md", "week_1.md", "week_1/a.md"]
    assert paths("week_1") == ["week_1/a.md"]
    assert paths("week_1/a.md") == ["week_1/a.md"]
    assert paths("week%") == [] and store.headings("other", None) == []
    [file] = store.headings("src", "week_1")
    assert file.sha256 == A
    assert [(h.page, h.heading_path) for h in file.headings] == [(1, "B"), (1, "A"), (2, "B")]
    assert store.headings("src", "week_1.md")[0].headings == []
    store.close()


async def test_an_older_schema_index_is_refused_for_search_and_rebuilt_by_the_next_index(
    tmp_path,
):
    note = tmp_path / "note.txt"
    note.write_text("round robin quantum scheduling")
    sha = hashlib.sha256(note.read_bytes()).hexdigest()
    stub = [sys.executable, str(Path(__file__).parent / "stub_worker.py")]
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=stub,
    )
    body = {
        "subject": "os",
        "representation": "default",
        "operation": "op-schema1",
        "files": [{"source": "lec", "path": str(note), "relative_path": "note.txt", "sha256": sha}],
    }
    index_db = tmp_path / "subjects" / "os" / "representations" / "default" / "index.db"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as client:
        r_idx = await client.post("/index", json=body)
        assert r_idx.status_code == 200
        assert (
            await client.post(
                "/search", json={"subject": "os", "representation": "default", "query": "quantum"}
            )
        ).status_code == 200

        with sqlite3.connect(index_db) as c:
            c.execute(f"PRAGMA user_version = {SCHEMA_VERSION - 1}")

        r_stale = await client.post(
            "/search", json={"subject": "os", "representation": "default", "query": "quantum"}
        )
        assert r_stale.status_code == 404
        assert "outdated" in r_stale.json()["detail"]

        r_rebuild = await client.post("/index", json={**body, "operation": "op-schema2"})
        assert r_rebuild.status_code == 200
        r_after = await client.post(
            "/search", json={"subject": "os", "representation": "default", "query": "quantum"}
        )
        assert r_after.status_code == 200
        assert len(r_after.json()["hits"]) == 1

    with sqlite3.connect(index_db) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


@pytest.mark.parametrize("key", ["kind", "id"])
def test_a_different_representation_is_not_queried(tmp_path, key):
    path = tmp_path / "index.db"
    store = IndexStore(path)
    store.replace_file("s", "a.md", A, _chunks("apple"), HashEmbedder().encode(["apple"]))
    store.close()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({**json.loads(manifest.read_text()), key: "other"}))
    for read_only in (True, False):
        with pytest.raises(RepresentationMismatch):
            IndexStore(path, read_only=read_only)
    assert json.loads(manifest.read_text())[key] == "other"


def test_a_symlinked_manifest_is_never_used_or_overwritten(tmp_path):
    other = tmp_path / "other.json"
    other.write_text("unrelated")
    (tmp_path / "manifest.json").symlink_to(other)
    with pytest.raises(RepresentationMismatch, match="symlink"):
        IndexStore(tmp_path / "index.db")
    assert other.read_text() == "unrelated"
    assert not (tmp_path / "index.db").exists()


@pytest.mark.parametrize(
    "filename", ["index.db", "index.db-wal", "index.db-shm", "index.db-journal"]
)
def test_a_symlinked_sqlite_file_is_refused(tmp_path, filename):
    other = tmp_path / "other"
    other.write_bytes(b"untouched")
    (tmp_path / filename).symlink_to(other)
    for read_only in (True, False):
        with pytest.raises(RepresentationMismatch, match="symlink"):
            IndexStore(tmp_path / "index.db", read_only=read_only)
    assert other.read_bytes() == b"untouched"


def test_an_unrecognized_manifest_is_not_replaced(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text("[]")
    with pytest.raises(RepresentationMismatch):
        IndexStore(tmp_path / "index.db")
    assert manifest.read_text() == "[]"
    assert not (tmp_path / "index.db").exists()


def test_unreadable_manifest_cannot_trigger_rebuild(tmp_path, monkeypatch):
    path = tmp_path / "index.db"
    store = IndexStore(path)
    store.replace_file("s", "a.md", A, _chunks("apple"), HashEmbedder().encode(["apple"]))
    store.close()
    with monkeypatch.context() as patch:

        def unreadable(*args, **kwargs):
            raise PermissionError

        patch.setattr(Path, "read_text", unreadable)
        with pytest.raises(RepresentationMismatch, match="cannot read"):
            IndexStore(path)
    store = IndexStore(path, read_only=True)
    assert store.indexed()[0].sha256 == A
    store.close()


def test_staged_swap_rolls_back_all_channels(tmp_path):
    emb = HashEmbedder()
    index_path = tmp_path / "index.db"
    file_a = RagFile(source="lec", path=str(tmp_path / "a.pdf"), relative_path="a.pdf", sha256=A)
    file_b = RagFile(source="lec", path=str(tmp_path / "a.pdf"), relative_path="a.pdf", sha256=B)

    class _StubChunker:
        def __init__(self, label: str) -> None:
            self._label = label

        def chunks(self, page: Page):
            for idx, block in enumerate(page.blocks):
                yield Passage(
                    text=f"{self._label} body {idx}",
                    ranking_text=f"Heading > {self._label} body {idx}",
                    page=page.physical_page,
                    heading_path=("Heading",),
                    source_spans=(
                        SourceSpan(
                            block_order=block.order,
                            start=0,
                            end=len(block.text),
                            locator=block.locator,
                        ),
                    ),
                    token_count=6,
                )

    def _page(text: str) -> list[Page]:
        return [
            Page(
                ordinal=1,
                physical_page=1,
                blocks=(
                    Block(
                        kind="paragraph",
                        text=text,
                        heading_path=("Heading",),
                        order=0,
                        locator=Locator(page=1),
                    ),
                ),
            )
        ]

    spool_a = tmp_path / "spool_a.db"
    assert stage_vectors(_page("alpha"), _StubChunker("alpha"), emb, spool_a) == 1
    writer = IndexStore(index_path)
    writer.replace_staged(file_a, spool_a)

    reader = IndexStore(index_path, read_only=True)
    old_revision_hits = search(reader, emb, OverlapReranker(), "alpha", k=5)
    assert len(old_revision_hits) == 1
    assert old_revision_hits[0].sha256 == A

    class _FailingFinalChannel:
        name = "fail_final"
        ddl = ("CREATE TABLE IF NOT EXISTS fail_marks(chunk_id INTEGER PRIMARY KEY)",)

        def write(self, conn, chunk_id, text, encoded) -> None:
            raise RuntimeError("injected final channel failure")

        def delete(self, conn, chunk_ids) -> None:
            pass

        def search(self, conn, query, k, filtered=False) -> list[int]:
            return []

    failing_writer = IndexStore(index_path, channels=(*CHANNELS, _FailingFinalChannel()))
    spool_b = tmp_path / "spool_b.db"
    assert stage_vectors(_page("omega"), _StubChunker("omega"), emb, spool_b) == 1

    with pytest.raises(RuntimeError, match="injected final channel failure"):
        failing_writer.replace_staged(file_b, spool_b)

    visible_after = search(reader, emb, OverlapReranker(), "alpha", k=5)
    assert visible_after == old_revision_hits
    assert [(f.relative_path, f.sha256) for f in reader.indexed()] == [("a.pdf", A)]
    assert reader.conn.execute("SELECT text FROM chunks").fetchall() == [("alpha body 0",)]
    assert (
        reader.conn.execute(
            "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH 'omega'"
        ).fetchall()
        == []
    )

    failing_writer.close()
    reader.close()
    writer.close()


def test_staged_swap_batched_delete_and_lost_index_rebuild(tmp_path):
    emb = HashEmbedder()
    index_path = tmp_path / "index.db"
    file_a = RagFile(
        source="lec", path=str(tmp_path / "big.pdf"), relative_path="big.pdf", sha256=A
    )
    file_b = RagFile(
        source="lec", path=str(tmp_path / "big.pdf"), relative_path="big.pdf", sha256=B
    )

    class _MultiChunker:
        def __init__(self, count: int, label: str) -> None:
            self._count = count
            self._label = label

        def chunks(self, page: Page):
            for idx in range(self._count):
                yield Passage(
                    text=f"{self._label} item {idx}",
                    ranking_text=f"TopicHeading > {self._label} item {idx}",
                    page=page.physical_page,
                    heading_path=("TopicHeading",),
                    source_spans=(
                        SourceSpan(block_order=0, start=0, end=5, locator=Locator(page=1)),
                    ),
                    token_count=5,
                )

    pages = [
        Page(
            ordinal=1,
            physical_page=1,
            blocks=(
                Block(
                    kind="paragraph",
                    text="body",
                    heading_path=("TopicHeading",),
                    order=0,
                    locator=Locator(page=1),
                ),
            ),
        )
    ]

    spool_a = tmp_path / "spool_a.db"
    assert stage_vectors(pages, _MultiChunker(270, "old"), emb, spool_a) == 270
    writer = IndexStore(index_path)
    writer.replace_staged(file_a, spool_a)
    assert writer.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 270
    # The same passages written through replace_file get the same handles, past one read batch.
    direct = IndexStore(tmp_path / "direct" / "index.db")
    same = _chunks(*(f"old item {i}" for i in range(270)))
    direct.replace_file("lec", "big.pdf", A, same, emb.encode([c.text for c in same]))
    assert [c.handle for c in writer.page_chunks("lec", "big.pdf", None)] == [
        c.handle for c in direct.page_chunks("lec", "big.pdf", None)
    ]
    direct.close()

    spool_b = tmp_path / "spool_b.db"
    assert stage_vectors(pages, _MultiChunker(3, "fresh"), emb, spool_b) == 3
    writer.replace_staged(file_b, spool_b)
    assert writer.conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 3
    assert writer.conn.execute("SELECT COUNT(*) FROM vectors").fetchone()[0] == 3
    assert [(f.relative_path, f.sha256) for f in writer.indexed()] == [("big.pdf", B)]
    writer.close()

    # A lost index.db raises IndexMissing on read-only open and rebuilds on writable open.
    index_path.unlink()
    with pytest.raises(IndexMissing):
        IndexStore(index_path, read_only=True)
    rebuilt = IndexStore(index_path)
    assert rebuilt.indexed() == []
    rebuilt.replace_staged(file_b, spool_b)
    assert [(f.relative_path, f.sha256) for f in rebuilt.indexed()] == [("big.pdf", B)]
    rebuilt.close()


# A word whose first two letters nothing else in these tests shares, so FTS5's prefix
# compression keeps everything after its first letter in one piece.
_WORD = "zyzzogeton"


def _blocks(store):
    return b"".join(bytes(r[0]) for r in store.conn.execute("SELECT block FROM chunks_fts_data"))


def _rows(store, key):
    of_file = "IN (SELECT id FROM chunks WHERE source = ? AND relative_path = ?)"
    where = "WHERE source = ? AND relative_path = ?"
    return {
        "chunks": store.conn.execute(f"SELECT COUNT(*) FROM chunks {where}", key).fetchone()[0],
        "files": store.conn.execute(f"SELECT COUNT(*) FROM files {where}", key).fetchone()[0],
        **{
            table: store.conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE chunk_id {of_file}", key
            ).fetchone()[0]
            for table in ("vectors", "sparse_terms")
        },
    }


@pytest.mark.parametrize("failed_first", [False, True])
def test_removed_files_leave_no_word_behind(tmp_path, failed_first):
    store, emb = IndexStore(tmp_path / "index.db"), HashEmbedder()
    for name, text in (("gone.md", f"{_WORD} scheduling"), ("kept.md", "deadlock circular wait")):
        chunks = _chunks(text)
        store.replace_file("lec", name, A, chunks, emb.encode([text]))

    def kept():
        return search(store, emb, OverlapReranker(), "deadlock circular wait", k=5)

    before = [h for h in kept() if h.relative_path == "kept.md"]
    ids = [r[0] for r in store.conn.execute("SELECT id FROM chunks WHERE relative_path='gone.md'")]
    assert _WORD[1:].encode() in _blocks(store)
    if failed_first:
        store.replace_file("lec", "gone.md", None, [], [])

    store.remove_files([("lec", "gone.md")])

    assert _WORD[1:].encode() not in _blocks(store)
    assert set(_rows(store, ("lec", "gone.md")).values()) == {0}
    for table in ("vectors", "sparse_terms"):
        marks = ",".join("?" for _ in ids)
        sql = f"SELECT COUNT(*) FROM {table} WHERE chunk_id IN ({marks})"
        assert store.conn.execute(sql, ids).fetchone()[0] == 0
    assert [h.relative_path for h in kept()] == ["kept.md"]
    assert [h.text for h in kept()] == [h.text for h in before]
    assert [f.relative_path for f in store.indexed()] == ["kept.md"]
    store.close()


def test_a_search_that_is_reading_keeps_its_snapshot(tmp_path):
    store, emb = IndexStore(tmp_path / "index.db"), HashEmbedder()
    store.replace_file("lec", "a.md", A, _chunks(_WORD), emb.encode([_WORD]))
    reader = IndexStore(tmp_path / "index.db", read_only=True)
    reader.conn.execute("BEGIN")
    match = f"SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH '{_WORD}'"
    assert reader.conn.execute(match).fetchone()[0] == 1

    store.remove_files([("lec", "a.md")])

    assert reader.conn.execute(match).fetchone()[0] == 1
    assert reader.page_chunks("lec", "a.md", None)
    reader.conn.execute("COMMIT")
    assert reader.conn.execute(match).fetchone()[0] == 0
    reader.close()
    store.close()


_LEFT = b"zqxleftover"


def _application_id(path):
    with contextlib.closing(sqlite3.connect(path)) as conn:
        return conn.execute("PRAGMA application_id").fetchone()[0]


def _left(folder):
    return sum(p.read_bytes().count(_LEFT) for p in folder.glob("index.db*"))


def _unclean_index(path, mark=0):
    """As an earlier build left it: two files removed without wiping, one that filled whole
    vector pages and one between the two that stay, and no clean mark."""
    store, emb = IndexStore(path), HashEmbedder()
    for name, count, word in (
        ("first.md", 1100, _LEFT.decode()),
        ("kept.md", 30, "deadlock"),
        ("middle.md", 30, _LEFT.decode()),
        ("last.md", 30, "scheduling"),
    ):
        texts = [f"{word} circular wait {name} {i}" for i in range(count)]
        store.replace_file("lec", name, A, _chunks(*texts), emb.encode(texts))
    store.conn.execute("PRAGMA secure_delete=OFF")
    store.remove_files([("lec", "first.md"), ("lec", "middle.md")])
    store.conn.execute(f"PRAGMA application_id = {mark}")
    store.close()


def _answers(path):
    store = IndexStore(path, read_only=True)
    try:
        (query,) = encode_queries(HashEmbedder(), ["deadlock circular wait 7"])
        rankings = {c.name: c.search(store.conn, query, 100) for c in store.channels}
        rows = store.conn.execute("SELECT id, text, handle FROM chunks ORDER BY id").fetchall()
        return rankings, rows, store.passages([row[2] for row in rows]), store.indexed()
    finally:
        store.close()


def _scrub(path):
    """The statements one scrub ran."""
    store, ran = IndexStore(path), []
    store.conn.set_trace_callback(ran.append)
    try:
        store.scrub()
    finally:
        store.close()
    return ran


def test_a_new_index_is_marked_clean_and_never_rewritten(tmp_path):
    IndexStore(tmp_path / "index.db").close()

    assert _application_id(tmp_path / "index.db") == CLEAN
    assert "VACUUM" not in _scrub(tmp_path / "index.db")


@pytest.mark.parametrize(
    "mark", [0, 7, 0x47524E31], ids=["no-mark", "another-value", "an-earlier-mark"]
)
def test_an_unclean_index_is_rewritten_once_and_answers_the_same(tmp_path, mark):
    path = tmp_path / "index.db"
    _unclean_index(path, mark)
    assert _left(tmp_path)
    before = _answers(path)
    rankings, rows, *_ = before
    assert set(rankings) == {"dense", "sparse", "bm25"} and all(rankings.values())
    assert [r[0] for r in rows] != list(range(rows[0][0], rows[0][0] + len(rows)))  # gaps

    assert "VACUUM" in _scrub(path)

    assert not _left(tmp_path)
    assert _answers(path) == before
    assert _application_id(path) == CLEAN
    assert "VACUUM" not in _scrub(path)


_CUT = """
import os, sqlite3, sys
from functools import partial
from pathlib import Path


class Cut(sqlite3.Connection):
    def execute(self, sql, *args):
        if sql.startswith(sys.argv[2]):
            os._exit(9)
        return super().execute(sql, *args)


sqlite3.connect = partial(sqlite3.connect, factory=Cut)
from groundly_rag.index_store import IndexStore

IndexStore(Path(sys.argv[1])).scrub()
"""


_REBUILD = "INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')"


@pytest.mark.parametrize(
    "statement", [_REBUILD, "VACUUM", "PRAGMA wal_checkpoint", "PRAGMA application_id ="]
)
def test_a_scrub_that_is_cut_off_leaves_a_readable_index_not_marked_clean(tmp_path, statement):
    path = tmp_path / "index.db"
    _unclean_index(path)
    before = _answers(path)

    cut = subprocess.run(
        [sys.executable, "-c", _CUT, str(path), statement], check=False, timeout=60
    )

    assert cut.returncode == 9
    assert _answers(path) == before
    assert _application_id(path) != CLEAN
    assert "VACUUM" in _scrub(path)
    assert not _left(tmp_path)


def test_only_a_deletion_of_passages_clears_the_clean_mark(tmp_path):
    path, emb = tmp_path / "index.db", HashEmbedder()
    store = IndexStore(path)
    texts = ["circular wait"]
    store.replace_file("lec", "a.md", A, _chunks(*texts), emb.encode(texts))
    assert _application_id(path) == CLEAN

    # Fails after the old passages are deleted: rolled back, the mark with them.
    with pytest.raises(TypeError):
        store.replace_file("lec", "a.md", B, _chunks("deadlock"), [(None, None)])
    store.remove_files([("lec", "never.md")])
    assert _application_id(path) == CLEAN

    store.replace_file("lec", "a.md", B, _chunks(*texts), emb.encode(texts))
    assert _application_id(path) != CLEAN
    store.scrub()
    store.remove_files([("lec", "a.md")])
    assert _application_id(path) != CLEAN
    store.close()


# What a removed file holds here and no other does: words at both ends, its headings, its name,
# a token id (stored as b"ZQA") and that token's weight.
_WEIGHT = struct.unpack(">d", b"AqzSPRSE")[0]
_TOKEN = 0x5A5141
_WORDS, _HEADING, _NAME = (b"zqgone", b"zzqpre"), b"zqhead", b"zqname"
_MARKS = (*_WORDS, _HEADING, _NAME, b"AqzSPRSE", b"ZQA")


def _mixed_index(path, seed, files, passages, words):
    """An index in which every third file is to be removed, and those files."""
    r = random.Random(seed)
    store = IndexStore(path)
    ((dense, _),) = HashEmbedder().encode(["x"])
    removed = []
    for f in range(files):
        gone = f % 3 == 0
        chunks, encoded = [], []
        for p in range(passages):
            n = f * 100_000 + p * 1000
            text = " ".join(
                (f"zzqpre{n + w}" if w % 3 == 0 else f"{n + w}zqgone") if gone else f"{n + w}keep"
                for w in range(r.randint(1, words))
            )
            sparse = {
                r.randrange(2000): _WEIGHT if gone else r.random() for _ in range(r.randint(1, 30))
            }
            if gone:
                sparse[_TOKEN] = _WEIGHT
            heading = f"{n}zqhead" if gone else "kept"
            chunks.append(ChunkData(page=1, heading_path=heading, text=text, token_count=2))
            encoded.append((dense, sparse))
        name = f"f{f}-zqname.md" if gone else f"f{f}-kept.md"
        store.replace_file("lec", name, A, chunks, encoded)
        if gone:
            removed.append(("lec", name))
    return store, removed


def _marks_in(folder):
    return {m for p in folder.glob("index.db*") for m in _MARKS if m in p.read_bytes()}


# (seed, files, passages a file, most words a passage), and what is still there if the removal
# is only wiped. The layouts depend on SQLite: one that leaves none of it proves nothing, and
# fails. The last keeps words in the full-text index also after VACUUM.
@pytest.mark.parametrize(
    ("shape", "stays"),
    [
        ((0, 8, 40, 40), (b"zqgone", b"AqzSPRSE")),
        ((0, 2, 200, 5), (b"AqzSPRSE", b"ZQA")),
        ((0, 8, 100, 8), (*_WORDS, b"AqzSPRSE", b"ZQA")),
        ((5, 2, 100, 40), (*_WORDS, _HEADING, _NAME, b"AqzSPRSE")),
        ((1, 3, 150, 20), (*_WORDS, _HEADING, _NAME, b"AqzSPRSE")),
    ],
)
def test_no_byte_of_a_removed_file_is_left_after_scrub(tmp_path, shape, stays):
    store, removed = _mixed_index(tmp_path / "index.db", *shape)
    store.remove_files(removed)
    store.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert _marks_in(tmp_path) >= set(stays)

    store.scrub()

    assert not _marks_in(tmp_path)
    store.close()
