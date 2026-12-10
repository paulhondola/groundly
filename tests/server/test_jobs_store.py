import sqlite3

import pytest
from groundly_contracts.api import FileOutcome
from groundly_server.modules.jobs.adapters import SqlJobStore
from groundly_server.modules.jobs.domain import Job
from groundly_server.modules.subjects import StoreTooNew


def outcome(path: str) -> FileOutcome:
    return FileOutcome(
        source="s", relative_path=path, status="indexed", pages=1, chunks=2, error=None
    )


async def test_store_round_trip_and_unfinished(tmp_path):
    store = SqlJobStore(tmp_path / "jobs.db")
    a = await store.add(Job("index", "os", ["x", "y"], created_at="t1"))
    b = await store.add(Job("index", "db", None, created_at="t2", retry_of=a.id))
    assert (a.id, b.id) == (1, 2)
    a.start("t3")
    await store.save(a)
    got = await store.get(a.id)
    assert got is not None and got.state == "running" and got.sources == ["x", "y"]
    assert (await store.get(b.id)).sources is None
    assert (await store.get(b.id)).retry_of == a.id
    assert await store.get(99) is None
    assert [j.id for j in await store.recent()] == [2, 1]
    assert [j.id for j in await store.recent(limit=1)] == [2]
    a.fail("t4", "boom")
    await store.save(a)
    assert [j.id for j in await store.unfinished()] == [2]

    await store.add_item(a.id, outcome("b.pdf"), "t")
    await store.add_item(a.id, outcome("a.pdf"), "t")
    assert [o.relative_path for o in await store.items(a.id)] == ["b.pdf", "a.pdf"]
    assert await store.items(b.id) == []


async def test_a_newer_schema_is_refused(tmp_path):
    path = tmp_path / "jobs.db"
    await SqlJobStore(path).recent()
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA user_version = 99")
    with pytest.raises(StoreTooNew):
        await SqlJobStore(path).recent()
