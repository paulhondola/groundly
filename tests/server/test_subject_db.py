import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from groundly_server.infra.subject_db import (
    SubjectDatabase,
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
MATERIAL = (1, "a", "x.pdf", "s", 10, 1, "indexed", 1, 1, 2, None, "t")
NEW_TABLES = {"topics", "evidence", "evidence_confirmations", "topic_evidence"}


@pytest.fixture(autouse=True)
def os_subject(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))


def _schema_1(tmp_path):
    path = tmp_path / "subjects" / "os" / "subject.db"
    with sqlite3.connect(path) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA_1)
    return path


def _state(path):
    with sqlite3.connect(path) as c:
        return (
            c.execute("PRAGMA user_version").fetchone()[0],
            {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")},
            c.execute("SELECT * FROM materials").fetchall(),
        )


def test_a_schema_1_file_keeps_its_materials(tmp_path):
    path = _schema_1(tmp_path)
    SubjectDatabase(tmp_path).engine("os")
    version, tables, materials = _state(path)
    assert version == 2 and NEW_TABLES <= tables
    assert materials == [MATERIAL]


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
    assert _state(path)[0] == 2


def test_two_processes_can_open_an_old_file_at_once(tmp_path):
    path = _schema_1(tmp_path)
    databases = [SubjectDatabase(tmp_path), SubjectDatabase(tmp_path)]
    barrier = threading.Barrier(2)

    def open_it(database):
        barrier.wait(5)
        database.engine("os")

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(open_it, databases, timeout=10))  # re-raises what either thread raised
    assert _state(path)[0] == 2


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
