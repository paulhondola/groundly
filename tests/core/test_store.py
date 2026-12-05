import sqlite3

import pytest
import sqlite_vec

from groundly.core import store
from groundly.core.manifest import EMBEDDING_DIM, Manifest, sync_counts
from groundly.core.store import StaleTopicError, SubjectStore, TopicWrite


def _counts(s: SubjectStore) -> dict[int, int]:
    return {topic: len(ids) for topic, ids in s.question_ids_by_topic().items()}


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "store.db"
    store.create_store(path)
    conn = store.connect(path)
    yield conn
    conn.close()


def _add_material(conn, filename="lec1.pdf", sha="a" * 64, n_chunks=2):
    with conn:
        cur = conn.execute(
            "INSERT INTO materials (filename, sha256, status, pages) VALUES (?, ?, 'indexed', 5)",
            (filename, sha),
        )
        mid = cur.lastrowid
        for i in range(n_chunks):
            c = conn.execute(
                "INSERT INTO chunks (material_id, page, heading_path, text, token_count)"
                " VALUES (?, ?, ?, ?, ?)",
                (mid, i + 1, "Intro > Motivation", f"chunk text {i} about deadlock", 10),
            )
            cid = c.lastrowid
            conn.execute(
                "INSERT INTO vectors (rowid, embedding, material_id) VALUES (?, ?, ?)",
                (cid, sqlite_vec.serialize_float32([0.1] * EMBEDDING_DIM), mid),
            )
            conn.execute(
                "INSERT INTO sparse_terms (token_id, chunk_id, weight) VALUES (7, ?, 0.5)", (cid,)
            )
    return mid


def test_connect_sets_pragmas(db):
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert db.execute("PRAGMA user_version").fetchone()[0] == store.STORE_USER_VERSION


def test_refuses_newer_schema(tmp_path):
    path = tmp_path / "store.db"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    with pytest.raises(RuntimeError, match="newer than this groundly"):
        store.connect(path)


def test_refuses_pre_reset_store_with_reindex_hint(tmp_path):
    path = tmp_path / "store.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE decks (id INTEGER PRIMARY KEY)")
    conn.execute("PRAGMA user_version = 2")
    conn.close()
    with pytest.raises(
        RuntimeError, match="before groundly 1.0.s schema reset.*groundly drop, then index"
    ):
        store.connect(path)


def test_duplicate_hash_rejected_by_constraint(db):
    _add_material(db)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO materials (filename, sha256, status) VALUES ('other.pdf', ?, 'indexed')",
            ("a" * 64,),
        )


def test_fts_search_finds_chunk_text(db):
    _add_material(db)
    hits = db.execute("SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH 'deadlock'").fetchall()
    assert len(hits) == 2


def test_remove_material_leaves_no_rows_in_any_channel(db, tmp_path):
    mid = _add_material(db)
    SubjectStore(tmp_path / "store.db").remove_material(mid)
    for table in ["materials", "chunks", "sparse_terms", "vectors"]:
        assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
    assert not db.execute(
        "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH 'deadlock'"
    ).fetchall()


def test_chunk_ids_are_not_reused_after_removal(db, tmp_path):
    mid = _add_material(db)
    removed = {r[0] for r in db.execute("SELECT id FROM chunks")}
    SubjectStore(tmp_path / "store.db").remove_material(mid)
    _add_material(db, filename="lec2.pdf", sha="b" * 64)
    assert not removed & {r[0] for r in db.execute("SELECT id FROM chunks")}


def test_add_indexed_streams_vectors_from_lazy_iterable(db, tmp_path):
    """add_indexed consumes a one-shot (dense, sparse) generator aligned with chunks,
    so a document's vectors need never be materialized as a list at once."""
    from groundly.ingestion.extract import ChunkData

    store_obj = SubjectStore(tmp_path / "store.db")
    chunks = [
        ChunkData("first chunk", "Intro > A", 1, 5),
        ChunkData("second chunk", "Intro > B", 2, 5),
    ]

    def vectors():  # a generator, not a list — proves streaming consumption
        yield [1.0] + [0.0] * (EMBEDDING_DIM - 1), {1: 0.5}
        yield [0.0, 1.0] + [0.0] * (EMBEDDING_DIM - 2), {2: 0.7, 3: 0.3}

    mid = store_obj.add_indexed("lec.pdf", "b" * 64, 7, chunks, vectors())

    assert db.execute("SELECT pages FROM materials WHERE id=?", (mid,)).fetchone()[0] == 7
    assert db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == 2
    assert db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0] == 2
    assert db.execute("SELECT COUNT(*) FROM sparse_terms").fetchone()[0] == 3  # 1 + 2 weights
    assert [r[0] for r in db.execute("SELECT text FROM chunks ORDER BY id")] == [
        "first chunk",
        "second chunk",
    ]


def _misfiled_vectors(conn) -> int:
    """Vectors whose material_id is not their chunk's material."""
    return conn.execute(
        "SELECT count(*) FROM vectors v JOIN chunks c ON c.id = v.rowid "
        "WHERE v.material_id IS NOT c.material_id"
    ).fetchone()[0]


def test_every_vector_is_filed_under_its_chunks_material(db, tmp_path):
    from groundly.ingestion.extract import ChunkData

    s = SubjectStore(tmp_path / "store.db")
    for name, sha in (("a.pdf", "a" * 64), ("b.pdf", "b" * 64)):
        chunks = [ChunkData(f"{name} {i}", "Intro", i + 1, 5) for i in range(2)]
        s.add_indexed(name, sha, 2, chunks, (([0.1] * EMBEDDING_DIM, {1: 0.5}) for _ in chunks))

    assert db.execute("SELECT count(DISTINCT material_id) FROM vectors").fetchone()[0] == 2
    assert _misfiled_vectors(db) == 0


def test_a_fresh_store_is_version_4(db):
    assert store.STORE_USER_VERSION == 4
    sql = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='sparse_terms'"
    ).fetchone()[0]
    assert "WITHOUT ROWID" in sql
    assert (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_sparse_token'"
        ).fetchone()
        is None
    )
    assert (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_sparse_chunk'"
        ).fetchone()
        is not None
    )


def test_find_materials_by_filename_or_sha_prefix(db, tmp_path):
    _add_material(db, "lec1.pdf", "a" * 64)
    _add_material(db, "lec2.pdf", "b" * 64)
    store_obj = SubjectStore(tmp_path / "store.db")
    assert len(store_obj.find_materials("lec1.pdf")) == 1
    assert len(store_obj.find_materials("bbbb")) == 1
    assert len(store_obj.find_materials("nope")) == 0
    # LIKE wildcards must not act as wildcards (remove SUBJ '%' would delete anything)
    assert len(store_obj.find_materials("%")) == 0
    assert len(store_obj.find_materials("_" * 8)) == 0


def test_sync_counts(db, tmp_path):
    manifest_path = tmp_path / "manifest.json"
    Manifest.new("T").save(manifest_path)
    _add_material(db, n_chunks=3)
    sync_counts(db, manifest_path)
    m = Manifest.load(manifest_path)
    assert m.counts.materials == 1 and m.counts.chunks == 3


# --- retrieval reads (dense/sparse/bm25/chunk_details) ----------------------------


def _add_chunk(conn, material_id, text, vec, sparse, page=1, heading_path="Intro"):
    cid = conn.execute(
        "INSERT INTO chunks (material_id, page, heading_path, text, token_count) "
        "VALUES (?, ?, ?, ?, ?)",
        (material_id, page, heading_path, text, 10),
    ).lastrowid
    conn.execute(
        "INSERT INTO vectors (rowid, embedding, material_id) VALUES (?, ?, ?)",
        (cid, sqlite_vec.serialize_float32(vec), material_id),
    )
    for token_id, weight in sparse.items():
        conn.execute(
            "INSERT INTO sparse_terms (token_id, chunk_id, weight) VALUES (?, ?, ?)",
            (token_id, cid, weight),
        )
    return cid


@pytest.fixture
def ranked(db):
    """Three chunks with orthogonal dense vectors and distinct sparse weights, so
    ranking order is exercised (unlike StubEmbedder's identical vectors)."""
    with db:
        mid = db.execute(
            "INSERT INTO materials (filename, sha256, status, pages) "
            "VALUES ('lec.pdf', ?, 'indexed', 5)",
            ("a" * 64,),
        ).lastrowid
        near = _add_chunk(
            db,
            mid,
            "deadlock needs mutual exclusion",
            [1.0] + [0.0] * (EMBEDDING_DIM - 1),
            {1: 0.9, 2: 0.1},
            page=1,
        )
        far = _add_chunk(
            db,
            mid,
            "semaphores and mutexes for synchronization",
            [0.0, 1.0] + [0.0] * (EMBEDDING_DIM - 2),
            {3: 0.9},
            page=2,
        )
        mid_close = _add_chunk(
            db,
            mid,
            "deadlock deadlock deadlock condition",
            [0.9, 0.1] + [0.0] * (EMBEDDING_DIM - 2),
            {1: 0.4},
            page=3,
        )
    return {"material_id": mid, "near": near, "far": far, "mid": mid_close}


def test_dense_search_orders_by_distance(db, tmp_path, ranked):
    store_obj = SubjectStore(tmp_path / "store.db")
    query_vec = [1.0] + [0.0] * (EMBEDDING_DIM - 1)
    ids = store_obj.dense_search(query_vec, k=3)
    assert ids[0] == ranked["near"]
    assert ids[-1] == ranked["far"]


def test_sparse_search_sums_weighted_overlap(db, tmp_path, ranked):
    store_obj = SubjectStore(tmp_path / "store.db")
    ids = store_obj.sparse_search({1: 1.0}, k=3)
    assert ids[0] == ranked["near"]  # weight 0.9 beats mid's 0.4
    assert ranked["far"] not in ids  # no overlap on token 1


def test_sparse_search_values_and_json_fallback_agree_for_unscoped_and_scoped(
    two_materials, tmp_path
):
    s = SubjectStore(tmp_path / "store.db")
    mid = two_materials["lec_id"]
    assert s.sparse_search({}, k=5) == []
    big_weights = {i: 0.01 for i in range(1000, 1500)}  # > 450 terms -> json_each fallback
    big_weights[1] = 2.0
    assert s.sparse_search(big_weights, k=5) == s.sparse_search({1: 2.0}, k=5)
    assert s.sparse_search(big_weights, k=5, material_id=mid) == s.sparse_search(
        {1: 2.0}, k=5, material_id=mid
    )


def test_bm25_search_finds_repeated_term_first(db, tmp_path, ranked):
    store_obj = SubjectStore(tmp_path / "store.db")
    ids = store_obj.bm25_search("deadlock", k=3)
    assert ids[0] == ranked["mid"]  # "deadlock" appears 3x
    assert ranked["far"] not in ids


def test_bm25_search_is_safe_against_fts5_syntax_injection(db, tmp_path, ranked):
    store_obj = SubjectStore(tmp_path / "store.db")
    # a raw FTS5 MATCH string with this content raises "unterminated string" (verified
    # against sqlite3 directly); the query-safe path must not propagate that.
    ids = store_obj.bm25_search('"; DROP TABLE chunks_fts; --', k=3)
    assert ids == []
    assert db.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0] == 3


def test_chunk_details_joins_material(db, tmp_path, ranked):
    store_obj = SubjectStore(tmp_path / "store.db")
    rows = store_obj.chunk_details([ranked["near"]])
    assert len(rows) == 1
    assert rows[0]["filename"] == "lec.pdf"
    assert rows[0]["page"] == 1
    assert rows[0]["heading_path"] == "Intro"
    assert "mutual exclusion" in rows[0]["text"]


def test_chunk_details_empty_list_returns_empty(db, tmp_path, ranked):
    store_obj = SubjectStore(tmp_path / "store.db")
    assert store_obj.chunk_details([]) == []


def test_page_chunks_joins_material_in_chunk_id_order(db, tmp_path, ranked):
    store_obj = SubjectStore(tmp_path / "store.db")
    rows = store_obj.page_chunks("lec.pdf", 1)
    assert [r["chunk_id"] for r in rows] == [ranked["near"]]
    assert rows[0]["filename"] == "lec.pdf"
    assert rows[0]["heading_path"] == "Intro"
    assert "mutual exclusion" in rows[0]["text"]


def test_page_chunks_no_match_returns_empty(db, tmp_path, ranked):
    store_obj = SubjectStore(tmp_path / "store.db")
    assert store_obj.page_chunks("nope.pdf", 1) == []
    assert store_obj.page_chunks("lec.pdf", 99) == []


def test_removed_material_vanishes_from_all_search_channels(db, tmp_path, ranked):
    store_obj = SubjectStore(tmp_path / "store.db")
    store_obj.remove_material(ranked["material_id"])
    query_vec = [1.0] + [0.0] * (EMBEDDING_DIM - 1)
    assert store_obj.dense_search(query_vec, k=10) == []
    assert store_obj.sparse_search({1: 1.0}, k=10) == []
    assert store_obj.bm25_search("deadlock", k=10) == []
    assert store_obj.chunk_details([ranked["near"], ranked["far"], ranked["mid"]]) == []


@pytest.fixture
def two_materials(db, ranked):
    """`ranked`'s lec.pdf plus other.pdf, whose single chunk is the best match on every
    channel — so an unscoped top-1 always lands outside lec.pdf."""
    with db:
        other_id = db.execute(
            "INSERT INTO materials (filename, sha256, status, pages) "
            "VALUES ('other.pdf', ?, 'indexed', 1)",
            ("b" * 64,),
        ).lastrowid
        other = _add_chunk(
            db,
            other_id,
            "deadlock deadlock deadlock deadlock",
            [1.0] + [0.0] * (EMBEDDING_DIM - 1),
            {1: 1.0},
        )
    return {**ranked, "lec_id": ranked["material_id"], "other": other}


def test_scoped_channels_return_only_that_material(db, tmp_path, two_materials):
    s = SubjectStore(tmp_path / "store.db")
    mid = two_materials["lec_id"]
    lec_chunks = {two_materials["near"], two_materials["far"], two_materials["mid"]}
    q = [1.0] + [0.0] * (EMBEDDING_DIM - 1)
    assert set(s.dense_search(q, k=10, material_id=mid)) <= lec_chunks
    assert s.dense_search(q, k=10, material_id=mid)[0] == two_materials["near"]
    assert set(s.sparse_search({1: 1.0}, k=10, material_id=mid)) <= lec_chunks
    assert set(s.bm25_search("deadlock", k=10, material_id=mid)) <= lec_chunks


def test_scoped_dense_reaches_material_outside_global_top_k(db, tmp_path, two_materials):
    s = SubjectStore(tmp_path / "store.db")
    q = [1.0] + [0.0] * (EMBEDDING_DIM - 1)
    assert s.dense_search(q, k=1) == [two_materials["other"]]
    assert s.dense_search(q, k=1, material_id=two_materials["lec_id"]) == [two_materials["near"]]


def test_unscoped_channels_unchanged(db, tmp_path, two_materials):
    s = SubjectStore(tmp_path / "store.db")
    assert two_materials["other"] in s.bm25_search("deadlock", k=10)


# --- topic tree -------------------------------------------------------------------


def _chunk_ids(conn, material_id):
    return [
        r[0]
        for r in conn.execute(
            "SELECT id FROM chunks WHERE material_id = ? ORDER BY id", (material_id,)
        )
    ]


def _titles(tree):
    return [(t["title"], [s["title"] for s in t["subtopics"]]) for t in tree]


def test_replace_tree_round_trips_order_and_sources(db, tmp_path):
    mid = _add_material(db, n_chunks=3)
    c1, c2, c3 = _chunk_ids(db, mid)
    s = SubjectStore(tmp_path / "store.db")
    s.replace_tree(
        [
            TopicWrite(
                None,
                "Deadlock",
                "Why threads stall",
                [c3, c1],
                [TopicWrite(None, "Detection", "d", [c2]), TopicWrite(None, "Avoidance", "a", [])],
            ),
            TopicWrite(None, "Scheduling", "s", [c2]),
        ]
    )
    tree = s.tree()
    assert _titles(tree) == [("Deadlock", ["Detection", "Avoidance"]), ("Scheduling", [])]
    assert tree[0]["summary"] == "Why threads stall"
    assert [(x["chunk_id"], x["filename"], x["page"]) for x in tree[0]["sources"]] == [
        (c3, "lec1.pdf", 3),
        (c1, "lec1.pdf", 1),
    ]
    assert {"material_id", "heading_path", "text"} <= tree[0]["sources"][0].keys()
    assert s.topic_ids() == {t["id"] for t in tree} | {x["id"] for x in tree[0]["subtopics"]}


def test_resubmit_keeps_ids_updates_text_and_replaces_sources(db, tmp_path):
    mid = _add_material(db, n_chunks=2)
    c1, c2 = _chunk_ids(db, mid)
    s = SubjectStore(tmp_path / "store.db")
    s.replace_tree([TopicWrite(None, "Old", "old", [c1])])
    (node,) = s.tree()
    s.replace_tree([TopicWrite(node["id"], "New", "new", [c2])])
    (again,) = s.tree()
    assert again["id"] == node["id"]
    assert (again["title"], again["summary"]) == ("New", "new")
    assert [x["chunk_id"] for x in again["sources"]] == [c2]


def test_a_failing_replace_tree_leaves_the_previous_tree_intact(db, tmp_path):
    mid = _add_material(db, n_chunks=1)
    (c1,) = _chunk_ids(db, mid)
    s = SubjectStore(tmp_path / "store.db")
    s.replace_tree([TopicWrite(None, "Old", "old", [c1])])
    with pytest.raises(sqlite3.IntegrityError):
        s.replace_tree([TopicWrite(None, "A", "a", [c1]), TopicWrite(None, "B", "b", [c1 + 1000])])
    (node,) = s.tree()
    assert node["title"] == "Old"
    assert [x["chunk_id"] for x in node["sources"]] == [c1]


def test_replace_tree_refuses_a_kept_id_that_no_longer_exists(db, tmp_path):
    mid = _add_material(db, n_chunks=1)
    (c1,) = _chunk_ids(db, mid)
    s = SubjectStore(tmp_path / "store.db")
    s.replace_tree([TopicWrite(None, "Old", "old", [c1])])
    (old,) = s.tree()
    s.replace_tree([TopicWrite(None, "Other", "o", [c1])])  # drops `old`
    with pytest.raises(StaleTopicError):
        s.replace_tree(
            [TopicWrite(None, "Fresh", "f", [c1]), TopicWrite(old["id"], "Back", "b", [])]
        )
    assert [n["title"] for n in s.tree()] == ["Other"]


def test_moving_a_subtopic_out_of_a_dropped_big_topic_keeps_it(db, tmp_path):
    mid = _add_material(db, n_chunks=2)
    c1, c2 = _chunk_ids(db, mid)
    s = SubjectStore(tmp_path / "store.db")
    s.replace_tree([TopicWrite(None, "A", "a", [c1], [TopicWrite(None, "X", "x", [c1])])])
    (a,) = s.tree()
    x_id = a["subtopics"][0]["id"]
    s.replace_tree([TopicWrite(None, "B", "b", [c1], [TopicWrite(x_id, "X", "x2", [c2])])])
    (b,) = s.tree()
    assert b["title"] == "B"
    assert b["id"] != a["id"]
    (x,) = b["subtopics"]
    assert x["id"] == x_id
    assert [src["chunk_id"] for src in x["sources"]] == [c2]
    assert s.topic_ids() == {b["id"], x_id}


def test_deleted_topic_id_is_never_reused(db, tmp_path):
    s = SubjectStore(tmp_path / "store.db")
    s.replace_tree([TopicWrite(None, "One", "o", [])])
    (old,) = s.tree()
    s.replace_tree([])
    s.replace_tree([TopicWrite(None, "Two", "t", [])])
    (new,) = s.tree()
    assert new["id"] > old["id"]


def test_removing_a_material_keeps_the_topic_with_no_sources(db, tmp_path):
    mid = _add_material(db)
    s = SubjectStore(tmp_path / "store.db")
    s.replace_tree([TopicWrite(None, "Only", "o", _chunk_ids(db, mid))])
    s.remove_material(mid)
    (node,) = s.tree()
    assert node["title"] == "Only"
    assert node["sources"] == []


def test_material_headings_skips_chunks_without_a_heading_and_dedupes(db, tmp_path):
    mid = _add_material(db, filename="b.pdf", n_chunks=0)
    aid = _add_material(db, filename="a.pdf", sha="b" * 64, n_chunks=0)
    for material, page, heading in [
        (mid, 1, "Intro"),
        (aid, 2, "Locks"),
        (aid, 2, "Locks"),
        (aid, 1, "Basics"),
        (aid, 1, None),
        (aid, 1, ""),
    ]:
        db.execute(
            "INSERT INTO chunks (material_id, page, heading_path, text) VALUES (?, ?, ?, 't')",
            (material, page, heading),
        )
    db.commit()
    rows = SubjectStore(tmp_path / "store.db").material_headings()
    assert [(r["filename"], r["page"], r["heading_path"]) for r in rows] == [
        ("a.pdf", 1, "Basics"),
        ("a.pdf", 2, "Locks"),
        ("b.pdf", 1, "Intro"),
    ]


def test_cited_chunk_counts_groups_by_filename(db, tmp_path):
    a = _chunk_ids(db, _add_material(db, filename="a.pdf", n_chunks=3))
    b = _chunk_ids(db, _add_material(db, filename="b.pdf", sha="b" * 64, n_chunks=2))
    s = SubjectStore(tmp_path / "store.db")
    s.replace_tree(
        [
            TopicWrite(None, "T1", "s", [a[0], a[1]], [TopicWrite(None, "T2", "s", [a[0], b[0]])]),
        ]
    )
    assert s.cited_chunk_counts() == {"a.pdf": 2, "b.pdf": 1}


def test_material_filename_covers_indexed_materials_only(db, tmp_path):
    mid = _add_material(db, n_chunks=1)
    s = SubjectStore(tmp_path / "store.db")
    (filename,) = [r["filename"] for r in s.list_materials()]
    assert s.material_filename(mid) == filename
    assert s.material_filename(mid + 100) is None
    with s._open() as conn, conn:
        conn.execute("UPDATE materials SET status = 'extraction_failed'")
    assert s.material_filename(mid) is None


# --- question bank ------------------------------------------------------------------


@pytest.fixture
def bank(db, tmp_path):
    """Two one-chunk materials and a tree: a parent with one subtopic, and a lone big topic."""
    m1 = _add_material(db, "a.pdf", "a" * 64, n_chunks=1)
    m2 = _add_material(db, "b.pdf", "b" * 64, n_chunks=1)
    (c1,), (c2,) = _chunk_ids(db, m1), _chunk_ids(db, m2)
    s = SubjectStore(tmp_path / "store.db")
    s.replace_tree(
        [
            TopicWrite(None, "Deadlock", "d", [c1], [TopicWrite(None, "Detection", "x", [c1])]),
            TopicWrite(None, "Scheduling", "s", [c2]),
        ]
    )
    tree = s.tree()
    return {
        "store": s,
        "m1": m1,
        "c1": c1,
        "c2": c2,
        "parent": tree[0]["id"],
        "leaf": tree[0]["subtopics"][0]["id"],
        "lone": tree[1]["id"],
    }


def _single(chunk_ids, stem="What does a deadlock need?"):
    return store.QuestionWrite("single", stem, None, None, [("a", True), ("b", False)], chunk_ids)


def test_leaf_topics_are_those_without_subtopics(bank):
    assert bank["store"].leaf_topic_ids() == {bank["leaf"], bank["lone"]}


def test_add_questions_round_trips_options_and_sources(bank):
    s = bank["store"]
    q = store.QuestionWrite(
        "multiple",
        "Pick two",
        "x = 1",
        None,
        [("a", True), ("b", True), ("c", False)],
        [bank["c1"]],
    )
    ids = s.add_questions(bank["leaf"], [q, _single([bank["c2"]])])
    got = s.questions(ids=ids)
    assert [g["id"] for g in got] == ids
    first = got[0]
    assert (first["topic_id"], first["kind"], first["stem"], first["code"]) == (
        bank["leaf"],
        "multiple",
        "Pick two",
        "x = 1",
    )
    assert [(o["text"], o["correct"]) for o in first["options"]] == [
        ("a", True),
        ("b", True),
        ("c", False),
    ]
    assert all(isinstance(o["id"], int) for o in first["options"])
    assert [(x["chunk_id"], x["filename"], x["page"]) for x in first["sources"]] == [
        (bank["c1"], "a.pdf", 1)
    ]
    assert _counts(s) == {bank["leaf"]: 2}
    assert s.question_stems(bank["leaf"]) == ["Pick two", "What does a deadlock need?"]
    assert [g["id"] for g in s.questions(topic_ids=[bank["lone"]])] == []


def test_an_open_question_keeps_its_reference_answer_and_has_no_options(bank):
    s = bank["store"]
    q = store.QuestionWrite("open", "Explain", None, "Because.", [], [bank["c1"]])
    got = s.questions(ids=s.add_questions(bank["leaf"], [q]))[0]
    assert got["reference_answer"] == "Because." and got["options"] == []


def test_question_ids_are_never_reused(bank):
    s = bank["store"]
    (old,) = s.add_questions(bank["leaf"], [_single([bank["c1"]])])
    assert s.remove_questions([old]) == []
    (new,) = s.add_questions(bank["leaf"], [_single([bank["c1"]])])
    assert new > old


def test_remove_questions_with_an_unknown_id_removes_nothing(bank):
    s = bank["store"]
    (real,) = s.add_questions(bank["leaf"], [_single([bank["c1"]])])
    assert s.remove_questions([real, 9999]) == [9999]
    assert _counts(s) == {bank["leaf"]: 1}


def test_removing_a_material_deletes_a_question_left_without_citations(bank):
    s = bank["store"]
    _, q2 = s.add_questions(
        bank["lone"],
        [_single([bank["c1"]], "only a"), _single([bank["c1"], bank["c2"]], "a and b")],
    )
    s.remove_material(bank["m1"])
    left = s.questions()
    assert [q["id"] for q in left] == [q2]
    assert [x["filename"] for x in left[0]["sources"]] == ["b.pdf"]
    conn = s.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM question_options").fetchone()[0] == 2
    finally:
        conn.close()


def test_a_deleted_topic_takes_its_questions_with_it(bank):
    """The FK cascade, so no question outlives its topic. `replace_tree` itself refuses to
    delete a topic holding questions (see the tests below)."""
    s = bank["store"]
    s.add_questions(bank["leaf"], [_single([bank["c1"]])])
    conn = s.connect()
    try:
        with conn:
            conn.execute("DELETE FROM topics WHERE id = ?", (bank["leaf"],))
    finally:
        conn.close()
    assert s.questions() == [] and _counts(s) == {}


def _raw(path):
    conn = sqlite3.connect(path)
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    return conn


def _downgrade_to_v3(path):
    """Give `sparse_terms` its version-3 shape: rowid table with idx_sparse_token."""
    conn = _raw(path)
    conn.executescript(
        "CREATE TEMP TABLE old_sparse AS SELECT token_id, chunk_id, weight FROM sparse_terms;"
        "DROP TABLE sparse_terms;"
        "CREATE TABLE sparse_terms ("
        "    token_id INTEGER NOT NULL,"
        "    chunk_id INTEGER NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,"
        "    weight REAL NOT NULL"
        ");"
        "CREATE INDEX idx_sparse_token ON sparse_terms(token_id);"
        "CREATE INDEX idx_sparse_chunk ON sparse_terms(chunk_id);"
        "INSERT INTO sparse_terms (token_id, chunk_id, weight) "
        "SELECT token_id, chunk_id, weight FROM temp.old_sparse;"
        "DROP TABLE temp.old_sparse;"
        "PRAGMA user_version = 3;"
    )
    conn.close()


def _downgrade_to_v2(path):
    """Give `vectors` its version-2 shape: no material_id column."""
    _downgrade_to_v3(path)
    conn = _raw(path)
    conn.executescript(
        "CREATE TEMP TABLE old AS SELECT rowid AS id, embedding FROM vectors;"
        "DROP TABLE vectors;"
        f"CREATE VIRTUAL TABLE vectors USING vec0(embedding float[{EMBEDDING_DIM}]);"
        "INSERT INTO vectors (rowid, embedding) SELECT id, embedding FROM temp.old;"
        "PRAGMA user_version = 2;"
    )
    conn.close()


def _downgrade_to_v1(path):
    _downgrade_to_v2(path)
    conn = _raw(path)
    conn.executescript(
        "DROP TRIGGER question_citations_ad; DROP TABLE question_citations;"
        "DROP TABLE question_options; DROP TABLE questions; PRAGMA user_version = 1;"
    )
    conn.close()


def _vectors(conn) -> list[tuple]:
    return [tuple(r) for r in conn.execute("SELECT rowid, embedding FROM vectors ORDER BY rowid")]


def test_a_version_1_store_is_upgraded_in_place_keeping_its_rows(bank, db, tmp_path):
    s = bank["store"]
    before = (s.list_materials()[0]["filename"], s.tree(), _vectors(db))
    db.close()
    _downgrade_to_v1(tmp_path / "store.db")

    assert _counts(s) == {}
    conn = s.connect()
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == store.STORE_USER_VERSION
        assert store.programs(conn) == store.shipped_programs()
        assert store.schema_problem(conn) is None
        assert _misfiled_vectors(conn) == 0
        after = (s.list_materials()[0]["filename"], s.tree(), _vectors(conn))
    finally:
        conn.close()
    assert after == before
    assert s.add_questions(bank["leaf"], [_single([bank["c1"]])])


def test_a_version_2_store_is_upgraded_keeping_every_vector_and_result(db, tmp_path, two_materials):
    s = SubjectStore(tmp_path / "store.db")
    q = [1.0] + [0.0] * (EMBEDDING_DIM - 1)
    mid = two_materials["lec_id"]
    before = (s.dense_search(q, k=10), s.dense_search(q, k=10, material_id=mid), _vectors(db))
    db.close()
    _downgrade_to_v2(tmp_path / "store.db")

    conn = s.connect()
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == store.STORE_USER_VERSION
        assert store.schema_problem(conn) is None
        assert _misfiled_vectors(conn) == 0
        vectors_after = _vectors(conn)
    finally:
        conn.close()
    after = (s.dense_search(q, k=10), s.dense_search(q, k=10, material_id=mid), vectors_after)
    assert after == before


def test_the_upgrade_drops_a_vector_with_no_chunk(db, tmp_path, two_materials):
    kept = _vectors(db)
    db.close()
    path = tmp_path / "store.db"
    _downgrade_to_v2(path)
    raw = _raw(path)
    with raw:
        raw.execute(
            "INSERT INTO vectors (rowid, embedding) VALUES (999999, ?)",
            (sqlite_vec.serialize_float32([0.5] * EMBEDDING_DIM),),
        )
    raw.close()

    conn = store.connect(path)
    try:
        assert _vectors(conn) == kept
    finally:
        conn.close()


def test_an_opener_waits_out_an_upgrade_longer_than_the_busy_timeout(
    db, tmp_path, two_materials, monkeypatch
):
    """Rebuilding `vectors` can outlast busy_timeout; a second opener waits for it, then finds
    the store already upgraded, instead of failing with 'database is locked'."""
    import threading
    import time

    db.close()
    path = tmp_path / "store.db"
    _downgrade_to_v2(path)
    monkeypatch.setattr(store, "BUSY_TIMEOUT_MS", 50)
    holder = sqlite3.connect(path, timeout=0, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")  # stands in for a first opener mid-upgrade
    threading.Thread(target=lambda: (time.sleep(0.5), holder.rollback())).start()

    conn = store.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == store.STORE_USER_VERSION
    finally:
        conn.close()
        holder.close()


def test_the_upgrade_leaves_a_store_another_process_already_upgraded(db, tmp_path, two_materials):
    before = _vectors(db)
    store._upgrade(db)  # a second opener that read an old version before the first one committed
    assert db.execute("PRAGMA user_version").fetchone()[0] == store.STORE_USER_VERSION
    assert _vectors(db) == before


def test_a_version_3_store_is_upgraded_keeping_sparse_results_and_dropping_orphans_and_duplicates(
    db, tmp_path, two_materials
):
    s = SubjectStore(tmp_path / "store.db")
    before = s.sparse_search({1: 1.0, 2: 0.5}, k=10)
    other_id = two_materials["other"]
    db.close()
    path = tmp_path / "store.db"
    _downgrade_to_v3(path)
    raw = _raw(path)
    with raw:
        raw.execute("PRAGMA foreign_keys = OFF")
        raw.execute(
            "INSERT INTO sparse_terms (token_id, chunk_id, weight) VALUES (1, ?, 9.5)",
            (other_id,),
        )
        raw.execute("INSERT INTO sparse_terms (token_id, chunk_id, weight) VALUES (1, 999999, 5.0)")
    raw.close()

    conn = s.connect()
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == store.STORE_USER_VERSION
        assert store.schema_problem(conn) is None
        assert (
            conn.execute("SELECT COUNT(*) FROM sparse_terms WHERE chunk_id = 999999").fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM sparse_terms WHERE token_id = 1 AND chunk_id = ?",
                (other_id,),
            ).fetchone()[0]
            == 1
        )
        assert conn.execute(
            "SELECT weight FROM sparse_terms WHERE token_id = 1 AND chunk_id = ?",
            (other_id,),
        ).fetchone()[0] == pytest.approx(9.5)
    finally:
        conn.close()
    assert s.sparse_search({1: 1.0, 2: 0.5}, k=10) == before


def test_a_version_3_store_with_null_sparse_rows_drops_them_on_upgrade(db, tmp_path, two_materials):
    db.close()
    path = tmp_path / "store.db"
    raw = _raw(path)
    raw.executescript(
        "CREATE TEMP TABLE old_sparse AS SELECT token_id, chunk_id, weight FROM sparse_terms;"
        "DROP TABLE sparse_terms;"
        "CREATE TABLE sparse_terms (token_id INTEGER, chunk_id INTEGER, weight REAL);"
        "INSERT INTO sparse_terms (token_id, chunk_id, weight) "
        "SELECT token_id, chunk_id, weight FROM temp.old_sparse;"
        "DROP TABLE temp.old_sparse;"
        "INSERT INTO sparse_terms (token_id, chunk_id, weight) VALUES (NULL, 1, 1.0);"
        "INSERT INTO sparse_terms (token_id, chunk_id, weight) VALUES (1, 1, NULL);"
        "PRAGMA user_version = 3;"
    )
    raw.close()

    conn = store.connect(path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == store.STORE_USER_VERSION
        assert store.schema_problem(conn) is None
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM sparse_terms WHERE token_id IS NULL OR weight IS NULL"
            ).fetchone()[0]
            == 0
        )
    finally:
        conn.close()


def test_an_integrity_error_during_upgrade_raises_schema_upgrade_error(
    db, tmp_path, two_materials, monkeypatch
):
    db.close()
    path = tmp_path / "store.db"
    _downgrade_to_v3(path)
    monkeypatch.setattr(
        store,
        "_upgrade",
        lambda _conn: (_ for _ in ()).throw(sqlite3.IntegrityError("constraint failed")),
    )
    with pytest.raises(store.SchemaUpgradeError, match="could not be upgraded"):
        store.connect(path)


# --- writers re-check under the write lock --------------------------------------------


def test_replace_tree_refuses_to_drop_a_topic_that_gained_questions(bank):
    """The gate counted questions before its slow search; one added meanwhile must stop the write."""
    s = bank["store"]
    s.add_questions(bank["lone"], [_single([bank["c2"]])])
    before = s.tree()
    with pytest.raises(StaleTopicError, match="holds questions"):
        s.replace_tree([TopicWrite(bank["parent"], "Deadlock", "d", [bank["c1"]])])
    assert s.tree() == before and _counts(s) == {bank["lone"]: 1}


def test_replace_tree_refuses_to_subdivide_a_topic_that_gained_questions(bank):
    s = bank["store"]
    s.add_questions(bank["lone"], [_single([bank["c2"]])])
    before = s.tree()
    tree = [
        TopicWrite(
            bank["lone"],
            "Scheduling",
            "s",
            [bank["c2"]],
            [TopicWrite(None, "RR", "r", [bank["c2"]])],
        )
    ]
    with pytest.raises(StaleTopicError, match="holds questions"):
        s.replace_tree(tree)
    assert s.tree() == before


def test_add_questions_rechecks_stems_under_the_write_lock_and_writes_nothing(bank):
    # The gate checks stems before its slow re-retrieval; another session may have written
    # the same stem since, so the write checks again and names the offending question.
    s = bank["store"]
    s.add_questions(bank["leaf"], [_single([bank["c1"]])])
    again = _single([bank["c1"]], "  what does a DEADLOCK need? ")
    with pytest.raises(store.QuestionConflictError) as conflict:
        s.add_questions(bank["leaf"], [_single([bank["c1"]], "new one"), again])
    assert (conflict.value.index, conflict.value.reason) == (1, "duplicate_question")
    with pytest.raises(store.QuestionConflictError) as conflict:
        s.add_questions(bank["lone"], [_single([bank["c1"]], "x"), _single([bank["c1"]], "X ")])
    assert (conflict.value.index, conflict.value.reason) == (1, "duplicate_question")
    assert _counts(s) == {bank["leaf"]: 1}


def test_add_questions_rechecks_the_topic_limit_under_the_write_lock(bank, monkeypatch):
    monkeypatch.setattr(store, "MAX_QUESTIONS_PER_TOPIC", 2)
    s = bank["store"]
    s.add_questions(bank["leaf"], [_single([bank["c1"]], "one")])
    with pytest.raises(store.QuestionConflictError) as conflict:
        s.add_questions(bank["leaf"], [_single([bank["c1"]], "two"), _single([bank["c1"]], "3")])
    assert (conflict.value.index, conflict.value.reason) == (1, "bank_full")
    assert _counts(s) == {bank["leaf"]: 1}


def test_add_questions_refuses_a_topic_that_gained_subtopics_or_was_removed(bank):
    s = bank["store"]
    with pytest.raises(StaleTopicError, match="no longer a topic without subtopics"):
        s.add_questions(bank["parent"], [_single([bank["c1"]])])
    with pytest.raises(StaleTopicError, match="no longer a topic without subtopics"):
        s.add_questions(9999, [_single([bank["c1"]])])
    assert _counts(s) == {}
