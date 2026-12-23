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


async def test_a_job_keeps_the_sources_it_could_not_reach(tmp_path):
    store = SqlJobStore(tmp_path / "jobs.db")
    job = await store.add(Job("index", "os", None, created_at="t1"))
    assert (await store.get(job.id)).unavailable_sources is None
    job.start("t2")
    job.finish("t3", stopped_on_cancel=False, unavailable_sources=["labs"])
    await store.save(job)
    assert (await store.get(job.id)).unavailable_sources == ["labs"]


async def test_a_schema_1_jobs_db_is_upgraded_in_place(tmp_path):
    with sqlite3.connect(tmp_path / "jobs.db") as c:
        c.execute(
            "CREATE TABLE jobs (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, subject TEXT NOT NULL,"
            " sources JSON, state TEXT NOT NULL, created_at TEXT NOT NULL, started_at TEXT,"
            " finished_at TEXT, retry_of INTEGER, error TEXT, reason TEXT)"
        )
        c.execute(
            "INSERT INTO jobs (kind, subject, state, created_at) VALUES ('index', 'os', 'failed', 't')"
        )
        c.execute("PRAGMA user_version = 1")
    store = SqlJobStore(tmp_path / "jobs.db")
    old = await store.get(1)
    assert (old.state, old.unavailable_sources) == ("failed", None)
    with sqlite3.connect(tmp_path / "jobs.db") as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 4
        assert "params" in {r[1] for r in c.execute("PRAGMA table_info(jobs)")}


async def test_an_upgrade_interrupted_after_its_column_was_added_completes(tmp_path):
    with sqlite3.connect(tmp_path / "jobs.db") as c:
        c.execute(
            "CREATE TABLE jobs (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, subject TEXT NOT NULL,"
            " sources JSON, state TEXT NOT NULL, created_at TEXT NOT NULL, started_at TEXT,"
            " finished_at TEXT, retry_of INTEGER, error TEXT, reason TEXT,"
            " unavailable_sources JSON)"
        )
        c.execute("PRAGMA user_version = 1")  # the crash came before the version was written
    await SqlJobStore(tmp_path / "jobs.db").get(1)
    with sqlite3.connect(tmp_path / "jobs.db") as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 4
        assert "params" in {r[1] for r in c.execute("PRAGMA table_info(jobs)")}


async def test_schema_2_jobs_db_is_upgraded_to_v3_with_nullable_cache_fields(tmp_path):
    with sqlite3.connect(tmp_path / "jobs.db") as c:
        c.execute(
            "CREATE TABLE jobs (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, subject TEXT NOT NULL,"
            " sources JSON, state TEXT NOT NULL, created_at TEXT NOT NULL, started_at TEXT,"
            " finished_at TEXT, retry_of INTEGER, error TEXT, reason TEXT,"
            " unavailable_sources JSON)"
        )
        c.execute(
            "CREATE TABLE job_items (job_id INTEGER, seq INTEGER, source TEXT NOT NULL,"
            " relative_path TEXT NOT NULL, status TEXT NOT NULL, pages INTEGER,"
            " chunks INTEGER NOT NULL, error TEXT, at TEXT NOT NULL, PRIMARY KEY (job_id, seq))"
        )
        c.execute(
            "INSERT INTO jobs (kind, subject, state, created_at) VALUES ('index', 'os', 'succeeded', 't')"
        )
        c.execute(
            "INSERT INTO job_items (job_id, seq, source, relative_path, status, pages, chunks, error, at)"
            " VALUES (1, 1, 's', 'a.pdf', 'indexed', 1, 2, NULL, 't')"
        )
        c.execute("PRAGMA user_version = 2")

    store = SqlJobStore(tmp_path / "jobs.db")
    old = await store.get(1)
    assert old is not None and old.cache_warnings is None
    old_items = await store.items(1)
    assert len(old_items) == 1
    assert (old_items[0].cache.hits, old_items[0].cache.misses) == (0, 0)
    assert old_items[0].cache_warnings == []
    with sqlite3.connect(tmp_path / "jobs.db") as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 4
        assert "params" in {r[1] for r in c.execute("PRAGMA table_info(jobs)")}


async def test_cache_outcomes_and_warnings_persist_atomically_and_reject_malformed(tmp_path):
    from groundly_contracts.api import CacheStats
    from pydantic import ValidationError

    store = SqlJobStore(tmp_path / "jobs.db")
    job = await store.add(Job("index", "os", None, created_at="t1"))
    job.start("t2")
    await store.add_item(
        job.id,
        FileOutcome(
            source="s",
            relative_path="a.pdf",
            status="indexed",
            pages=1,
            chunks=2,
            error=None,
            cache=CacheStats(hits=0, misses=1, corrupt=1, write_failures=0),
            cache_warnings=["cache_corrupt"],
        ),
        "t2",
    )
    job.finish(
        "t3", stopped_on_cancel=False, unavailable_sources=[], cache_warnings=["prune_failed"]
    )
    await store.save(job)

    reloaded_job = await store.get(job.id)
    assert reloaded_job is not None and reloaded_job.cache_warnings == ["prune_failed"]
    reloaded_items = await store.items(job.id)
    assert reloaded_items[0].cache == CacheStats(hits=0, misses=1, corrupt=1, write_failures=0)
    assert reloaded_items[0].cache_warnings == ["cache_corrupt"]

    with sqlite3.connect(tmp_path / "jobs.db") as c:
        c.execute(
            "UPDATE job_items SET cache_stats = ? WHERE job_id = ?",
            ('{"hits": -1, "misses": 0, "corrupt": 0, "write_failures": 0}', job.id),
        )
    with pytest.raises(ValidationError):
        await store.items(job.id)


async def test_params_and_kind_round_trip(tmp_path):
    store = SqlJobStore(tmp_path / "jobs.db")
    params = {"path": "/b/os.zip", "replace": False}
    job = await store.add(Job("import", "os", None, created_at="t", params=params))
    plain = await store.add(Job("index", "os", None, created_at="t"))
    got = await store.get(job.id)
    assert (got.kind, got.params) == ("import", params)
    assert (await store.get(plain.id)).params is None
    with sqlite3.connect(tmp_path / "jobs.db") as c:
        assert c.execute("SELECT params FROM jobs WHERE id = ?", (plain.id,)).fetchone() == (None,)


async def test_a_version_3_file_is_upgraded_in_place_and_keeps_its_jobs(tmp_path):
    with sqlite3.connect(tmp_path / "jobs.db") as c:
        c.execute(
            "CREATE TABLE jobs (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, subject TEXT NOT NULL,"
            " sources JSON, state TEXT NOT NULL, created_at TEXT NOT NULL, started_at TEXT,"
            " finished_at TEXT, retry_of INTEGER, error TEXT, reason TEXT,"
            " unavailable_sources JSON, cache_warnings JSON)"
        )
        c.execute(
            "CREATE TABLE job_items (job_id INTEGER, seq INTEGER, source TEXT NOT NULL,"
            " relative_path TEXT NOT NULL, status TEXT NOT NULL, pages INTEGER,"
            " chunks INTEGER NOT NULL, error TEXT, at TEXT NOT NULL, cache_stats JSON,"
            " cache_warnings JSON, PRIMARY KEY (job_id, seq))"
        )
        for subject, state in (("os", "succeeded"), ("db", "failed")):
            c.execute(
                "INSERT INTO jobs (kind, subject, state, created_at) VALUES ('index', ?, ?, 't')",
                (subject, state),
            )
        for job_id, name in ((1, "a.pdf"), (2, "b.pdf")):
            c.execute(
                "INSERT INTO job_items (job_id, seq, source, relative_path, status, pages, chunks,"
                " at) VALUES (?, 1, 's', ?, 'indexed', 1, 2, 't')",
                (job_id, name),
            )
        c.execute("PRAGMA user_version = 3")
        items = c.execute("SELECT * FROM job_items ORDER BY job_id").fetchall()

    store = SqlJobStore(tmp_path / "jobs.db")
    jobs = [await store.get(1), await store.get(2)]
    assert [(j.subject, j.state, j.params) for j in jobs] == [
        ("os", "succeeded", None),
        ("db", "failed", None),
    ]
    with sqlite3.connect(tmp_path / "jobs.db") as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 4
        assert c.execute("SELECT * FROM job_items ORDER BY job_id").fetchall() == items


async def test_since_gives_the_jobs_from_that_time_on_newest_first(tmp_path):
    store = SqlJobStore(tmp_path / "jobs.db")
    early, late, later = ("2026-12-01T10:00:00+00:00", "2026-12-02T10:00:00+00:00", "2026-12-03")
    for created in (early, late, later):
        await store.add(Job("index", "os", None, created_at=created))
    assert [j.created_at for j in await store.since(late)] == [later, late]
