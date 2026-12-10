import sqlite3

from groundly_server.modules.subjects import Material
from groundly_server.modules.subjects.adapters import SqlSubjectStore


def _m(path, status="indexed"):
    return Material(path, "ab" * 32, status, 1, 2, None, "2026-12-09T00:00:00Z")


async def test_materials_upsert_by_relative_path_in_a_versioned_db(tmp_path):
    store = SqlSubjectStore(tmp_path)
    assert not store.exists("demo")
    await store.save_materials("demo", [_m("a.pdf", "failed")])
    await store.save_materials("demo", [_m("a.pdf")])
    db = tmp_path / "subjects" / "demo" / "subject.db"
    with sqlite3.connect(db) as c:
        assert c.execute("select relative_path, status from materials").fetchall() == [
            ("a.pdf", "indexed")
        ]
        assert c.execute("pragma user_version").fetchone()[0] == 2
    assert store.exists("demo")
