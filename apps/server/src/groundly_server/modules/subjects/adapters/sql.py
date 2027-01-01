"""Materials in subject.db: what the scan knows in `materials`, what the index did with it in
`index_outcomes`. A material reads with its outcome only while that is at its present revision."""

import errno
import os
import sqlite3
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path

from groundly_contracts.rag import DEFAULT_INDEX
from sqlalchemy import Connection, Row, delete, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import OperationalError

from groundly_server.infra.db import run_unit_of_work
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    activate,
    clear_index,
    course_index,
    index_lost,
    index_outcomes_table,
    indexes_table,
    materials_table,
    outcome_of,
)
from groundly_server.modules.subjects.domain import (
    CourseFiles,
    CourseIndex,
    IndexChanged,
    IndexIsActive,
    IndexNotFound,
    Material,
    NothingSearchable,
)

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
        try:
            engine = self._database.engine(subject)

            def work(_check) -> CourseFiles:
                with engine.begin() as conn:
                    conn.exec_driver_sql("BEGIN")  # the name and the files come from one snapshot
                    found = course_index(conn)
                    index = DEFAULT_INDEX if found is None else found.name
                    return CourseFiles(index, _read(conn, index), recorded=found is not None)

            return await run_unit_of_work(work)
        except OperationalError as error:
            code = getattr(error.orig, "sqlite_errorcode", 0)
            if code & 0xFF not in (sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_READONLY):
                raise
            # Asked of the file system, never by opening the file: closing a second handle
            # drops SQLite's locks. Neither error names the path.
            if (code & 0xFF) == sqlite3.SQLITE_READONLY or not os.access(
                self._database._path(subject), os.R_OK
            ):
                raise PermissionError(errno.EACCES, os.strerror(errno.EACCES)) from None
            raise OSError("subject.db cannot be opened") from None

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

    async def records(self, subject: str, index: str) -> bool:
        if not self._database.exists(subject):
            return False
        engine = self._database.engine(subject)
        columns = indexes_table.c

        def work(_check) -> bool:
            with engine.connect() as conn:
                return conn.scalar(select(columns.name).where(columns.name == index)) is not None

        return await run_unit_of_work(work)

    async def reread(self, subject: str, course: CourseFiles) -> list[Material]:
        if not self._database.exists(subject):
            if course.recorded:
                raise IndexChanged(subject)
            return []
        engine = self._database.engine(subject)
        columns = indexes_table.c
        had_outcome = any(m.status is not None or m.changed for m in course.materials)

        def work(_check) -> list[Material]:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN")
                if course.recorded:
                    present = conn.scalar(select(columns.name).where(columns.name == course.index))
                    if present is None:
                        raise IndexChanged(subject)
                if had_outcome and index_lost(conn, course.index):
                    raise IndexChanged(subject)
                return _read(conn, course.index)

        return await run_unit_of_work(work)

    async def switch(self, subject: str, index: str) -> tuple[CourseIndex, list[Material]]:
        if not self._database.exists(subject):
            raise IndexNotFound(subject, index, [])
        engine = self._database.engine(subject)
        columns = indexes_table.c

        def work(check) -> tuple[CourseIndex, list[Material]]:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                row = _index_row(conn, subject, index)
                materials = _read(conn, index)
                if not any(m.searchable for m in materials):
                    raise NothingSearchable(subject, index)
                if not row.active:
                    conn.execute(update(indexes_table).where(columns.active).values(active=False))
                    conn.execute(
                        update(indexes_table).where(columns.name == index).values(active=True)
                    )
                check()
                return CourseIndex(row.name, row.title, True), materials

        return await run_unit_of_work(work)

    async def begin_delete(self, subject: str, index: str) -> None:
        if not self._database.exists(subject):
            raise IndexNotFound(subject, index, [])
        engine = self._database.engine(subject)

        def work(check) -> None:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                row = _index_row(conn, subject, index)
                if row.active:
                    raise IndexIsActive(row.title)
                clear_index(conn, index)
                check()

        await run_unit_of_work(work)

    async def finish_delete(self, subject: str, index: str) -> None:
        if not self._database.exists(subject):
            return
        engine = self._database.engine(subject)
        columns = indexes_table.c

        def work(check) -> None:
            with engine.begin() as conn:
                conn.execute(delete(indexes_table).where(columns.name == index, ~columns.active))
                check()

        await run_unit_of_work(work)

    async def drop_removed(self, subject: str, removed: Collection[tuple[str, str]]) -> None:
        items = list(removed)
        if not items or not self._database.exists(subject):
            return
        engine = self._database.engine(subject)

        def work(check) -> None:
            with engine.begin() as conn:
                for source, path in items:
                    material_id = conn.scalar(
                        select(_materials.id).where(
                            _materials.source == source,
                            _materials.relative_path == path,
                        )
                    )
                    if material_id is not None:
                        conn.execute(
                            delete(index_outcomes_table).where(
                                _outcomes.material_id == material_id,
                                _outcomes.status == "indexed",
                            )
                        )
                check()

        await run_unit_of_work(work)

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


def _index_row(conn: Connection, subject: str, index: str) -> Row:
    columns = indexes_table.c
    rows = conn.execute(
        select(columns.name, columns.title, columns.active).order_by(columns.name)
    ).all()
    for row in rows:
        if row.name == index:
            return row
    raise IndexNotFound(subject, index, [row.name for row in rows])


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
