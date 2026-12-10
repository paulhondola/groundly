"""subject.db through SQLAlchemy imperative mapping of the plain domain dataclasses."""

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import (
    CheckConstraint,
    Column,
    Engine,
    Integer,
    MetaData,
    Table,
    Text,
    select,
    text,
)
from sqlalchemy.orm import Session, registry

from groundly_server.infra.db import run_unit_of_work, sqlite_engine
from groundly_server.modules.subjects.domain import Material, StoreTooNew

SCHEMA_VERSION = 2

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
    Column("relative_path", Text, nullable=False, unique=True),
    Column("sha256", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("pages", Integer),
    Column("chunks", Integer, nullable=False),
    Column("error", Text),
    Column("indexed_at", Text, nullable=False),
    Column("source_path", Text),
    CheckConstraint("status IN ('indexed','failed','skipped')", name="material_status"),
)
registry().map_imperatively(Material, materials_table)


class SqlSubjectStore:
    def __init__(self, home: Path) -> None:
        self._home = home
        self._engines: dict[str, Engine] = {}

    def _path(self, subject: str) -> Path:
        return self._home / "subjects" / subject / "subject.db"

    def exists(self, subject: str) -> bool:
        return self._path(subject).is_file()

    def _engine(self, subject: str) -> Engine:
        engine = self._engines.get(subject)
        if engine is not None:
            return engine
        path = self._path(subject)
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
            elif version == 1:
                conn.execute(text("ALTER TABLE materials ADD COLUMN source_path TEXT"))
            if version < SCHEMA_VERSION:
                conn.execute(text(f"PRAGMA user_version = {SCHEMA_VERSION}"))
        self._engines[subject] = engine
        return engine

    async def sources(self, subject: str) -> dict[str, str | None]:
        if not self.exists(subject):
            return {}
        engine = self._engine(subject)

        def work(_check) -> dict[str, str | None]:
            with engine.connect() as conn:
                rows = conn.execute(
                    select(materials_table.c.relative_path, materials_table.c.source_path)
                )
                return {rel: source for rel, source in rows}

        return await run_unit_of_work(work)

    async def save_materials(self, subject: str, materials: list[Material]) -> None:
        engine = self._engine(subject)

        def work(check) -> None:
            with Session(engine, expire_on_commit=False) as session:
                for m in materials:
                    row = session.scalars(
                        select(Material).where(materials_table.c.relative_path == m.relative_path)
                    ).one_or_none()
                    if row is None:
                        session.add(m)
                        continue
                    for field in (
                        "sha256",
                        "status",
                        "pages",
                        "chunks",
                        "error",
                        "indexed_at",
                        "source_path",
                    ):
                        setattr(row, field, getattr(m, field))
                check()
                session.commit()

        await run_unit_of_work(work)
