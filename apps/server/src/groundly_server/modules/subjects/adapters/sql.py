"""Materials in subject.db: what the scan knows in `materials`, what the index did with it in
`index_outcomes`. A material reads with its outcome only while that is at its present revision."""

from pathlib import Path

from sqlalchemy import Row, select, update
from sqlalchemy.dialects.sqlite import insert

from groundly_server.infra.db import run_unit_of_work
from groundly_server.infra.subject_db import (
    OUTCOME,
    REPRESENTATION,
    SubjectDatabase,
    index_outcomes_table,
    materials_table,
)
from groundly_server.modules.subjects.domain import Material

_materials = materials_table.c
_outcomes = index_outcomes_table.c


def _material(row: Row) -> Material:
    current = row.outcome_sha256 == row.sha256
    return Material(
        row.source,
        row.relative_path,
        row.sha256,
        row.size,
        row.mtime_ns,
        row.status if current else None,
        row.available,
        row.pages if current else None,
        row.chunks if current else 0,
        row.error if current else None,
        row.indexed_at if current else None,
        row.id,
        changed=row.outcome_sha256 is not None and not current,
    )


class SqlSubjectStore:
    def __init__(self, database: SubjectDatabase) -> None:
        self._database = database

    def at(self, home: Path) -> "SqlSubjectStore":
        return SqlSubjectStore(SubjectDatabase(home))

    async def materials(self, subject: str) -> list[Material]:
        if not self._database.exists(subject):
            return []
        engine = self._database.engine(subject)
        query = (
            select(
                materials_table,
                _outcomes.sha256.label("outcome_sha256"),
                _outcomes.status,
                _outcomes.pages,
                _outcomes.chunks,
                _outcomes.error,
                _outcomes.indexed_at,
            )
            .select_from(materials_table.outerjoin(index_outcomes_table, OUTCOME))
            .order_by(_materials.source, _materials.relative_path)
        )

        def work(_check) -> list[Material]:
            with engine.connect() as conn:
                return [_material(row) for row in conn.execute(query)]

        return await run_unit_of_work(work)

    async def save(self, subject: str, materials: list[Material]) -> None:
        """A material without a status keeps whatever outcome is stored for it."""
        engine = self._database.engine(subject)

        def work(check) -> None:
            with engine.begin() as conn:
                for m in materials:
                    file = {
                        "sha256": m.sha256,
                        "size": m.size,
                        "mtime_ns": m.mtime_ns,
                        "available": m.available,
                    }
                    material_id = conn.execute(
                        insert(materials_table)
                        .values(source=m.source, relative_path=m.relative_path, **file)
                        .on_conflict_do_update(
                            index_elements=["source", "relative_path"], set_=file
                        )
                        .returning(_materials.id)
                    ).scalar_one()
                    if m.status is None:
                        continue
                    outcome = {
                        "sha256": m.sha256,
                        "status": m.status,
                        "pages": m.pages,
                        "chunks": m.chunks,
                        "error": m.error,
                        "indexed_at": m.indexed_at,
                    }
                    conn.execute(
                        insert(index_outcomes_table)
                        .values(material_id=material_id, representation=REPRESENTATION, **outcome)
                        .on_conflict_do_update(
                            index_elements=["material_id", "representation"], set_=outcome
                        )
                    )
                check()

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
