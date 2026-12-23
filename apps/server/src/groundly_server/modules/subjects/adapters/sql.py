"""Materials in subject.db through SQLAlchemy imperative mapping of the plain domain
dataclass."""

from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.orm import Session, registry

from groundly_server.infra.db import run_unit_of_work
from groundly_server.infra.subject_db import SubjectDatabase, materials_table
from groundly_server.modules.subjects.domain import Material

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
    def __init__(self, database: SubjectDatabase) -> None:
        self._database = database

    def at(self, home: Path) -> "SqlSubjectStore":
        return SqlSubjectStore(SubjectDatabase(home))

    async def materials(self, subject: str) -> list[Material]:
        if not self._database.exists(subject):
            return []
        engine = self._database.engine(subject)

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
        engine = self._database.engine(subject)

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
        if not keys or not self._database.exists(subject):
            return
        engine = self._database.engine(subject)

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
