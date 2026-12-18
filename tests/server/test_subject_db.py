import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    evidence_table,
    question_evidence_index,
    question_evidence_table,
    question_options_table,
    questions_table,
    topic_evidence_table,
    topics_table,
)
from groundly_server.modules.subjects import Manifest
from groundly_server.modules.subjects.adapters import FileRegistry
from sqlalchemy import event, insert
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
MATERIAL = (1, "a", "x.pdf", "s", 10, 1, "indexed", 1, 1, 2, None, "t")
V2_TABLES = {"topics", "evidence", "evidence_confirmations", "topic_evidence"}
NEW_TABLES = V2_TABLES | {"questions", "question_options", "question_evidence"}


@pytest.fixture(autouse=True)
def os_subject(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))


def _schema_1(tmp_path):
    path = tmp_path / "subjects" / "os" / "subject.db"
    with sqlite3.connect(path) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA_1)
    return path


def _schema_2(tmp_path):
    path = tmp_path / "subjects" / "os" / "subject.db"
    with sqlite3.connect(path) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA_2)
    return path


def _state(path):
    with sqlite3.connect(path) as c:
        return (
            c.execute("PRAGMA user_version").fetchone()[0],
            {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")},
            c.execute("SELECT * FROM materials").fetchall(),
        )


def _rows(path):
    """Every row of the version 2 tables, with the columns they have."""
    with sqlite3.connect(path) as c:
        return {
            t: (
                [r[1] for r in c.execute(f"PRAGMA table_info({t})")],
                c.execute(f"SELECT * FROM {t}").fetchall(),
            )
            for t in sorted(V2_TABLES)
        }


def test_a_schema_1_file_keeps_its_materials(tmp_path):
    path = _schema_1(tmp_path)
    SubjectDatabase(tmp_path).engine("os")
    version, tables, materials = _state(path)
    assert version == 4 and NEW_TABLES <= tables
    assert materials == [MATERIAL]


def test_a_schema_2_file_keeps_every_row_and_gains_the_handle_column(tmp_path):
    path = _schema_2(tmp_path)
    before = _rows(path)
    SubjectDatabase(tmp_path).engine("os")
    version, tables, materials = _state(path)
    assert version == 4 and NEW_TABLES <= tables and materials == [MATERIAL]
    after = _rows(path)
    for table, (columns, rows) in before.items():
        if table == "evidence_confirmations":
            assert after[table] == ([*columns, "handle"], [(*rows[0], None)])
        else:
            assert after[table] == (columns, rows)


def _schema_3(tmp_path):
    """Schema 4 without its one addition, the index on question_evidence."""
    path = tmp_path / "subjects" / "os" / "subject.db"
    SubjectDatabase(tmp_path).engine("os")
    with sqlite3.connect(path) as c:
        c.executescript("""
            INSERT INTO materials VALUES (1,'a','x.pdf','s',10,1,'indexed',1,1,2,NULL,'t');
            INSERT INTO topics VALUES (1, NULL, 0, 'Deadlock', 'circular wait');
            INSERT INTO evidence VALUES (1, 'h1', 'a', 'x.pdf', 's', 1, 'Intro', 'circular wait',
                'default', 'question-gate-1', 't');
            INSERT INTO questions VALUES (1, 1, 'open', 'Why?', NULL, 'Because.', 't');
            INSERT INTO question_evidence VALUES (1, 1, 0);
            DROP INDEX IF EXISTS ix_question_evidence_evidence_id;
            PRAGMA user_version = 3;
        """)
    return path


def _evidence_lookup(path):
    with sqlite3.connect(path) as c:
        plan = c.execute("EXPLAIN QUERY PLAN SELECT 1 FROM question_evidence WHERE evidence_id = 1")
        return " ".join(row[3] for row in plan)


@pytest.mark.parametrize("schema", [None, _schema_1, _schema_2, _schema_3])
def test_deleting_evidence_never_scans_the_questions_citing_it(tmp_path, schema):
    path = schema(tmp_path) if schema else tmp_path / "subjects" / "os" / "subject.db"
    SubjectDatabase(tmp_path).engine("os")
    assert "ix_question_evidence_evidence_id" in _evidence_lookup(path)


def test_a_schema_3_file_keeps_every_row(tmp_path):
    path = _schema_3(tmp_path)
    before = _rows(path)
    SubjectDatabase(tmp_path).engine("os")
    version, _, materials = _state(path)
    assert version == 4 and materials == [MATERIAL]
    assert _rows(path) == before
    with sqlite3.connect(path) as c:
        assert c.execute("SELECT id, stem FROM questions").fetchall() == [(1, "Why?")]
        assert c.execute("SELECT * FROM question_evidence").fetchall() == [(1, 1, 0)]


def test_a_failed_upgrade_changes_nothing(tmp_path):
    path = _schema_1(tmp_path)

    def fail(*_args, **_kwargs):
        raise RuntimeError("disk full")

    database = SubjectDatabase(tmp_path)
    event.listen(topics_table, "after_create", fail)
    try:
        with pytest.raises(RuntimeError, match="disk full"):
            database.engine("os")
    finally:
        event.remove(topics_table, "after_create", fail)
    assert _state(path) == (1, {"materials", "subject"}, [MATERIAL])
    database.engine("os")
    assert _state(path)[0] == 4


def test_a_failed_upgrade_from_schema_2_changes_nothing(tmp_path):
    path = _schema_2(tmp_path)
    before, state = _rows(path), _state(path)

    def fail(*_args, **_kwargs):
        raise RuntimeError("disk full")

    database = SubjectDatabase(tmp_path)
    event.listen(question_evidence_table, "after_create", fail)
    try:
        with pytest.raises(RuntimeError, match="disk full"):
            database.engine("os")
    finally:
        event.remove(question_evidence_table, "after_create", fail)
    assert _state(path) == state and state[0] == 2
    assert _rows(path) == before  # the handle column is not there either
    database.engine("os")
    assert _state(path)[0] == 4


def test_a_failed_upgrade_from_schema_3_changes_nothing(tmp_path, monkeypatch):
    path = _schema_3(tmp_path)
    before, state = _rows(path), _state(path)
    real = question_evidence_index.create

    def create_then_fail(conn):
        real(conn)
        raise RuntimeError("disk full")

    with monkeypatch.context() as broken:
        broken.setattr(question_evidence_index, "create", create_then_fail)
        with pytest.raises(RuntimeError, match="disk full"):
            SubjectDatabase(tmp_path).engine("os")
    assert _state(path) == state and state[0] == 3
    assert _rows(path) == before
    assert "ix_question_evidence_evidence_id" not in _evidence_lookup(path)
    SubjectDatabase(tmp_path).engine("os")
    assert _state(path)[0] == 4


@pytest.mark.parametrize("schema", [_schema_1, _schema_2, _schema_3])
def test_two_processes_can_open_an_old_file_at_once(tmp_path, schema):
    path = schema(tmp_path)
    databases = [SubjectDatabase(tmp_path), SubjectDatabase(tmp_path)]
    barrier = threading.Barrier(2)

    def open_it(database):
        barrier.wait(5)
        database.engine("os")

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(open_it, databases, timeout=10))  # re-raises what either thread raised
    assert _state(path)[0] == 4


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
