"""jobs.db through SQLAlchemy imperative mapping of the plain Job dataclass."""

from collections.abc import Sequence
from pathlib import Path

from groundly_contracts.api import CacheStats, FileOutcome
from groundly_contracts.paths import UNSHOWN_CAUSE, without_path
from sqlalchemy import (
    JSON,
    Column,
    Engine,
    ForeignKey,
    Integer,
    MetaData,
    Table,
    Text,
    func,
    insert,
    or_,
    select,
    text,
)
from sqlalchemy.orm import Session, registry

from groundly_server.infra.db import run_unit_of_work, sqlite_engine
from groundly_server.modules.jobs.domain import FINISHED, Job
from groundly_server.modules.subjects import StoreTooNew

# 2: jobs.unavailable_sources, added in place.
# 3: jobs.cache_warnings, job_items.cache_stats, job_items.cache_warnings, added in place.
# 4: jobs.params, or a run's jobs.flow, topic_id, agent, gate_writes and isolation: two builds
#    used this number for different columns.
# 5: whichever of those a version 4 file lacks, added in place.
# 6: jobs.model, model_label and effort, a run's choice, added in place.
SCHEMA_VERSION = 6

metadata = MetaData()
jobs_table = Table(
    "jobs",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("kind", Text, nullable=False),
    Column("subject", Text, nullable=False),
    Column("sources", JSON(none_as_null=True)),
    Column("state", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    Column("started_at", Text),
    Column("finished_at", Text),
    Column("retry_of", Integer),
    Column("error", Text),
    Column("reason", Text),
    Column("unavailable_sources", JSON(none_as_null=True)),
    Column("cache_warnings", JSON(none_as_null=True)),
    Column("flow", Text),
    Column("topic_id", Integer),
    Column("agent", Text),
    Column("model", Text),
    Column("model_label", Text),
    Column("effort", Text),
    Column("gate_writes", JSON(none_as_null=True)),
    Column("isolation", Text),
    Column("params", JSON(none_as_null=True)),
)
items_table = Table(
    "job_items",
    metadata,
    Column("job_id", Integer, ForeignKey("jobs.id"), primary_key=True),
    Column("seq", Integer, primary_key=True),
    Column("source", Text, nullable=False),
    Column("relative_path", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("pages", Integer),
    Column("chunks", Integer, nullable=False),
    Column("error", Text),
    Column("at", Text, nullable=False),
    Column("cache_stats", JSON(none_as_null=True)),
    Column("cache_warnings", JSON(none_as_null=True)),
)
registry().map_imperatively(Job, jobs_table)


def _columns(conn, table: str = "jobs") -> set[str]:
    return {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}


class SqlJobStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._engine_: Engine | None = None

    def _engine(self) -> Engine:
        if self._engine_ is not None:
            return self._engine_
        # a failed write's error must hold no file or folder name
        engine = sqlite_engine(self._path, hide_parameters=True)
        with engine.begin() as conn:
            version = conn.execute(text("PRAGMA user_version")).scalar() or 0
            if version > SCHEMA_VERSION:
                raise StoreTooNew(self._path.name, version)
            if version == 0:
                metadata.create_all(conn)
            else:
                if version < 2 and "unavailable_sources" not in _columns(conn, "jobs"):
                    # DDL commits on its own: a crash before user_version leaves the column added
                    conn.execute(text("ALTER TABLE jobs ADD COLUMN unavailable_sources JSON"))
                if version < 3:
                    if "cache_warnings" not in _columns(conn, "jobs"):
                        conn.execute(text("ALTER TABLE jobs ADD COLUMN cache_warnings JSON"))
                    item_cols = _columns(conn, "job_items")
                    if not item_cols:
                        items_table.create(conn)
                    else:
                        if "cache_stats" not in item_cols:
                            conn.execute(text("ALTER TABLE job_items ADD COLUMN cache_stats JSON"))
                        if "cache_warnings" not in item_cols:
                            conn.execute(
                                text("ALTER TABLE job_items ADD COLUMN cache_warnings JSON")
                            )
                if version < 6:
                    present = _columns(conn, "jobs")
                    for column, kind in (
                        ("params", "JSON"),
                        ("flow", "TEXT"),
                        ("topic_id", "INTEGER"),
                        ("agent", "TEXT"),
                        ("gate_writes", "JSON"),
                        ("isolation", "TEXT"),
                        ("model", "TEXT"),
                        ("model_label", "TEXT"),
                        ("effort", "TEXT"),
                    ):
                        if column not in present:
                            conn.execute(text(f"ALTER TABLE jobs ADD COLUMN {column} {kind}"))
            if version < SCHEMA_VERSION:
                conn.execute(text(f"PRAGMA user_version = {SCHEMA_VERSION}"))
        self._engine_ = engine
        return engine

    async def add(self, job: Job) -> Job:
        engine = self._engine()

        def work(check) -> Job:
            with Session(engine, expire_on_commit=False) as session:
                session.add(job)
                session.flush()
                check()
                session.commit()
                return job

        return await run_unit_of_work(work)

    async def save(self, job: Job) -> None:
        engine = self._engine()

        def work(check) -> None:
            with Session(engine, expire_on_commit=False) as session:
                session.merge(job)
                check()
                session.commit()

        await run_unit_of_work(work)

    async def get(self, job_id: int) -> Job | None:
        engine = self._engine()

        def work(_check) -> Job | None:
            with Session(engine, expire_on_commit=False) as session:
                return session.get(Job, job_id)

        return await run_unit_of_work(work)

    async def recent(self, limit: int = 50) -> list[Job]:
        return await self._select(select(Job).order_by(jobs_table.c.id.desc()).limit(limit))

    async def listed(self, limit: int) -> list[Job]:
        c = jobs_table.c
        ended = (
            select(
                c.id,
                func.row_number()
                .over(
                    # only an index job has sources, stored sorted; null is a group of its own
                    partition_by=(c.subject, c.kind, c.flow, c.sources),
                    order_by=(c.finished_at.desc(), c.id.desc()),
                )
                .label("place"),
            )
            .where(c.state.in_(("succeeded", "failed", "interrupted")), c.kind != "backup")
            .subquery()
        )
        newest = select(c.id).where(c.kind != "backup").order_by(c.id.desc()).limit(limit)
        return await self._select(
            select(Job)
            .where(
                c.kind != "backup",
                or_(
                    c.id.in_(newest),
                    c.state.not_in(FINISHED),
                    c.id.in_(select(ended.c.id).where(ended.c.place == 1)),
                ),
            )
            .order_by(c.id.desc())
        )

    async def backups(self, limit: int) -> list[Job]:
        c = jobs_table.c
        newest = select(c.id).where(c.kind == "backup").order_by(c.id.desc()).limit(limit)
        return await self._select(
            select(Job)
            .where(c.kind == "backup", or_(c.id.in_(newest), c.state.not_in(FINISHED)))
            .order_by(c.id.desc())
        )

    async def file_counts(self, job_ids: Sequence[int]) -> dict[int, tuple[int, int]]:
        engine = self._engine()
        c = items_table.c
        query = (
            select(
                c.job_id,
                func.count().filter(c.status == "indexed"),
                func.count().filter(c.status == "failed"),
            )
            .where(c.job_id.in_(job_ids))
            .group_by(c.job_id)
        )

        def work(_check) -> dict[int, tuple[int, int]]:
            with engine.connect() as conn:
                return {job_id: (read, failed) for job_id, read, failed in conn.execute(query)}

        return await run_unit_of_work(work)

    async def since(self, created_at: str) -> list[Job]:
        return await self._select(
            select(Job)
            .where(jobs_table.c.created_at >= created_at)
            .order_by(jobs_table.c.id.desc())
        )

    async def unfinished(self) -> list[Job]:
        return await self._select(
            select(Job).where(jobs_table.c.state.not_in(FINISHED)).order_by(jobs_table.c.id)
        )

    async def _select(self, query) -> list[Job]:
        engine = self._engine()

        def work(_check) -> list[Job]:
            with Session(engine, expire_on_commit=False) as session:
                return list(session.scalars(query))

        return await run_unit_of_work(work)

    async def add_items(self, job_id: int, outcomes: Sequence[FileOutcome], at: str) -> None:
        if not outcomes:
            return
        engine = self._engine()

        def work(check) -> None:
            with engine.begin() as conn:
                seq = conn.execute(
                    select(items_table.c.seq)
                    .where(items_table.c.job_id == job_id)
                    .order_by(items_table.c.seq.desc())
                    .limit(1)
                ).scalar()
                conn.execute(
                    insert(items_table),
                    [
                        {
                            "job_id": job_id,
                            "seq": number,
                            "source": outcome.source,
                            "relative_path": outcome.relative_path,
                            "status": outcome.status,
                            "pages": outcome.pages,
                            "chunks": outcome.chunks,
                            "error": outcome.error,
                            "at": at,
                            "cache_stats": outcome.cache.model_dump(),
                            "cache_warnings": list(outcome.cache_warnings),
                        }
                        for number, outcome in enumerate(outcomes, (seq or 0) + 1)
                    ],
                )
                check()

        await run_unit_of_work(work)

    async def items(self, job_id: int) -> list[FileOutcome]:
        engine = self._engine()

        def work(_check) -> list[FileOutcome]:
            with engine.connect() as conn:
                rows = conn.execute(
                    select(items_table).where(items_table.c.job_id == job_id).order_by("seq")
                )
                return [
                    FileOutcome(
                        source=r.source,
                        relative_path=r.relative_path,
                        status=r.status,
                        pages=r.pages,
                        chunks=r.chunks,
                        # An earlier version's row can hold a path. "." is a source folder,
                        # whose cause names where it now leads.
                        error=r.error
                        if r.relative_path == "."
                        else without_path(r.error, UNSHOWN_CAUSE),
                        cache=CacheStats()
                        if r.cache_stats is None
                        else CacheStats.model_validate(r.cache_stats),
                        cache_warnings=[] if r.cache_warnings is None else r.cache_warnings,
                    )
                    for r in rows
                ]

        return await run_unit_of_work(work)
