import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from groundly_server.infra import subject_db
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    evidence_table,
    question_evidence_table,
    question_options_table,
    questions_table,
    topic_evidence_table,
    topics_table,
)
from groundly_server.modules.grounding.adapters import SqlCitationStore
from groundly_server.modules.grounding.domain import Found
from groundly_server.modules.subjects import Manifest
from groundly_server.modules.subjects.adapters import FileRegistry
from sqlalchemy import Engine, event, insert
from sqlalchemy.exc import IntegrityError

SCHEMA_1 = """
CREATE TABLE materials (
    id INTEGER NOT NULL, source TEXT NOT NULL, relative_path TEXT NOT NULL,
    sha256 TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
    status TEXT NOT NULL, available BOOLEAN NOT NULL, pages INTEGER, chunks INTEGER NOT NULL,
    error TEXT, indexed_at TEXT NOT NULL,
    PRIMARY KEY (id), UNIQUE (source, relative_path),
    CONSTRAINT material_status CHECK (status IN ('indexed','failed','skipped'))
);
CREATE TABLE subject (name TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (name));
INSERT INTO materials VALUES (1,'a','x.pdf','s',10,1,'indexed',1,1,2,NULL,'t');
INSERT INTO subject VALUES ('os','t');
PRAGMA user_version = 1;
"""
SCHEMA_2 = (
    SCHEMA_1.replace("PRAGMA user_version = 1;", "")
    + """
CREATE TABLE topics (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT, parent_id INTEGER, position INTEGER NOT NULL,
    title TEXT NOT NULL, summary TEXT NOT NULL,
    FOREIGN KEY(parent_id) REFERENCES topics (id) ON DELETE CASCADE
);
CREATE TABLE evidence (
    id INTEGER NOT NULL, handle TEXT NOT NULL, source TEXT NOT NULL,
    relative_path TEXT NOT NULL, sha256 TEXT NOT NULL, page INTEGER, heading_path TEXT,
    text TEXT NOT NULL, representation TEXT NOT NULL, profile TEXT NOT NULL,
    created_at TEXT NOT NULL, PRIMARY KEY (id), UNIQUE (handle)
);
CREATE TABLE evidence_confirmations (
    evidence_id INTEGER NOT NULL, sha256 TEXT NOT NULL, page INTEGER,
    PRIMARY KEY (evidence_id), FOREIGN KEY(evidence_id) REFERENCES evidence (id) ON DELETE CASCADE
);
CREATE TABLE topic_evidence (
    topic_id INTEGER NOT NULL, evidence_id INTEGER NOT NULL, position INTEGER NOT NULL,
    score FLOAT NOT NULL, PRIMARY KEY (topic_id, evidence_id),
    FOREIGN KEY(topic_id) REFERENCES topics (id) ON DELETE CASCADE,
    FOREIGN KEY(evidence_id) REFERENCES evidence (id) ON DELETE RESTRICT
);
INSERT INTO topics VALUES (1, NULL, 0, 'Deadlock', 'circular wait');
INSERT INTO evidence VALUES (1, 'h1', 'a', 'x.pdf', 's', 1, 'Intro', 'circular wait',
    'default', 'topic-gate-1', 't');
INSERT INTO evidence_confirmations VALUES (1, 's2', 3);
INSERT INTO topic_evidence VALUES (1, 1, 0, 2.0);
PRAGMA user_version = 2;
"""
)
SCHEMA_4 = """
CREATE TABLE subject (name TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (name));
CREATE TABLE materials (
    id INTEGER NOT NULL, source TEXT NOT NULL, relative_path TEXT NOT NULL,
    sha256 TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
    status TEXT NOT NULL, available BOOLEAN NOT NULL, pages INTEGER, chunks INTEGER NOT NULL,
    error TEXT, indexed_at TEXT NOT NULL,
    PRIMARY KEY (id), UNIQUE (source, relative_path),
    CONSTRAINT material_status CHECK (status IN ('indexed','failed','skipped'))
);
CREATE TABLE topics (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT, parent_id INTEGER, position INTEGER NOT NULL,
    title TEXT NOT NULL, summary TEXT NOT NULL,
    FOREIGN KEY(parent_id) REFERENCES topics (id) ON DELETE CASCADE
);
CREATE TABLE evidence (
    id INTEGER NOT NULL, handle TEXT NOT NULL, source TEXT NOT NULL,
    relative_path TEXT NOT NULL, sha256 TEXT NOT NULL, page INTEGER, heading_path TEXT,
    text TEXT NOT NULL, representation TEXT NOT NULL, profile TEXT NOT NULL,
    created_at TEXT NOT NULL, PRIMARY KEY (id), UNIQUE (handle)
);
CREATE TABLE evidence_confirmations (
    evidence_id INTEGER NOT NULL, sha256 TEXT NOT NULL, page INTEGER, handle TEXT,
    PRIMARY KEY (evidence_id), FOREIGN KEY(evidence_id) REFERENCES evidence (id) ON DELETE CASCADE
);
CREATE TABLE topic_evidence (
    topic_id INTEGER NOT NULL, evidence_id INTEGER NOT NULL, position INTEGER NOT NULL,
    score FLOAT NOT NULL, PRIMARY KEY (topic_id, evidence_id),
    FOREIGN KEY(topic_id) REFERENCES topics (id) ON DELETE CASCADE,
    FOREIGN KEY(evidence_id) REFERENCES evidence (id) ON DELETE RESTRICT
);
CREATE TABLE questions (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT, topic_id INTEGER NOT NULL, kind TEXT NOT NULL,
    stem TEXT NOT NULL, code TEXT, reference_answer TEXT, created_at TEXT NOT NULL,
    CONSTRAINT question_kind CHECK (kind IN ('single','multiple','open')),
    FOREIGN KEY(topic_id) REFERENCES topics (id) ON DELETE RESTRICT
);
CREATE INDEX ix_questions_topic_id ON questions (topic_id);
CREATE TABLE question_options (
    question_id INTEGER NOT NULL, position INTEGER NOT NULL, text TEXT NOT NULL,
    correct BOOLEAN NOT NULL, PRIMARY KEY (question_id, position),
    FOREIGN KEY(question_id) REFERENCES questions (id) ON DELETE CASCADE
);
CREATE TABLE question_evidence (
    question_id INTEGER NOT NULL, evidence_id INTEGER NOT NULL, position INTEGER NOT NULL,
    PRIMARY KEY (question_id, evidence_id),
    FOREIGN KEY(question_id) REFERENCES questions (id) ON DELETE CASCADE,
    FOREIGN KEY(evidence_id) REFERENCES evidence (id) ON DELETE RESTRICT
);
CREATE INDEX ix_question_evidence_evidence_id ON question_evidence (evidence_id);
INSERT INTO subject VALUES ('os','t');
INSERT INTO materials VALUES (1,'a','x.pdf','s',10,1,'indexed',1,1,2,NULL,'t');
INSERT INTO topics VALUES (1, NULL, 0, 'Deadlock', 'circular wait');
INSERT INTO evidence VALUES (1, 'h1', 'a', 'x.pdf', 's', 1, 'Intro', 'circular wait',
    'default', 'topic-gate-1', 't');
INSERT INTO evidence_confirmations VALUES (1, 's2', 3, 'h2');
INSERT INTO topic_evidence VALUES (1, 1, 0, 2.0);
PRAGMA user_version = 4;
"""
SCHEMA_3 = SCHEMA_4.replace(
    "CREATE INDEX ix_question_evidence_evidence_id ON question_evidence (evidence_id);", ""
).replace("PRAGMA user_version = 4;", "PRAGMA user_version = 3;")
SCHEMA_5 = """
CREATE TABLE subject (
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (name)
);
CREATE TABLE materials (
    id INTEGER NOT NULL,
    source TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    available BOOLEAN NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (source, relative_path)
);
CREATE TABLE topics (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    parent_id INTEGER,
    position INTEGER NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    FOREIGN KEY(parent_id) REFERENCES topics (id) ON DELETE CASCADE
);
CREATE TABLE evidence (
    id INTEGER NOT NULL,
    handle TEXT NOT NULL,
    source TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    page INTEGER,
    heading_path TEXT,
    text TEXT NOT NULL,
    representation TEXT NOT NULL,
    profile TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (handle)
);
CREATE TABLE index_outcomes (
    material_id INTEGER NOT NULL,
    representation TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    status TEXT NOT NULL,
    pages INTEGER,
    chunks INTEGER NOT NULL,
    error TEXT,
    indexed_at TEXT NOT NULL,
    PRIMARY KEY (material_id, representation),
    CONSTRAINT outcome_status CHECK (status IN ('indexed','failed','skipped')),
    FOREIGN KEY(material_id) REFERENCES materials (id) ON DELETE CASCADE
);
CREATE TABLE evidence_confirmations (
    evidence_id INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    page INTEGER,
    handle TEXT,
    PRIMARY KEY (evidence_id),
    FOREIGN KEY(evidence_id) REFERENCES evidence (id) ON DELETE CASCADE
);
CREATE TABLE topic_evidence (
    topic_id INTEGER NOT NULL,
    evidence_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    score FLOAT NOT NULL,
    PRIMARY KEY (topic_id, evidence_id),
    FOREIGN KEY(topic_id) REFERENCES topics (id) ON DELETE CASCADE,
    FOREIGN KEY(evidence_id) REFERENCES evidence (id) ON DELETE RESTRICT
);
CREATE TABLE questions (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    topic_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    stem TEXT NOT NULL,
    code TEXT,
    reference_answer TEXT,
    created_at TEXT NOT NULL,
    CONSTRAINT question_kind CHECK (kind IN ('single','multiple','open')),
    FOREIGN KEY(topic_id) REFERENCES topics (id) ON DELETE RESTRICT
);
CREATE INDEX ix_questions_topic_id ON questions (topic_id);
CREATE TABLE question_options (
    question_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    text TEXT NOT NULL,
    correct BOOLEAN NOT NULL,
    PRIMARY KEY (question_id, position),
    FOREIGN KEY(question_id) REFERENCES questions (id) ON DELETE CASCADE
);
CREATE TABLE question_evidence (
    question_id INTEGER NOT NULL,
    evidence_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    PRIMARY KEY (question_id, evidence_id),
    FOREIGN KEY(question_id) REFERENCES questions (id) ON DELETE CASCADE,
    FOREIGN KEY(evidence_id) REFERENCES evidence (id) ON DELETE RESTRICT
);
CREATE INDEX ix_question_evidence_evidence_id ON question_evidence (evidence_id);
INSERT INTO subject VALUES ('os','t');
PRAGMA user_version = 5;
"""
# What a file of version 5 holds beside its materials, which `_old` adds.
ROWS_5 = SCHEMA_4[SCHEMA_4.index("INSERT INTO topics") : SCHEMA_4.index("PRAGMA user_version")]
# Version 6 added the table of indexes: this one's is `fixed`, which `_old` also gives its
# materials' outcomes.
SCHEMA_6 = (
    SCHEMA_5.replace("PRAGMA user_version = 5;", "")
    + """
CREATE TABLE indexes (
    name TEXT NOT NULL,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    active BOOLEAN NOT NULL,
    PRIMARY KEY (name)
);
CREATE UNIQUE INDEX ix_indexes_active ON indexes (active) WHERE active;
INSERT INTO indexes VALUES ('fixed', 'Fixed-size', 't', 1);
PRAGMA user_version = 6;
"""
)
# Version 7 added the handles. Its one is under `default`, which isn't the active index, so an
# upgrade that filed handles again would add a second one.
SCHEMA_7 = (
    SCHEMA_6.replace("PRAGMA user_version = 6;", "")
    + """
CREATE TABLE evidence_handles (
    evidence_id INTEGER NOT NULL,
    representation TEXT NOT NULL,
    handle TEXT NOT NULL,
    indexed_at TEXT NOT NULL,
    PRIMARY KEY (evidence_id, representation),
    FOREIGN KEY(evidence_id) REFERENCES evidence (id) ON DELETE CASCADE,
    FOREIGN KEY(representation) REFERENCES indexes (name) ON DELETE CASCADE
);
INSERT INTO indexes VALUES ('default', 'Standard', 't', 0);
PRAGMA user_version = 7;
"""
).replace("    handle TEXT,\n    PRIMARY KEY (evidence_id),", "    PRIMARY KEY (evidence_id),")
HANDLE_7 = "INSERT INTO evidence_handles VALUES (1, 'default', 'h1', 't');"
SCHEMAS = {
    1: SCHEMA_1,
    2: SCHEMA_2,
    3: SCHEMA_3,
    4: SCHEMA_4,
    5: SCHEMA_5 + ROWS_5,
    6: SCHEMA_6 + ROWS_5,
    7: SCHEMA_7 + ROWS_5.replace("'s2', 3, 'h2'", "'s2', 3") + HANDLE_7,
}
EARLIER = sorted(SCHEMAS)


def _index_of(version):
    return "fixed" if version >= 6 else "default"


# id, source, relative_path, sha256, size, mtime_ns, status, available, pages, chunks, error,
# indexed_at: the first is in every script above.
MATERIALS = [
    (1, "a", "x.pdf", "s", 10, 1, "indexed", 1, 1, 2, None, "t"),
    (2, "a", "bad.pdf", "f", 11, 2, "failed", 1, None, 0, "no text layer", "t2"),
    (3, "a", "notes.bin", "k", 12, 3, "skipped", 1, None, 0, "unsupported", "t3"),
    (4, "b", "gone.pdf", "g", 13, 4, "indexed", 0, 7, 9, None, "t4"),
    (5, "b", "copied.pdf", "c", 14, -1, "indexed", 1, 2, 3, None, "t5"),
]
QUESTIONS = """
INSERT INTO questions VALUES (1, 1, 'open', 'Why?', NULL, 'Because.', 't');
INSERT INTO question_options VALUES (1, 0, 'yes', 1);
INSERT INTO question_evidence VALUES (1, 1, 0);
"""
NEW_TABLES = {
    "topics",
    "evidence",
    "evidence_confirmations",
    "topic_evidence",
    "questions",
    "question_options",
    "question_evidence",
    "index_outcomes",
    "indexes",
    "evidence_handles",
    "evidence_marks",
}


@pytest.fixture(autouse=True)
def os_subject(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))


def _old(tmp_path, version):
    path = tmp_path / "subjects" / "os" / "subject.db"
    with sqlite3.connect(path) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMAS[version])
        if version < 5:
            c.executemany(f"INSERT INTO materials VALUES ({','.join('?' * 12)})", MATERIALS[1:])
        else:
            for i, source, path_, sha, size, mtime, status, there, pages, n, error, at in MATERIALS:
                c.execute(
                    "INSERT INTO materials VALUES (?,?,?,?,?,?,?)",
                    (i, source, path_, sha, size, mtime, there),
                )
                c.execute(
                    "INSERT INTO index_outcomes VALUES (?,?,?,?,?,?,?,?)",
                    (i, _index_of(version), sha, status, pages, n, error, at),
                )
        if version >= 3:
            c.executescript(QUESTIONS)
    return path


def _query(path, sql):
    with sqlite3.connect(path) as c:
        return c.execute(sql).fetchall()


def _state(path):
    """The schema, every row and the version."""
    with sqlite3.connect(path) as c:
        schema = c.execute("SELECT type, name, sql FROM sqlite_master ORDER BY name").fetchall()
        rows = {
            name: c.execute(f"SELECT * FROM {name}").fetchall()
            for kind, name, _ in schema
            if kind == "table"
        }
        return c.execute("PRAGMA user_version").fetchone()[0], schema, rows


def _others(path):
    """Every table but the two the upgrade rebuilds, by column name."""
    tables = {r[0] for r in _query(path, "SELECT name FROM sqlite_master WHERE type='table'")}
    found = {}
    with sqlite3.connect(path) as c:
        c.row_factory = sqlite3.Row
        for table in tables - {"materials", "index_outcomes", "sqlite_sequence"}:
            found[table] = [dict(row) for row in c.execute(f"SELECT * FROM {table}")]
    return found


# The outcomes of the index the file itself records; an upgraded one records only `default`.
JOINED = """
SELECT m.id, m.source, m.relative_path, m.sha256, m.size, m.mtime_ns, o.status, m.available,
    o.pages, o.chunks, o.error, o.indexed_at
FROM materials m JOIN index_outcomes o
    ON o.material_id = m.id AND o.representation = (SELECT name FROM indexes WHERE active)
    AND o.sha256 = m.sha256
ORDER BY m.id
"""
TWO_TABLES = (
    "SELECT sql FROM sqlite_master WHERE name IN ('materials','index_outcomes') ORDER BY name"
)


def _study(path):
    """The map, the questions and the citations, as rows joined the way they are read."""
    queries = [
        "SELECT * FROM topics ORDER BY id",
        "SELECT * FROM topic_evidence ORDER BY 1, 3",
        "SELECT * FROM evidence ORDER BY id",
    ]
    return [_query(path, q) for q in queries]


# What a citation shows of the index's passage before and after: its own key while the file is at
# its revision, a confirmed handle at the confirmed one.
SHOWN = """
SELECT e.handle, h.representation, h.handle, h.indexed_at FROM evidence_handles h
JOIN evidence e ON e.id = h.evidence_id ORDER BY 1
"""


@pytest.mark.parametrize("version", EARLIER)
def test_each_earlier_version_upgrades_and_reads_back_equal(tmp_path, version):
    path = _old(tmp_path, version)
    before = _others(path)
    study = _study(path) if version > 1 else None
    outcomes = _query(path, "SELECT * FROM index_outcomes") if version >= 5 else None
    SubjectDatabase(tmp_path).engine("os")
    index = _index_of(version)
    title = "Fixed-size" if version >= 6 else "Standard"
    unused = [("default", "Standard", "t", 0)] if version == 7 else []
    assert _query(path, "SELECT * FROM indexes ORDER BY active DESC") == [
        (index, title, "t", 1),
        *unused,
    ]
    assert _query(path, "SELECT * FROM evidence_marks") == []
    if outcomes is not None:
        assert _query(path, "SELECT * FROM index_outcomes") == outcomes
    assert _state(path)[0] == subject_db.SCHEMA_VERSION
    assert NEW_TABLES <= set(_state(path)[2])
    assert _query(path, JOINED) == MATERIALS
    assert _query(path, "SELECT count(*) FROM index_outcomes") == [(len(MATERIALS),)]
    if study is not None:
        assert _study(path) == study
    # the citation's file is at the revision of its passage, not of its confirmation
    held = "default" if version == 7 else index
    assert _query(path, SHOWN) == ([] if version == 1 else [("h1", held, "h1", "t")])
    after = _others(path)
    for table, rows in before.items():
        if table == "evidence_confirmations":
            rows = [{k: v for k, v in row.items() if k != "handle"} for row in rows]
        assert after[table] == rows, table
    for table in after.keys() - before.keys() - {"indexes", "evidence_handles"}:
        assert after[table] == [], table
    assert _query(path, "PRAGMA foreign_key_check") == []
    assert _query(path, "PRAGMA integrity_check") == [("ok",)]

    fresh = tmp_path / "fresh"
    FileRegistry(fresh).write_manifest(Manifest("os", None, "t"))
    SubjectDatabase(fresh).engine("os")
    assert _sql(path) == _sql(fresh / "subjects/os/subject.db")
    assert len(_query(path, TWO_TABLES)) == 2
    columns = "SELECT name FROM pragma_table_info('evidence_confirmations')"
    assert _query(path, columns) == _query(fresh / "subjects/os/subject.db", columns)


@pytest.mark.parametrize(
    "version, confirmed, file, outcome, shown",
    [
        (6, "h2", "s2", ("s2", "indexed", 1), "h2"),  # confirmed where the file is now
        (6, "h2", "s", ("s", "indexed", 1), "h1"),  # the edit was undone and indexed again
        (6, "h2", "s", ("s2", "indexed", 1), None),  # undone, and the index still holds the edit
        (6, "h2", "s2", ("s2", "failed", 1), None),
        (6, "h2", "s2", ("s2", "indexed", 0), None),  # the file wasn't found
        (6, None, "s2", ("s2", "indexed", 1), None),  # a confirmation without a handle
        (2, None, "s2", ("s2", "indexed", 1), None),
    ],
)
def test_the_upgrade_files_only_handles_the_index_holds(
    tmp_path, version, confirmed, file, outcome, shown
):
    path = _old(tmp_path, version)
    sha, status, available = outcome
    with sqlite3.connect(path) as c:
        c.execute("UPDATE materials SET sha256 = ?, available = ? WHERE id = 1", (file, available))
        if version < 5:
            c.execute("UPDATE materials SET status = ? WHERE id = 1", (status,))
        else:
            c.execute(
                "UPDATE index_outcomes SET sha256 = ?, status = ? WHERE material_id = 1",
                (sha, status),
            )
            c.execute("UPDATE evidence_confirmations SET handle = ?", (confirmed,))
    SubjectDatabase(tmp_path).engine("os")
    assert _query(path, "SELECT handle FROM evidence_handles") == ([(shown,)] if shown else [])


async def test_an_undone_edit_gets_a_handle_only_from_a_lookup(tmp_path):
    """The upgrade comes between the scan that undid an edit and the next completed run."""
    path = _old(tmp_path, 6)  # the citation was confirmed at `s2`, on page 3
    with sqlite3.connect(path) as c:
        c.execute("UPDATE materials SET sha256 = 's' WHERE id = 1")
        c.execute("UPDATE index_outcomes SET sha256 = 's2' WHERE material_id = 1")
    database = SubjectDatabase(tmp_path)
    database.engine("os")
    with sqlite3.connect(path) as c:  # the edit is made again, and scanned
        c.execute("UPDATE materials SET sha256 = 's2' WHERE id = 1")
    assert _query(path, "SELECT * FROM evidence_handles") == []

    store = SqlCitationStore(database)
    (file,) = await store.files("os", "fixed")
    (wanted,) = await store.wanted("os", "fixed", file, 0, 500)
    assert (wanted.page, wanted.current) == (3, True)
    await store.store("os", "fixed", file, [Found(wanted.key, True, 3, "h3")])
    assert _query(path, "SELECT handle FROM evidence_handles") == [("h3",)]


@pytest.mark.parametrize("version", EARLIER)
def test_an_upgrade_that_fails_halfway_leaves_the_old_file_usable(tmp_path, version):
    """Each statement of the upgrade fails in turn, until the upgrade gets through them all."""
    failed_at = []
    for failing in range(1, 200):
        home = tmp_path / str(failing)
        FileRegistry(home).write_manifest(Manifest("os", None, "t"))
        path = _old(home, version)
        before = _state(path)
        ran = []

        def fail(*args, ran=ran, failing=failing):
            ran.append(1)
            if len(ran) == failing:
                failed_at.append(args[2])
                raise RuntimeError("disk full")

        event.listen(Engine, "after_cursor_execute", fail)
        try:
            SubjectDatabase(home).engine("os")
            break
        except RuntimeError as error:
            assert str(error) == "disk full"
        finally:
            event.remove(Engine, "after_cursor_execute", fail)
        assert _state(path) == before, failing
        SubjectDatabase(home).engine("os")
        assert _query(path, JOINED) == MATERIALS
    assert failing > (3 if version == 7 else 8), (
        "the upgrade ran too few statements to have been made to fail"
    )
    halfway = {6: "INSERT INTO evidence_handles", 7: "CREATE TABLE evidence_marks"}
    expected = halfway.get(version, "INSERT INTO indexes")
    assert any(statement.lstrip().startswith(expected) for statement in failed_at)


def _sql(path):
    """The two tables' definitions, whatever their line layout."""
    return [" ".join(sql.split()) for (sql,) in _query(path, TWO_TABLES)]


def _evidence_lookup(path):
    with sqlite3.connect(path) as c:
        plan = c.execute("EXPLAIN QUERY PLAN SELECT 1 FROM question_evidence WHERE evidence_id = 1")
        return " ".join(row[3] for row in plan)


@pytest.mark.parametrize("version", [None, *EARLIER])
def test_deleting_evidence_never_scans_the_questions_citing_it(tmp_path, version):
    path = _old(tmp_path, version) if version else tmp_path / "subjects" / "os" / "subject.db"
    SubjectDatabase(tmp_path).engine("os")
    assert "ix_question_evidence_evidence_id" in _evidence_lookup(path)


@pytest.mark.parametrize("version", EARLIER)
def test_two_processes_can_open_an_old_file_at_once(tmp_path, version):
    path = _old(tmp_path, version)
    databases = [SubjectDatabase(tmp_path), SubjectDatabase(tmp_path)]
    barrier = threading.Barrier(2)

    def open_it(database):
        barrier.wait(5)
        database.engine("os")

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(open_it, databases, timeout=10))  # re-raises what either thread raised
    assert _state(path)[0] == subject_db.SCHEMA_VERSION
    assert _query(path, JOINED) == MATERIALS


def test_deleting_a_material_deletes_its_outcomes(tmp_path):
    path = _old(tmp_path, 4)
    engine = SubjectDatabase(tmp_path).engine("os")
    with engine.begin() as c:
        c.exec_driver_sql("DELETE FROM materials WHERE id = 1")
    assert _query(path, "SELECT material_id FROM index_outcomes ORDER BY 1") == [
        (2,),
        (3,),
        (4,),
        (5,),
    ]


def test_foreign_keys_are_enforced(tmp_path):
    engine = SubjectDatabase(tmp_path).engine("os")
    with engine.begin() as c:
        c.execute(insert(topics_table).values(id=1, position=0, title="t", summary="s"))
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(
            insert(topic_evidence_table).values(topic_id=1, evidence_id=99, position=0, score=1.0)
        )


def test_a_topic_id_is_never_reused(tmp_path):
    engine = SubjectDatabase(tmp_path).engine("os")
    row = insert(topics_table).values(position=0, title="t", summary="s")
    with engine.begin() as c:
        (first,) = c.execute(row).inserted_primary_key
        c.execute(topics_table.delete())
        (second,) = c.execute(row).inserted_primary_key
    assert second > first


def _topic(conn, **values):
    row = {"position": 0, "title": "t", "summary": "s", **values}
    return conn.execute(insert(topics_table).values(row)).inserted_primary_key[0]


def _question(conn, topic_id):
    values = {"topic_id": topic_id, "kind": "open", "stem": "Why?", "created_at": "t"}
    return conn.execute(insert(questions_table).values(values)).inserted_primary_key[0]


def _snapshot(conn):
    values = {
        "handle": "h1",
        "source": "a",
        "relative_path": "x.pdf",
        "sha256": "s",
        "text": "circular wait",
        "representation": "default",
        "profile": "p",
        "created_at": "t",
    }
    return conn.execute(insert(evidence_table).values(values)).inserted_primary_key[0]


def _count(conn, table):
    return len(conn.execute(table.select()).all())


def test_a_topic_with_a_question_cannot_be_deleted_even_with_its_parent(tmp_path):
    engine = SubjectDatabase(tmp_path).engine("os")
    with engine.begin() as c:
        parent = _topic(c)
        child = _topic(c, parent_id=parent)
        _question(c, child)
    for doomed in (child, parent):
        with pytest.raises(IntegrityError), engine.begin() as c:
            c.execute(topics_table.delete().where(topics_table.c.id == doomed))
    with engine.begin() as c:
        assert _count(c, topics_table) == 2 and _count(c, questions_table) == 1


def test_a_snapshot_a_question_cites_cannot_be_deleted(tmp_path):
    engine = SubjectDatabase(tmp_path).engine("os")
    with engine.begin() as c:
        question, evidence = _question(c, _topic(c)), _snapshot(c)
        c.execute(
            insert(question_evidence_table).values(
                question_id=question, evidence_id=evidence, position=0
            )
        )
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(evidence_table.delete())


def test_deleting_a_question_deletes_its_options_and_links_and_its_id_is_not_reused(tmp_path):
    engine = SubjectDatabase(tmp_path).engine("os")
    with engine.begin() as c:
        question, evidence = _question(c, _topic(c)), _snapshot(c)
        c.execute(
            insert(question_options_table).values(
                question_id=question, position=0, text="yes", correct=True
            )
        )
        c.execute(
            insert(question_evidence_table).values(
                question_id=question, evidence_id=evidence, position=0
            )
        )
        c.execute(questions_table.delete())
        assert _count(c, question_options_table) == _count(c, question_evidence_table) == 0
        assert _question(c, 1) > question


def test_a_question_has_a_known_kind(tmp_path):
    engine = SubjectDatabase(tmp_path).engine("os")
    with pytest.raises(IntegrityError), engine.begin() as c:
        topic = _topic(c)
        c.execute(
            insert(questions_table).values(topic_id=topic, kind="essay", stem="?", created_at="t")
        )


def test_the_upgrade_drops_a_stored_cause_that_holds_a_path(tmp_path):
    path = _old(tmp_path, 4)
    leaked = "parser failed: cannot identify '/Users/ana maria/Groundly/staging/op-1/f-2/a.png'"
    with sqlite3.connect(path) as c:
        c.execute("UPDATE materials SET error = ? WHERE id = 2", (leaked,))
    before = _query(path, "SELECT id, sha256, status, chunks, indexed_at FROM materials")
    SubjectDatabase(tmp_path).engine("os")
    causes = dict(_query(path, "SELECT material_id, error FROM index_outcomes"))
    assert causes[2].startswith("an earlier version") and "/" not in causes[2]
    assert causes[3] == "unsupported"
    assert (
        _query(path, "SELECT material_id, sha256, status, chunks, indexed_at FROM index_outcomes")
        == before
    )


def _outcome(conn, representation="default", status="indexed", sha256="old"):
    conn.exec_driver_sql(
        "INSERT INTO materials VALUES (1,'a','x.pdf','new',10,1,1) ON CONFLICT DO NOTHING"
    )
    conn.exec_driver_sql(
        "INSERT INTO index_outcomes VALUES (1,?,?,?,NULL,0,NULL,'t')",
        (representation, sha256, status),
    )


@pytest.mark.parametrize(
    "holds, active",
    [("nothing", False), ("failed", False), ("old revision", True), ("evidence", True)],
)
def test_the_upgrade_decides_activity(tmp_path, holds, active):
    path = tmp_path / "subjects" / "os" / "subject.db"
    with sqlite3.connect(path) as c:
        c.executescript(SCHEMA_5)
        if holds in ("failed", "old revision"):
            status = "failed" if holds == "failed" else "indexed"
            c.execute("INSERT INTO materials VALUES (1,'a','x.pdf','new',10,1,1)")
            c.execute(
                "INSERT INTO index_outcomes VALUES (1,'default','old',?,NULL,0,NULL,'t')",
                (status,),
            )
        if holds == "evidence":
            c.executescript(ROWS_5)
    SubjectDatabase(tmp_path).engine("os")
    assert _query(path, "SELECT name, active FROM indexes") == [("default", active)]


def test_a_new_subject_has_no_index(tmp_path):
    with SubjectDatabase(tmp_path).engine("os").connect() as c:
        assert subject_db.course_index(c) is None
        assert subject_db.index_name(c) == "default"


def _add_index(conn, name, active=False):
    conn.execute(
        insert(subject_db.indexes_table).values(
            name=name, title=name.title(), created_at="t", active=active
        )
    )


def test_at_most_one_index_is_active(tmp_path):
    engine = SubjectDatabase(tmp_path).engine("os")
    with engine.begin() as c:
        _add_index(c, "default", active=True)
        _add_index(c, "by-line")
    with pytest.raises(IntegrityError), engine.begin() as c:
        _add_index(c, "third", active=True)


def test_the_course_index_is_the_active_one_else_the_recorded_one(tmp_path):
    with SubjectDatabase(tmp_path).engine("os").begin() as c:
        _add_index(c, "by-line")
        assert subject_db.course_index(c) == subject_db.CourseIndex("by-line", "By-Line", False)
        assert subject_db.index_name(c) == "by-line"
        _add_index(c, "default", active=True)
        assert subject_db.index_name(c) == "default"


@pytest.mark.parametrize("holds", ["indexed", "evidence"])
def test_the_first_indexed_file_activates(tmp_path, holds):
    with SubjectDatabase(tmp_path).engine("os").begin() as c:
        _add_index(c, "by-line")
        _outcome(c, "by-line", "failed")
        _outcome(c, "default")  # another index's file says nothing about this one
        subject_db.activate(c, "by-line")
        assert not subject_db.course_index(c).active
        if holds == "indexed":
            c.exec_driver_sql("UPDATE index_outcomes SET status = 'indexed'")
        else:
            _snapshot(c)
        subject_db.activate(c, "without-a-row")
        assert not subject_db.course_index(c).active
        subject_db.activate(c, "by-line")
        assert subject_db.course_index(c) == subject_db.CourseIndex("by-line", "By-Line", True)
        _add_index(c, "third")
        _outcome(c, "third")
        subject_db.activate(c, "third")  # one is active already
        assert subject_db.index_name(c) == "by-line"


def test_index_lost_is_false_while_active_or_holding_an_outcome(tmp_path):
    engine = SubjectDatabase(tmp_path).engine("os")
    with engine.begin() as c:
        assert subject_db.index_lost(c, "default")
        _add_index(c, "default", active=True)
        assert not subject_db.index_lost(c, "default")
        _add_index(c, "by-line")
        assert subject_db.index_lost(c, "by-line")
        _outcome(c, "by-line", "failed")
        assert not subject_db.index_lost(c, "by-line")
        subject_db.clear_index(c, "by-line")
        assert subject_db.index_lost(c, "by-line")
        subject_db.clear_index(c, "default")
        assert not subject_db.index_lost(c, "default")
    assert _query(tmp_path / "subjects/os/subject.db", "SELECT name FROM indexes ORDER BY 1") == [
        ("by-line",),
        ("default",),
    ]


def test_clear_index_drops_only_outcomes_and_handles_of_that_index(tmp_path):
    engine = SubjectDatabase(tmp_path).engine("os")
    with engine.begin() as c:
        _add_index(c, "default", active=True)
        _add_index(c, "by-line")
        _outcome(c, "default")
        _outcome(c, "by-line")
        ev_id = _snapshot(c)
        c.execute(
            insert(subject_db.evidence_confirmations_table).values(
                evidence_id=ev_id, sha256="s2", page=2
            )
        )
        c.execute(
            insert(subject_db.evidence_handles_table).values(
                evidence_id=ev_id, representation="default", handle="h-def", indexed_at="t"
            )
        )
        c.execute(
            insert(subject_db.evidence_handles_table).values(
                evidence_id=ev_id, representation="by-line", handle="h-by", indexed_at="t"
            )
        )
        subject_db.clear_index(c, "by-line")
        assert _count(c, subject_db.evidence_table) == 1
        assert _count(c, subject_db.evidence_confirmations_table) == 1
        assert c.execute(subject_db.index_outcomes_table.select()).all() == [
            (1, "default", "old", "indexed", None, 0, None, "t")
        ]
        assert c.execute(subject_db.evidence_handles_table.select()).all() == [
            (ev_id, "default", "h-def", "t")
        ]
        assert [r.name for r in c.execute(subject_db.indexes_table.select()).all()] == [
            "default",
            "by-line",
        ]
