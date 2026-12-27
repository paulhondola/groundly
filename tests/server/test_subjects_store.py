import sqlite3
from dataclasses import replace

import pytest
from groundly_server.infra.subject_db import SCHEMA_VERSION, SubjectDatabase
from groundly_server.modules.subjects import Manifest, Material, StoreTooNew, SubjectNotFound
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore

from tests.server.fakes import InMemorySubjectStore
from tests.server.material_rows import record_index


@pytest.fixture(autouse=True)
def os_subject(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))


def _m(source, path, sha256="s", status="indexed"):
    return Material(source, path, sha256, 10, 1, status, True, 1, 2, None, "2026-12-09T00:00:00Z")


@pytest.fixture(params=["sql", "memory"])
def store(request, tmp_path):
    if request.param == "memory":
        return InMemorySubjectStore()
    return SqlSubjectStore(SubjectDatabase(tmp_path))


async def test_materials_are_keyed_by_source_and_path(store):
    await store.save("os", "default", [_m("a", "README.md"), _m("b", "README.md")])
    await store.save("os", "default", [_m("a", "README.md", sha256="new")])
    rows = {(m.source, m.relative_path): m for m in await store.materials("os", "default")}
    assert rows[("a", "README.md")].sha256 == "new" and rows[("b", "README.md")].sha256 == "s"
    assert len(rows) == 2


async def test_a_subject_without_a_db_has_no_materials_and_none_is_created(tmp_path):
    assert await SqlSubjectStore(SubjectDatabase(tmp_path)).materials("os", "default") == []
    assert not (tmp_path / "subjects" / "os" / "subject.db").exists()


async def test_a_scan_that_misses_a_file_keeps_its_outcome(store):
    await store.save("os", "default", [_m("a", "x.pdf")])
    gone = replace(_m("a", "x.pdf", status=None), available=False)
    await store.record_scan("os", "default", "Standard", [gone], [("a", "x.pdf", "s")])
    m = await _one(store)
    assert not m.available and m.status == "indexed"


async def test_a_scan_clears_only_indexed_outcomes_the_index_lost(store):
    paths = ["held", "moved", "gone", "failed", "skipped", "changed"]
    status = {"failed": "failed", "skipped": "skipped"}
    await store.save(
        "os", "default", [_m("a", p, sha256="1", status=status.get(p, "indexed")) for p in paths]
    )
    await store.save("os", "default", [_m("a", "changed", sha256="2", status=None)])
    held = [("a", "held", "1"), ("a", "moved", "2")]
    await store.record_scan("os", "default", "Standard", [], held)
    rows = {m.relative_path: m for m in await store.materials("os", "default")}
    assert {p: m.status for p, m in rows.items()} == {
        "held": "indexed",
        "moved": None,
        "gone": None,
        "failed": "failed",
        "skipped": "skipped",
        "changed": None,
    }
    assert not rows["moved"].changed
    assert not rows["changed"].changed, "its old revision is gone from the index"


async def test_a_scan_is_recorded_whole_or_not_at_all(tmp_path):
    store = SqlSubjectStore(SubjectDatabase(tmp_path))
    await store.save("os", "default", [_m("a", "x.pdf")])
    with sqlite3.connect(tmp_path / "subjects" / "os" / "subject.db") as c:
        c.execute(
            "CREATE TRIGGER no_delete BEFORE DELETE ON index_outcomes "
            "BEGIN SELECT RAISE(ABORT, 'no'); END"
        )
    with pytest.raises(Exception, match="no"):
        await store.record_scan("os", "default", "Standard", [_m("a", "y.pdf", status=None)], [])
    assert [(m.relative_path, m.status) for m in await store.materials("os", "default")] == [
        ("x.pdf", "indexed")
    ]


async def test_a_new_file_has_the_schema_version(tmp_path):
    await SqlSubjectStore(SubjectDatabase(tmp_path)).save(
        "os", "default", [_m("a", "x.pdf", status="failed")]
    )
    with sqlite3.connect(tmp_path / "subjects" / "os" / "subject.db") as c:
        assert c.execute("pragma user_version").fetchone()[0] == SCHEMA_VERSION


async def test_a_newer_schema_is_named(tmp_path):
    folder = tmp_path / "subjects" / "os"
    with sqlite3.connect(folder / "subject.db") as c:
        c.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    with pytest.raises(StoreTooNew, match=f"schema {SCHEMA_VERSION + 1}"):
        await SqlSubjectStore(SubjectDatabase(tmp_path)).materials("os", "default")


async def _one(store):
    (material,) = await store.materials("os", "default")
    return material


async def test_a_changed_revision_keeps_the_old_outcome(store):
    await store.save("os", "default", [_m("a", "x.pdf", sha256="a")])
    await store.save("os", "default", [_m("a", "x.pdf", sha256="b", status=None)])
    m = await _one(store)
    assert m.waiting and m.changed and not m.searchable and not m.failed
    assert (m.status, m.pages, m.chunks, m.error, m.indexed_at) == (None, None, 0, None, None)
    await store.save("os", "default", [_m("a", "x.pdf", sha256="a", status=None)])
    m = await _one(store)
    assert m.searchable and not m.changed and not m.waiting
    assert (m.status, m.pages, m.chunks) == ("indexed", 1, 2)


async def test_a_new_file_waits_without_being_changed(store):
    await store.save("os", "default", [_m("a", "x.pdf", status=None)])
    m = await _one(store)
    assert m.waiting and not m.changed and m.chunks == 0


async def test_a_result_replaces_the_one_before(store):
    await store.save("os", "default", [_m("a", "x.pdf", sha256="a")])
    await store.save("os", "default", [_m("a", "x.pdf", sha256="b", status="failed")])
    m = await _one(store)
    assert m.failed and not m.changed
    await store.save("os", "default", [_m("a", "x.pdf", sha256="a", status=None)])
    m = await _one(store)
    assert m.waiting and m.changed, "the indexed outcome at `a` was replaced, not kept beside"


async def test_saving_keeps_a_materials_id(tmp_path):
    store = SqlSubjectStore(SubjectDatabase(tmp_path))
    await store.save("os", "default", [_m("a", "x.pdf"), _m("a", "y.pdf")])
    before = [m.id for m in await store.materials("os", "default")]
    await store.save(
        "os", "default", [_m("a", "y.pdf", sha256="new"), _m("a", "x.pdf", status=None)]
    )
    assert [m.id for m in await store.materials("os", "default")] == before and None not in before


async def test_a_subject_without_a_manifest_is_never_recreated(tmp_path):
    """A job that races a removal fails by name instead of recreating the subject's folder."""
    store = SqlSubjectStore(SubjectDatabase(tmp_path))
    await store.save("os", "default", [_m("a", "x.pdf")])
    FileRegistry(tmp_path).remove("os")
    for call in (
        store.save("os", "default", [_m("a", "y.pdf")]),
        store.save("db", "default", [_m("a", "x.pdf")]),
    ):
        with pytest.raises(SubjectNotFound):
            await call
    assert not (tmp_path / "subjects/os").exists() and not (tmp_path / "subjects/db").exists()


async def test_a_course_reads_its_index_and_its_files_together(tmp_path):
    database = SubjectDatabase(tmp_path)
    store = SqlSubjectStore(database)
    await store.save("os", "default", [_m("a", "x.pdf", status="failed")])
    await store.save("os", "by-line", [_m("a", "x.pdf")])
    course = await store.course("os")
    assert (course.index, [m.status for m in course.materials]) == ("default", ["failed"])
    with database.engine("os").begin() as conn:
        record_index(conn, "by-line")
    await store.save("os", "by-line", [_m("a", "x.pdf")])
    course = await store.course("os")
    assert (course.index, [m.status for m in course.materials]) == ("by-line", ["indexed"])


@pytest.fixture
def sql(tmp_path):
    return SqlSubjectStore(SubjectDatabase(tmp_path))


def _indexes(tmp_path):
    with sqlite3.connect(tmp_path / "subjects" / "os" / "subject.db") as c:
        return c.execute("SELECT name, title, active FROM indexes ORDER BY name").fetchall()


def _outcomes(tmp_path):
    with sqlite3.connect(tmp_path / "subjects" / "os" / "subject.db") as c:
        return c.execute(
            "SELECT m.relative_path, o.representation, o.status FROM index_outcomes o "
            "JOIN materials m ON m.id = o.material_id ORDER BY 1, 2"
        ).fetchall()


async def _scan(store, index, *materials):
    title = {"default": "Standard", "by-line": "By line"}[index]
    held = [(m.source, m.relative_path, m.sha256) for m in materials]
    await store.record_scan("os", index, title, list(materials), held)


async def test_a_scan_records_its_index(sql, tmp_path):
    await _scan(sql, "by-line", _m("a", "x", status=None))
    assert _indexes(tmp_path) == [("by-line", "By line", 0)]


async def test_a_recorded_index_is_replaced_with_its_outcomes(sql, tmp_path):
    await _scan(sql, "default", _m("a", "x", status="failed"))
    await sql.save("os", "default", [_m("a", "x", status="failed")])
    await _scan(sql, "by-line", _m("a", "x", status=None))
    assert _indexes(tmp_path) == [("by-line", "By line", 0)]
    assert _outcomes(tmp_path) == []


async def test_scans_without_a_read_keep_the_last_index(sql, tmp_path):
    for index in ("default", "by-line", "default"):
        await _scan(sql, index, _m("a", "x", status=None))
    assert _indexes(tmp_path) == [("default", "Standard", 0)]


async def test_a_scan_leaves_an_active_index_and_its_outcomes(sql, tmp_path):
    await _scan(sql, "default", _m("a", "x", status=None))
    await sql.save("os", "default", [_m("a", "x")])
    await _scan(sql, "by-line", _m("a", "x", status=None))
    assert _indexes(tmp_path) == [("by-line", "By line", 0), ("default", "Standard", 1)]
    assert _outcomes(tmp_path) == [("x", "default", "indexed")]


async def test_a_run_that_finds_nothing_records_no_index(sql, tmp_path):
    gone = replace(_m("a", "x", status=None), available=False)
    await _scan(sql, "default", gone)
    assert _indexes(tmp_path) == []
    await _scan(sql, "default", _m("a", "y", status=None))
    await _scan(sql, "by-line", gone)
    assert _indexes(tmp_path) == [("default", "Standard", 0)]


async def test_saving_before_the_scan_records_no_index(sql, tmp_path):
    await sql.save("os", "default", [_m("a", "x", status=None)])
    await sql.save("os", "default", [_m("a", "x")])
    assert _indexes(tmp_path) == []


@pytest.mark.parametrize(("status", "active"), [("indexed", 1), ("failed", 0)])
async def test_the_first_indexed_file_activates_through_the_store(sql, tmp_path, status, active):
    await _scan(sql, "by-line", _m("a", "x", status=None))
    await sql.save("os", "by-line", [_m("a", "x", status=status)])
    assert _indexes(tmp_path) == [("by-line", "By line", active)]
