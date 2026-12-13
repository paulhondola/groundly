import json
import sqlite3

import pytest
from groundly_rag.embedder import HashEmbedder
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.index_store import IndexMissing, IndexOutdated, IndexStore

A, B = "a" * 64, "b" * 64


def _chunks(*texts, page=1):
    return [ChunkData(text=t, heading_path="1 Processes", page=page, token_count=5) for t in texts]


def test_search_ranks_the_matching_chunk_first_and_reindex_replaces_rows(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db")
    a = _chunks("round-robin gives a fixed time quantum", page=2)
    b = _chunks("deadlock needs circular wait", page=3)
    store.replace_file("lec", "L/01.pdf", A, a + b, emb.encode_dense([c.text for c in a + b]))
    hits = store.search(emb.encode_dense(["circular wait"])[0], k=2)
    assert (hits[0].source, hits[0].relative_path, hits[0].page) == ("lec", "L/01.pdf", 3)
    store.replace_file("lec", "L/01.pdf", B, a, emb.encode_dense([a[0].text]))
    [hit] = store.search(emb.encode_dense(["x"])[0], k=10)
    assert hit.sha256 == B
    assert [(f.relative_path, f.sha256) for f in store.indexed()] == [("L/01.pdf", B)]
    store.close()


def test_index_db_is_wal_versioned_and_names_its_model(tmp_path):
    IndexStore(tmp_path / "index.db").close()
    with sqlite3.connect(tmp_path / "index.db") as c:
        assert c.execute("pragma journal_mode").fetchone()[0] == "wal"
        assert c.execute("pragma user_version").fetchone()[0] == 3
    assert json.loads((tmp_path / "manifest.json").read_text())["hf_revision"]


def test_a_newer_index_db_is_refused_by_name(tmp_path):
    IndexStore(tmp_path / "index.db").close()
    with sqlite3.connect(tmp_path / "index.db") as c:
        c.execute("pragma user_version = 4")
    with pytest.raises(
        RuntimeError, match=r"index\.db was written by a newer Groundly \(schema 4\)"
    ):
        IndexStore(tmp_path / "index.db")


def test_an_index_from_an_earlier_schema_is_outdated_and_rebuilt_on_write(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db")
    store.replace_file("a", "x.md", A, _chunks("alpha"), emb.encode_dense(["alpha"]))
    store.close()
    with sqlite3.connect(tmp_path / "index.db") as c:
        c.execute("pragma user_version = 2")
    with pytest.raises(IndexOutdated):
        IndexStore(tmp_path / "index.db", read_only=True)
    store = IndexStore(tmp_path / "index.db")
    assert store.indexed() == []  # derived data, rebuilt from empty by the run that opened it
    store.close()
    IndexStore(tmp_path / "index.db", read_only=True).close()


def test_an_index_built_by_another_embedding_model_is_outdated(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db")
    store.replace_file("a", "x.md", A, _chunks("alpha"), emb.encode_dense(["alpha"]))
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
        store.replace_file(source, "README.md", A, _chunks(text), emb.encode_dense([text]))
    store.replace_file("a", "README.md", None, [], [])
    assert {h.source for h in store.search(emb.encode_dense(["beta"])[0], 8)} == {"b"}
    store.close()


def test_page_chunks_returns_one_page_in_order_or_the_whole_file(tmp_path):
    emb = HashEmbedder()
    store = IndexStore(tmp_path / "index.db")
    a_chunks = _chunks("p1a", "p1b", page=1) + _chunks("p2", page=2)
    b_chunks = _chunks("other", page=1)
    store.replace_file("s", "a.pdf", A, a_chunks, emb.encode_dense([c.text for c in a_chunks]))
    store.replace_file("s", "b.pdf", B, b_chunks, emb.encode_dense([c.text for c in b_chunks]))

    p1 = store.page_chunks("s", "a.pdf", 1)
    assert [c.text for c in p1] == ["p1a", "p1b"]
    assert all(c.page == 1 and c.sha256 == A for c in p1)

    whole = store.page_chunks("s", "a.pdf", None)
    assert [c.text for c in whole] == ["p1a", "p1b", "p2"]
    assert [c.page for c in whole] == [1, 1, 2]
    assert all(c.sha256 == A for c in whole)

    assert store.page_chunks("s", "a.pdf", 3) == []
    assert store.page_chunks("s", "zz.pdf", 1) == []
    assert store.page_chunks("other", "a.pdf", 1) == []
    store.close()
