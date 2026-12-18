import sqlite3

import pytest
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.modules.subjects import Manifest, Material, StoreTooNew, SubjectNotFound
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore


@pytest.fixture(autouse=True)
def os_subject(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))


def _m(source, path, sha256="s", status="indexed"):
    return Material(source, path, sha256, 10, 1, status, True, 1, 2, None, "2026-12-09T00:00:00Z")


async def test_materials_are_keyed_by_source_and_path(tmp_path):
    store = SqlSubjectStore(SubjectDatabase(tmp_path))
    await store.save("os", [_m("a", "README.md"), _m("b", "README.md")])
    await store.save("os", [_m("a", "README.md", sha256="new")])
    rows = {(m.source, m.relative_path): m for m in await store.materials("os")}
    assert rows[("a", "README.md")].sha256 == "new" and rows[("b", "README.md")].sha256 == "s"
    assert len(rows) == 2


async def test_a_subject_without_a_db_has_no_materials_and_none_is_created(tmp_path):
    assert await SqlSubjectStore(SubjectDatabase(tmp_path)).materials("os") == []
    assert not (tmp_path / "subjects" / "os" / "subject.db").exists()


async def test_availability_flips_without_touching_outcomes(tmp_path):
    store = SqlSubjectStore(SubjectDatabase(tmp_path))
    await store.save("os", [_m("a", "x.pdf")])
    await store.set_available("os", [("a", "x.pdf")], False)
    (m,) = await store.materials("os")
    assert not m.available and m.status == "indexed"


async def test_schema_is_version_4(tmp_path):
    await SqlSubjectStore(SubjectDatabase(tmp_path)).save("os", [_m("a", "x.pdf", status="failed")])
    with sqlite3.connect(tmp_path / "subjects" / "os" / "subject.db") as c:
        assert c.execute("pragma user_version").fetchone()[0] == 4


async def test_a_newer_schema_is_named(tmp_path):
    folder = tmp_path / "subjects" / "os"
    with sqlite3.connect(folder / "subject.db") as c:
        c.execute("PRAGMA user_version = 5")
    with pytest.raises(StoreTooNew, match="schema 5"):
        await SqlSubjectStore(SubjectDatabase(tmp_path)).materials("os")


async def test_a_subject_without_a_manifest_is_never_recreated(tmp_path):
    """A job that races a removal fails by name instead of recreating the subject's folder."""
    store = SqlSubjectStore(SubjectDatabase(tmp_path))
    await store.save("os", [_m("a", "x.pdf")])
    FileRegistry(tmp_path).remove("os")
    for call in (store.save("os", [_m("a", "y.pdf")]), store.save("db", [_m("a", "x.pdf")])):
        with pytest.raises(SubjectNotFound):
            await call
    assert not (tmp_path / "subjects/os").exists() and not (tmp_path / "subjects/db").exists()
