"""Materials in subject.db: what the scan knows in `materials`, what the index did with it in
`index_outcomes`. A material reads with its outcome only while that is at its present revision."""

from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path

from groundly_contracts.rag import DEFAULT_INDEX
from sqlalchemy import Connection, Row, delete, select
from sqlalchemy.dialects.sqlite import insert

from groundly_server.infra.db import run_unit_of_work
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    activate,
    course_index,
    index_name,
    index_outcomes_table,
    indexes_table,
    materials_table,
    outcome_of,
)
from groundly_server.modules.subjects.domain import CourseFiles, CourseIndex, Material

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

    async def course(self, subject: str) -> CourseFiles:
        if not self._database.exists(subject):
            return CourseFiles(DEFAULT_INDEX, [])
        engine = self._database.engine(subject)

        def work(_check) -> CourseFiles:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN")  # the name and the files come from one snapshot
                index = index_name(conn)
                return CourseFiles(index, _read(conn, index))

        return await run_unit_of_work(work)

    async def course_index(self, subject: str) -> CourseIndex | None:
        if not self._database.exists(subject):
            return None
        engine = self._database.engine(subject)

        def work(_check) -> CourseIndex | None:
            with engine.connect() as conn:
                return course_index(conn)

        return await run_unit_of_work(work)

    async def indexes(self, subject: str) -> list[tuple[CourseIndex, list[Material]]]:
        if not self._database.exists(subject):
            return []
        engine = self._database.engine(subject)
        columns = indexes_table.c

        def work(_check) -> list[tuple[CourseIndex, list[Material]]]:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN")  # the indexes and their files come from one snapshot
                rows = conn.execute(
                    select(columns.name, columns.title, columns.active).order_by(
                        columns.active.desc(), columns.name
                    )
                ).all()
                return [(CourseIndex(r.name, r.title, r.active), _read(conn, r.name)) for r in rows]

        return await run_unit_of_work(work)

    async def materials(self, subject: str, index: str) -> list[Material]:
        if not self._database.exists(subject):
            return []
        engine = self._database.engine(subject)

        def work(_check) -> list[Material]:
            with engine.connect() as conn:
                return _read(conn, index)

        return await run_unit_of_work(work)

    async def save(self, subject: str, index: str, materials: list[Material]) -> None:
        """A material without a status keeps whatever outcome is stored for it."""
        engine = self._database.engine(subject)

        def work(check) -> None:
            with engine.begin() as conn:
                for m in materials:
                    _upsert(conn, index, m)
                activate(conn, index)
                check()

        await run_unit_of_work(work)

    async def record_import(
        self, subject: str, index: str, title: str, materials: list[Material]
    ) -> None:
        engine = self._database.engine(subject)

        def work(check) -> None:
            with engine.begin() as conn:
                for m in materials:
                    _upsert(conn, index, m)
                _record(conn, index, title)
                activate(conn, index)
                check()

        await run_unit_of_work(work)

    async def record_scan(
        self,
        subject: str,
        index: str,
        title: str,
        materials: list[Material],
        held: Collection[tuple[str, str, str]],
    ) -> None:
        """One transaction: write the materials, delete every indexed outcome of `index`, of any
        source, whose file it does not hold at the outcome's own revision, and record `index` if
        the scan found a file."""
        engine = self._database.engine(subject)
        kept = set(held)
        found = any(m.available for m in materials)

        def work(check) -> None:
            with engine.begin() as conn:
                for m in materials:
                    _upsert(conn, index, m)
                _drop_lost(conn, index, kept)
                if found:
                    _record(conn, index, title)
                check()

        await run_unit_of_work(work)


def _read(conn: Connection, index: str) -> list[Material]:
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
        .select_from(materials_table.outerjoin(index_outcomes_table, outcome_of(index)))
        .order_by(_materials.source, _materials.relative_path)
    )
    return [_material(row) for row in conn.execute(query)]


def _record(conn: Connection, index: str, title: str) -> None:
    """While no index is active, `index` takes the place of any other, with its outcomes."""
    columns = indexes_table.c
    if conn.scalar(select(columns.name).where(columns.active)) is None:
        others = list(conn.scalars(select(columns.name).where(columns.name != index)))
        conn.execute(delete(index_outcomes_table).where(_outcomes.representation.in_(others)))
        conn.execute(delete(indexes_table).where(columns.name.in_(others)))
    conn.execute(
        insert(indexes_table)
        .values(name=index, title=title, created_at=datetime.now(UTC).isoformat(), active=False)
        .on_conflict_do_nothing(index_elements=["name"])
    )


def _upsert(conn: Connection, index: str, m: Material) -> None:
    file = {
        "sha256": m.sha256,
        "size": m.size,
        "mtime_ns": m.mtime_ns,
        "available": m.available,
    }
    material_id = conn.execute(
        insert(materials_table)
        .values(source=m.source, relative_path=m.relative_path, **file)
        .on_conflict_do_update(index_elements=["source", "relative_path"], set_=file)
        .returning(_materials.id)
    ).scalar_one()
    if m.status is None:
        return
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
        .values(material_id=material_id, representation=index, **outcome)
        .on_conflict_do_update(index_elements=["material_id", "representation"], set_=outcome)
    )


def _drop_lost(conn: Connection, index: str, held: set[tuple[str, str, str]]) -> None:
    query = (
        select(_materials.id, _materials.source, _materials.relative_path, _outcomes.sha256)
        .select_from(materials_table.join(index_outcomes_table, outcome_of(index)))
        .where(_outcomes.status == "indexed")
    )
    lost = [
        material_id
        for material_id, source, path, sha256 in conn.execute(query)
        if (source, path, sha256) not in held
    ]
    for material_id in lost:
        conn.execute(
            delete(index_outcomes_table).where(
                _outcomes.material_id == material_id, _outcomes.representation == index
            )
        )
