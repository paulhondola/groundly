"""subject.db through SQLAlchemy imperative mapping of the plain domain dataclasses."""

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Engine,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    select,
    text,
    update,
)
from sqlalchemy.orm import Session, registry

from groundly_server.infra.db import run_unit_of_work, sqlite_engine
from groundly_server.modules.subjects.domain import Material, StoreTooNew, SubjectNotFound

SCHEMA_VERSION = 1

metadata = MetaData()
subject_table = Table(
    "subject",
    metadata,
    Column("name", Text, primary_key=True),
    Column("created_at", Text, nullable=False),
)
materials_table = Table(
    "materials",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("source", Text, nullable=False),
    Column("relative_path", Text, nullable=False),
    Column("sha256", Text, nullable=False),
    Column("size", Integer, nullable=False),
    Column("mtime_ns", Integer, nullable=False),
    Column("status", Text, nullable=False),
    Column("available", Boolean, nullable=False),
    Column("pages", Integer),
    Column("chunks", Integer, nullable=False),
    Column("error", Text),
    Column("indexed_at", Text, nullable=False),
    UniqueConstraint("source", "relative_path"),
    CheckConstraint("status IN ('indexed','failed','skipped')", name="material_status"),
)
_OUTCOME_FIELDS = (
    "sha256",
    "size",
    "mtime_ns",
    "status",
    "available",
    "pages",
    "chunks",
    "error",
    "indexed_at",
)
registry().map_imperatively(Material, materials_table)


class SqlSubjectStore:
    def __init__(self, home: Path) -> None:
        self._home = home
        self._engines: dict[str, Engine] = {}

    def _path(self, subject: str) -> Path:
        return self._home / "subjects" / subject / "subject.db"

    def _engine(self, subject: str) -> Engine:
        """Refused once the subject's manifest is gone: a job that races a removal fails by name
        and never recreates the subject's folder."""
        if not (self._home / "subjects" / subject / "manifest.json").is_file():
            raise SubjectNotFound(subject)
        path = self._path(subject)
        engine = self._engines.get(subject)
        if engine is not None and path.is_file():  # a removed subject starts a fresh db
            return engine
        engine = sqlite_engine(path)
        with engine.begin() as conn:
            version = conn.execute(text("PRAGMA user_version")).scalar() or 0
            if version > SCHEMA_VERSION:
                raise StoreTooNew(path.name, version)
            if version == 0:
                metadata.create_all(conn)
                conn.execute(
                    subject_table.insert().values(
                        name=subject, created_at=datetime.now(UTC).isoformat()
                    )
                )
            if version < SCHEMA_VERSION:
                conn.execute(text(f"PRAGMA user_version = {SCHEMA_VERSION}"))
        self._engines[subject] = engine
        return engine

    async def materials(self, subject: str) -> list[Material]:
        if not self._path(subject).is_file():
            return []
        engine = self._engine(subject)

        def work(_check) -> list[Material]:
            with Session(engine, expire_on_commit=False) as session:
                return list(
                    session.scalars(
                        select(Material).order_by(
                            materials_table.c.source, materials_table.c.relative_path
                        )
                    )
                )

        return await run_unit_of_work(work)

    async def save(self, subject: str, materials: list[Material]) -> None:
        engine = self._engine(subject)

        def work(check) -> None:
            with Session(engine, expire_on_commit=False) as session:
                for m in materials:
                    row = session.scalars(
                        select(Material).where(
                            materials_table.c.source == m.source,
                            materials_table.c.relative_path == m.relative_path,
                        )
                    ).one_or_none()
                    if row is None:
                        session.add(m)
                        continue
                    for field in _OUTCOME_FIELDS:
                        setattr(row, field, getattr(m, field))
                check()
                session.commit()

        await run_unit_of_work(work)

    async def set_available(
        self, subject: str, keys: list[tuple[str, str]], available: bool
    ) -> None:
        if not keys or not self._path(subject).is_file():
            return
        engine = self._engine(subject)

        def work(check) -> None:
            with engine.begin() as conn:
                for source, path in keys:
                    conn.execute(
                        update(materials_table)
                        .where(
                            materials_table.c.source == source,
                            materials_table.c.relative_path == path,
                        )
                        .values(available=available)
                    )
                check()

        await run_unit_of_work(work)
