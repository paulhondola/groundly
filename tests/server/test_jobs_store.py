import logging
import sqlite3
from dataclasses import replace

import pytest
from groundly_contracts.api import FileOutcome
from groundly_server.modules.jobs.adapters import SCHEMA_VERSION, SqlJobStore
from groundly_server.modules.jobs.domain import Job, RunOutcome
from groundly_server.modules.subjects import StoreTooNew

from tests.server.fakes import InMemoryJobStore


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

    await store.add_items(a.id, [outcome("b.pdf"), outcome("a.pdf")], "t")
    await store.add_items(a.id, [], "t")
    await store.add_items(a.id, [outcome("0.pdf")], "t")
    assert [o.relative_path for o in await store.items(a.id)] == ["b.pdf", "a.pdf", "0.pdf"]
    assert await store.items(b.id) == []


async def test_progress_is_never_stored(tmp_path):
    store = SqlJobStore(tmp_path / "jobs.db")
    job = await store.add(Job("import", "os", None, created_at="t"))
    job.start("t")
    job.progress = (3, 10)
    await store.save(job)
    assert (await store.get(job.id)).progress is None
    with sqlite3.connect(tmp_path / "jobs.db") as c:
        assert "progress" not in {r[1] for r in c.execute("PRAGMA table_info(jobs)")}


async def test_a_newer_schema_is_refused(tmp_path):
    path = tmp_path / "jobs.db"
    await SqlJobStore(path).recent()
    with sqlite3.connect(path) as conn:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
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
        assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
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
        assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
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
        assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert "params" in {r[1] for r in c.execute("PRAGMA table_info(jobs)")}


async def test_cache_outcomes_and_warnings_persist_atomically_and_reject_malformed(tmp_path):
    from groundly_contracts.api import CacheStats
    from pydantic import ValidationError

    store = SqlJobStore(tmp_path / "jobs.db")
    job = await store.add(Job("index", "os", None, created_at="t1"))
    job.start("t2")
    await store.add_items(
        job.id,
        [
            FileOutcome(
                source="s",
                relative_path="a.pdf",
                status="indexed",
                pages=1,
                chunks=2,
                error=None,
                cache=CacheStats(hits=0, misses=1, corrupt=1, write_failures=0),
                cache_warnings=["cache_corrupt"],
            )
        ],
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


_CHOICE = ("model", "model_label", "effort")
_ADDED = {"params", "flow", "topic_id", "agent", "gate_writes", "isolation", *_CHOICE}
# What each build that used a version had added to the jobs table of version 3, and a value.
_BUILDS = {
    "3": (3, {}),
    "4, Phase 9a": (4, {"params": ("JSON", '{"path": "/b/os.groundly", "replace": false}')}),
    "4, Phase 8a": (
        4,
        {
            "flow": ("TEXT", "write"),
            "topic_id": ("INTEGER", 5),
            "agent": ("TEXT", "claude"),
            "gate_writes": ("JSON", '{"questions": 3}'),
            "isolation": ("TEXT", "held"),
        },
    ),
}


def _dump(path):
    with sqlite3.connect(path) as c:
        return list(c.iterdump()), c.execute("PRAGMA user_version").fetchone()[0]


@pytest.mark.parametrize("build", _BUILDS)
async def test_an_older_jobs_db_gets_every_missing_column_and_keeps_its_rows(tmp_path, build):
    version, added = _BUILDS[build]
    path = tmp_path / "jobs.db"
    with sqlite3.connect(path) as c:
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
        for column, (kind, _value) in added.items():
            c.execute(f"ALTER TABLE jobs ADD COLUMN {column} {kind}")
        c.execute(
            "INSERT INTO jobs (kind, subject, state, created_at, error)"
            " VALUES ('index', 'os', 'failed', 't', 'boom')"
        )
        for column, (_kind, value) in added.items():
            c.execute(f"UPDATE jobs SET {column} = ?", (value,))
        c.execute(
            "INSERT INTO job_items (job_id, seq, source, relative_path, status, pages, chunks, at)"
            " VALUES (1, 1, 's', 'a.pdf', 'indexed', 1, 2, 't')"
        )
        c.execute(f"PRAGMA user_version = {version}")
        c.row_factory = sqlite3.Row
        job = dict(c.execute("SELECT * FROM jobs").fetchone())
        items = [tuple(r) for r in c.execute("SELECT * FROM job_items")]

    old = await SqlJobStore(path).get(1)
    assert (old.state, old.error) == ("failed", "boom")
    with sqlite3.connect(path) as c:
        c.row_factory = sqlite3.Row
        upgraded = dict(c.execute("SELECT * FROM jobs").fetchone())
        assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert [tuple(r) for r in c.execute("SELECT * FROM job_items")] == items
    assert set(upgraded) >= _ADDED
    assert upgraded == {**dict.fromkeys(_ADDED), **job}

    before = _dump(path)
    await SqlJobStore(path).get(1)
    assert _dump(path) == before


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


async def test_a_run_round_trips_with_its_fields(tmp_path):
    store = SqlJobStore(tmp_path / "jobs.db")
    writes = {"maps": 0, "questions": 3, "rejected": 1, "reviews": 0}
    run = await store.add(
        Job("run", "os", None, created_at="t1", flow="write", topic_id=5, agent="claude")
    )
    got = await store.get(run.id)
    assert (got.kind, got.flow, got.topic_id, got.agent) == ("run", "write", 5, "claude")
    assert (got.gate_writes, got.isolation) == (None, None)
    run.start("t2")
    run.finish_run("t3", RunOutcome("failed", "why", writes, "outside_scope"))
    await store.save(run)
    got = await store.get(run.id)
    assert (got.state, got.error, got.finished_at) == ("failed", "why", "t3")
    assert (got.gate_writes, got.isolation) == (writes, "outside_scope")


@pytest.mark.parametrize("added", [(), ("model",)], ids=["none", "one already added"])
async def test_a_jobs_db_from_before_the_choice_keeps_its_runs(tmp_path, added):
    path = tmp_path / "jobs.db"
    with sqlite3.connect(path) as c:
        c.execute(
            "CREATE TABLE jobs (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, subject TEXT NOT NULL,"
            " sources JSON, state TEXT NOT NULL, created_at TEXT NOT NULL, started_at TEXT,"
            " finished_at TEXT, retry_of INTEGER, error TEXT, reason TEXT,"
            " unavailable_sources JSON, cache_warnings JSON, flow TEXT, topic_id INTEGER,"
            " agent TEXT, gate_writes JSON, isolation TEXT, params JSON)"
        )
        for column in added:
            c.execute(f"ALTER TABLE jobs ADD COLUMN {column} TEXT")
        c.execute(
            "INSERT INTO jobs (kind, subject, state, created_at, flow, agent)"
            " VALUES ('run', 'os', 'succeeded', 't', 'map', 'claude')"
        )
        c.execute("PRAGMA user_version = 5")

    store = SqlJobStore(path)
    [old] = await store.recent()
    assert (old.agent, old.model, old.model_label, old.effort) == ("claude", None, None, None)
    with sqlite3.connect(path) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    chosen = dict(zip(_CHOICE, ("opus", "Opus", "high"), strict=True))
    run = await store.add(Job("run", "os", None, created_at="t", flow="map", **chosen))
    got = await store.get(run.id)
    assert {name: getattr(got, name) for name in _CHOICE} == chosen


async def test_since_gives_the_jobs_from_that_time_on_newest_first(tmp_path):
    store = SqlJobStore(tmp_path / "jobs.db")
    early, late, later = ("2026-12-01T10:00:00+00:00", "2026-12-02T10:00:00+00:00", "2026-12-03")
    for created in (early, late, later):
        await store.add(Job("index", "os", None, created_at=created))
    assert [j.created_at for j in await store.since(late)] == [later, late]


async def _ended(store, finished_at, state="succeeded", kind="index", sources=None, **fields):
    job = Job(kind, "os", sources, state=state, created_at="t", finished_at=finished_at, **fields)
    return (await store.add(job)).id


async def _newer(store, count: int) -> list[int]:
    """Newer jobs of another subject, which push the older ones past the limit."""
    jobs = [Job("index", "db", None, state="succeeded", created_at="t", finished_at="t9")]
    return [(await store.add(replace(jobs[0]))).id for _ in range(count)]


async def _listed(store, limit: int = 2) -> list[int]:
    return [j.id for j in await store.listed(limit)]


async def test_the_list_keeps_unfinished_and_last_ended_jobs_beyond_the_limit(tmp_path):
    store = SqlJobStore(tmp_path / "jobs.db")
    imported = await _ended(store, "t1", kind="import")
    await _ended(store, "t1", kind="run", flow="write")
    written = await _ended(store, "t2", "interrupted", kind="run", flow="write")
    graded = await _ended(store, "t1", "failed", kind="run", flow="grade")
    queued = (await store.add(Job("index", "os", None, created_at="t"))).id
    working = (await store.add(Job("run", "os", None, "running", "t", flow="map"))).id
    stopping = (await store.add(Job("run", "os", None, "cancelling", "t", flow="map"))).id
    newer = await _newer(store, 3)

    expected = [*newer[:0:-1], stopping, working, queued, graded, written, imported]
    assert await _listed(store) == expected


async def test_the_newest_ended_job_is_the_one_that_finished_last(tmp_path):
    store = SqlJobStore(tmp_path / "jobs.db")
    waited = await _ended(store, "t3", "failed", kind="run", flow="write")
    await _ended(store, "t1")
    await _ended(store, "t2", "failed", kind="run", flow="write")
    newer = await _newer(store, 2)

    listed = await _listed(store)
    assert listed == [newer[1], newer[0], 2, waited], "one reading, and the run that ended last"


async def test_a_cancelled_run_never_replaces_one_that_failed(tmp_path):
    store = SqlJobStore(tmp_path / "jobs.db")
    failed = await _ended(store, "t1", "failed", kind="run", flow="write")
    await _ended(store, "t2", "cancelled", kind="run", flow="write")
    newer = await _newer(store, 2)

    assert await _listed(store) == [newer[1], newer[0], failed]


async def test_the_list_keeps_the_newest_reading_of_each_set_of_sources(tmp_path):
    store = SqlJobStore(tmp_path / "jobs.db")
    a = await _ended(store, "t1", "failed", sources=["a"])
    b = await _ended(store, "t2", sources=["b"])
    everything = await _ended(store, "t3")
    newer = await _newer(store, 2)

    assert await _listed(store) == [newer[1], newer[0], everything, b, a]


async def test_a_failed_write_leaves_no_names_in_the_log(tmp_path, caplog):
    store = SqlJobStore(tmp_path / "jobs.db")
    job = await store.add(Job("index", "os", None, created_at="t"))
    with sqlite3.connect(tmp_path / "jobs.db") as c:
        c.execute(
            "CREATE TRIGGER refuse BEFORE INSERT ON job_items"
            " BEGIN SELECT RAISE(ABORT, 'refused'); END"
        )
    secret = FileOutcome(
        source="CANARY-SOURCE",
        relative_path="CANARY-PATH.pdf",
        status="indexed",
        pages=1,
        chunks=2,
        error=None,
    )
    try:
        await store.add_items(job.id, [secret], "t")
    except Exception:
        logging.getLogger("test").exception("could not record")

    assert "refused" in caplog.text
    assert "CANARY" not in caplog.text


async def test_file_counts_count_read_and_failed_only(tmp_path):
    store = SqlJobStore(tmp_path / "jobs.db")
    job = await store.add(Job("index", "os", None, created_at="t"))
    empty = await store.add(Job("index", "os", None, created_at="t"))
    statuses = ("indexed", "indexed", "unchanged", "skipped", "missing", "failed")
    for number, status in enumerate(statuses):
        item = outcome(f"{number}.pdf").model_copy(update={"status": status})
        await store.add_items(job.id, [item], "t")

    assert await store.file_counts([job.id, empty.id]) == {job.id: (2, 1)}
    assert await store.file_counts([]) == {}


async def test_a_file_cause_is_read_without_paths_and_a_folders_keeps_its_own(tmp_path):
    store = SqlJobStore(tmp_path / "jobs.db")
    job = await store.add(Job("index", "os", None, created_at="t1"))
    moved = "the folder now leads to /srv/course — link that folder itself instead"
    for path, error in (("a.pdf", "parser failed: /srv/staging/a.pdf"), (".", moved)):
        failed = outcome(path).model_copy(update={"status": "failed", "error": error})
        await store.add_items(job.id, [failed], "t")
    file, folder = [o.error for o in await store.items(job.id)]
    assert file.startswith("an earlier version")
    assert folder == moved


@pytest.mark.parametrize(
    "make", [lambda p: SqlJobStore(p / "jobs.db"), lambda _: InMemoryJobStore()]
)
async def test_backups_never_fill_the_newest_jobs(tmp_path, make):
    store = make(tmp_path)

    async def add(kind, subject, state="succeeded"):
        job = await store.add(Job(kind, subject, None, created_at="t"))
        job.state, job.finished_at = state, None if state == "queued" else "t"
        await store.save(job)
        return job.id

    # one subject: only their place among the newest can keep the older ones listed
    others = [await add("index", "os") for _ in range(50)]
    waiting = await add("backup", "os", "queued")
    backups = [await add("backup", f"b{i}") for i in range(60)]

    assert [j.id for j in await store.listed(50)] == others[::-1]
    assert [j.id for j in await store.backups(50)] == [*backups[:9:-1], waiting]
