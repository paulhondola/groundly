import errno
import os
import sqlite3
from dataclasses import replace

import pytest
from groundly_server.infra.subject_db import (
    SCHEMA_VERSION,
    SubjectDatabase,
    evidence_confirmations_table,
    evidence_handles_table,
    evidence_table,
)
from groundly_server.modules.subjects import (
    CourseIndex,
    IndexChanged,
    IndexIsActive,
    IndexNotFound,
    Manifest,
    Material,
    NothingSearchable,
    StoreTooNew,
    SubjectNotFound,
)
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from sqlalchemy import insert
from sqlalchemy.exc import OperationalError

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


def _handles(tmp_path):
    with sqlite3.connect(tmp_path / "subjects" / "os" / "subject.db") as c:
        return c.execute(
            "SELECT evidence_id, representation, handle FROM evidence_handles ORDER BY 1, 2"
        ).fetchall()


def _table(tmp_path, name):
    with sqlite3.connect(tmp_path / "subjects" / "os" / "subject.db") as c:
        return c.execute(f"SELECT * FROM {name} ORDER BY 1").fetchall()


async def test_a_switch_leaves_one_active_index(sql, tmp_path):
    await _scan(sql, "default", _m("a", "x", status=None))
    await sql.save("os", "default", [_m("a", "x")])
    await _scan(sql, "by-line", _m("a", "x", status=None), _m("a", "y", status=None))
    await sql.save("os", "by-line", [_m("a", "x"), _m("a", "y")])

    before = await sql.course("os")
    assert before.index == "default" and before.recorded is True

    switched, materials = await sql.switch("os", "by-line")
    assert switched == CourseIndex("by-line", "By line", True)
    assert _indexes(tmp_path) == [("by-line", "By line", 1), ("default", "Standard", 0)]
    after = await sql.course("os")
    assert after.index == "by-line" and after.recorded is True and after.materials == materials
    assert [m.status for m in after.materials] == ["indexed", "indexed"]

    await sql.switch("os", "default")
    assert await sql.course("os") == before


async def test_a_switch_is_refused_and_changes_nothing(sql, tmp_path):
    # Subject without subject.db raises IndexNotFound without creating a file.
    with pytest.raises(IndexNotFound, match="os has no index `by-line`$"):
        await sql.switch("os", "by-line")
    assert not (tmp_path / "subjects" / "os" / "subject.db").exists()

    await _scan(sql, "default", _m("a", "x", status=None))
    await sql.save("os", "default", [_m("a", "x")])
    # Index with only failed files.
    await _scan(sql, "by-line", _m("a", "x", status=None))
    await sql.save("os", "by-line", [_m("a", "x", status="failed")])
    before = _indexes(tmp_path)

    with pytest.raises(IndexNotFound, match="`by-line`, `default`"):
        await sql.switch("os", "missing")
    with pytest.raises(NothingSearchable, match="groundly index os --index by-line"):
        await sql.switch("os", "by-line")
    assert _indexes(tmp_path) == before

    # Index with only an outcome of an earlier revision.
    await sql.save("os", "by-line", [_m("a", "x", sha256="old")])
    await sql.save("os", "default", [_m("a", "x", sha256="new")])
    with pytest.raises(NothingSearchable):
        await sql.switch("os", "by-line")
    assert _indexes(tmp_path) == before

    # Index whose deletion has begun.
    await sql.save("os", "by-line", [_m("a", "x", sha256="new")])
    await sql.begin_delete("os", "by-line")
    with pytest.raises(NothingSearchable):
        await sql.switch("os", "by-line")
    assert _indexes(tmp_path) == before


async def test_a_deletion_can_stop_after_any_step(sql, tmp_path):
    database = SubjectDatabase(tmp_path)
    await _scan(sql, "default", _m("a", "x", status=None))
    await sql.save("os", "default", [_m("a", "x")])
    await _scan(sql, "by-line", _m("a", "x", status=None))
    await sql.save("os", "by-line", [_m("a", "x")])

    with database.engine("os").begin() as conn:
        ev_id = conn.execute(
            insert(evidence_table).values(
                handle="h1",
                source="a",
                relative_path="x",
                sha256="s",
                page=1,
                heading_path=None,
                text="text",
                representation="by-line",
                profile="p",
                created_at="t",
            )
        ).inserted_primary_key[0]
        conn.execute(
            insert(evidence_confirmations_table).values(evidence_id=ev_id, sha256="s2", page=2)
        )
        conn.execute(
            insert(evidence_handles_table).values(
                evidence_id=ev_id, representation="default", handle="hd", indexed_at="t"
            )
        )
        conn.execute(
            insert(evidence_handles_table).values(
                evidence_id=ev_id, representation="by-line", handle="hb", indexed_at="t"
            )
        )

    evidence_before = _table(tmp_path, "evidence")
    confirmations_before = _table(tmp_path, "evidence_confirmations")

    await sql.begin_delete("os", "by-line")
    listed = {i.name: files for i, files in await sql.indexes("os")}
    assert "by-line" in listed and not any(m.searchable for m in listed["by-line"])
    assert _handles(tmp_path) == [(ev_id, "default", "hd")]
    with pytest.raises(NothingSearchable):
        await sql.switch("os", "by-line")

    # Repeating begin_delete and then finish_delete completes the deletion.
    await sql.begin_delete("os", "by-line")
    await sql.finish_delete("os", "by-line")
    assert _indexes(tmp_path) == [("default", "Standard", 1)]
    assert _outcomes(tmp_path) == [("x", "default", "indexed")]
    assert _handles(tmp_path) == [(ev_id, "default", "hd")]
    assert _table(tmp_path, "evidence") == evidence_before
    assert _table(tmp_path, "evidence_confirmations") == confirmations_before


async def test_the_active_index_is_never_deleted(sql, tmp_path):
    await _scan(sql, "default", _m("a", "x", status=None))
    await sql.save("os", "default", [_m("a", "x")])

    with pytest.raises(IndexIsActive, match="Standard is active — switch to another index first"):
        await sql.begin_delete("os", "default")
    await sql.finish_delete("os", "default")
    assert _indexes(tmp_path) == [("default", "Standard", 1)]


async def test_removed_files_lose_their_outcome_in_every_index(sql, tmp_path):
    await _scan(sql, "default", _m("a", "x", status=None), _m("a", "y", status=None))
    await sql.save("os", "default", [_m("a", "x"), _m("a", "y")])
    await _scan(sql, "by-line", _m("a", "x", status=None), _m("a", "y", status=None))
    await sql.save("os", "by-line", [_m("a", "x", status="failed"), _m("a", "y")])

    await sql.drop_removed("os", [("a", "x")])
    assert _outcomes(tmp_path) == [
        ("x", "by-line", "failed"),
        ("y", "by-line", "indexed"),
        ("y", "default", "indexed"),
    ]

    # When both held `indexed`, dropping `y` leaves it waiting in both when available again.
    await sql.drop_removed("os", [("a", "y")])
    await sql.save("os", "default", [_m("a", "y", status=None)])
    for index in ("default", "by-line"):
        by_path = {m.relative_path: m for m in await sql.materials("os", index)}
        assert by_path["y"].waiting and not by_path["y"].searchable


async def test_reread_tells_a_deletion_from_a_switch(sql, tmp_path):
    # Subject without subject.db returns [] without creating a file.
    empty = await sql.course("os")
    assert not empty.recorded
    assert await sql.reread("os", empty) == []
    assert not (tmp_path / "subjects" / "os" / "subject.db").exists()

    # Course that never had an index (materials saved without recording an index).
    await sql.save("os", "default", [_m("a", "x", status=None)])
    unrecorded = await sql.course("os")
    assert not unrecorded.recorded
    assert [m.relative_path for m in await sql.reread("os", unrecorded)] == ["x"]

    # Active index with an outcome: switch keeps it readable; begin_delete and finish_delete raise.
    await _scan(sql, "default", _m("a", "x", status=None))
    await sql.save("os", "default", [_m("a", "x")])
    await _scan(sql, "by-line", _m("a", "x", status=None))
    await sql.save("os", "by-line", [_m("a", "x")])

    default_course = await sql.course("os")
    assert default_course.index == "default" and default_course.recorded is True

    await sql.switch("os", "by-line")
    assert [m.status for m in await sql.reread("os", default_course)] == ["indexed"]

    await sql.begin_delete("os", "default")
    with pytest.raises(IndexChanged, match="index of os changed meanwhile"):
        await sql.reread("os", default_course)

    await sql.finish_delete("os", "default")
    with pytest.raises(IndexChanged, match="index of os changed meanwhile"):
        await sql.reread("os", default_course)

    # Active index without any outcome (as after an import without files), also after a switch.
    home2 = tmp_path / "import_no_files"
    FileRegistry(home2).write_manifest(Manifest("imp", None, "t"))
    db2 = SubjectDatabase(home2)
    store2 = SqlSubjectStore(db2)
    await store2.record_import("imp", "default", "Standard", [])
    with db2.engine("imp").begin() as conn:
        conn.execute(
            insert(evidence_table).values(
                handle="h2",
                source="a",
                relative_path="x",
                sha256="s",
                page=1,
                heading_path=None,
                text="t",
                representation="default",
                profile="p",
                created_at="t",
            )
        )
    # Activate default through stored evidence, as record_import does when mapped.
    await store2.record_import("imp", "default", "Standard", [])
    imp_course = await store2.course("imp")
    assert (
        imp_course.index == "default" and imp_course.recorded is True and imp_course.materials == []
    )
    assert await store2.reread("imp", imp_course) == []

    await store2.record_scan("imp", "by-line", "By line", [_m("a", "x", status=None)], [])
    await store2.save("imp", "by-line", [_m("a", "x")])
    await store2.switch("imp", "by-line")
    # Default had no outcome, and its row is still present, so reread still succeeds after switch.
    assert [m.relative_path for m in await store2.reread("imp", imp_course)] == ["x"]


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="a mode locks no file here")
@pytest.mark.parametrize("opened", [False, True])
async def test_a_subject_db_that_cannot_be_opened_is_a_permission_error(tmp_path, opened):
    store = SqlSubjectStore(SubjectDatabase(tmp_path))
    await store.save("os", "default", [_m("a", "x.pdf")])
    if not opened:
        store = SqlSubjectStore(SubjectDatabase(tmp_path))
    path = tmp_path / "subjects/os/subject.db"
    path.chmod(0)
    try:
        with pytest.raises(PermissionError) as refused:
            await store.course("os")
    finally:
        path.chmod(0o600)
    assert refused.value.errno == errno.EACCES and str(tmp_path) not in str(refused.value)


async def test_a_readable_subject_db_that_cannot_be_opened_is_an_unnamed_io_error(tmp_path):
    await SqlSubjectStore(SubjectDatabase(tmp_path)).save("os", "default", [_m("a", "x.pdf")])
    wal = tmp_path / "subjects/os/subject.db-wal"
    wal.unlink(missing_ok=True)
    wal.mkdir()  # SQLite cannot open a folder as its log
    with pytest.raises(OSError) as refused:
        await SqlSubjectStore(SubjectDatabase(tmp_path)).course("os")
    assert refused.value.errno is None and str(tmp_path) not in str(refused.value)


async def test_another_database_error_is_not_renamed(tmp_path):
    store = SqlSubjectStore(SubjectDatabase(tmp_path))
    await store.save("os", "default", [_m("a", "x.pdf")])
    with sqlite3.connect(tmp_path / "subjects/os/subject.db") as db:
        db.execute("DROP TABLE materials")
    with pytest.raises(OperationalError):
        await store.course("os")
