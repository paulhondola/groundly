"""`materials` rows written by hand, each with its outcomes."""

from itertools import count

from groundly_server.infra.subject_db import (
    SubjectDatabase,
    index_outcomes_table,
    indexes_table,
    materials_table,
)
from groundly_server.modules.grounding.adapters import SqlCitationStore
from groundly_server.modules.grounding.domain import Found
from sqlalchemy import Connection, delete, insert, select, update

# A time for each outcome written after the first, so that no two writes of a test share one.
_times = count(1)


def insert_material(
    conn: Connection,
    path: str,
    sha="s1",
    available=True,
    status="indexed",
    index="default",
    source="course",
) -> None:
    """A course without an index records `index`, as its first scan does."""
    if conn.scalar(select(indexes_table.c.name).limit(1)) is None:
        record_index(conn, index)
    row = {"source": source, "relative_path": path, "sha256": sha, "available": available}
    conn.execute(insert(materials_table).values(**row, size=1, mtime_ns=1))
    if status is not None:
        insert_outcome(conn, path, index, sha, status, source=source)


def insert_outcome(
    conn: Connection,
    path: str,
    index: str,
    sha="s1",
    status="indexed",
    indexed_at="t",
    source="course",
) -> None:
    material_id = conn.scalar(
        select(materials_table.c.id).where(
            materials_table.c.source == source, materials_table.c.relative_path == path
        )
    )
    conn.execute(
        insert(index_outcomes_table).values(
            material_id=material_id,
            representation=index,
            sha256=sha,
            status=status,
            chunks=1,
            error=None if status == "indexed" else "broken",
            indexed_at=indexed_at,
        )
    )


def record_index(conn: Connection, name: str, active=False) -> None:
    """Replaces whatever index the course has, with that index's outcomes."""
    old = list(conn.scalars(select(indexes_table.c.name).where(indexes_table.c.name != name)))
    conn.execute(delete(index_outcomes_table).where(index_outcomes_table.c.representation.in_(old)))
    conn.execute(delete(indexes_table))
    conn.execute(insert(indexes_table).values(name=name, title=name, created_at="t", active=active))


def use_by_line(conn: Connection) -> None:
    """The course's index becomes `by-line`: it holds every file indexed, and `default` beside it,
    which nothing may read, failed every one."""
    conn.execute(delete(indexes_table))
    record_index(conn, "by-line")
    rows = conn.execute(select(materials_table.c.relative_path, materials_table.c.sha256)).all()
    conn.execute(delete(index_outcomes_table))
    for path, sha in rows:
        insert_outcome(conn, path, "by-line", sha)
        insert_outcome(conn, path, "default", sha, "failed")


def replace_by_line(conn: Connection) -> None:
    """`by-line` is gone and `default` is recorded in its place, holding the same files."""
    record_index(conn, "default")
    conn.execute(delete(index_outcomes_table))
    rows = conn.execute(select(materials_table.c.relative_path, materials_table.c.sha256)).all()
    for path, sha in rows:
        insert_outcome(conn, path, "default", sha)


def change_material(conn: Connection, path: str, index="default", **values) -> None:
    """As a re-index does it: a new revision takes the outcome with it, so the file reads as
    indexed at that revision unless `status` says otherwise, and an outcome that changes is
    written at a new time."""
    of_path = materials_table.c.relative_path == path
    file = {k: v for k, v in values.items() if k in ("sha256", "available")}
    outcome = {k: v for k, v in values.items() if k in ("sha256", "status", "indexed_at")}
    assert file.keys() | outcome.keys() == values.keys(), values
    if file:
        conn.execute(update(materials_table).where(of_path).values(file))
    if outcome:
        outcome.setdefault("indexed_at", f"t{next(_times)}")
        ids = select(materials_table.c.id).where(of_path)
        conn.execute(
            update(index_outcomes_table)
            .where(
                index_outcomes_table.c.material_id.in_(ids),
                index_outcomes_table.c.representation == index,
            )
            .values(outcome)
        )


async def confirm(database: SubjectDatabase, found: dict[str, tuple[int, str | None]]) -> None:
    """What a lookup stores when it finds each citation of `found`, by key, on that page under
    that handle."""
    store = SqlCitationStore(database)
    for file in await store.files("os", "default"):
        answers = [
            Found(w.key, True, *found[w.key])
            for w in await store.wanted("os", "default", file, 0, 500)
            if w.key in found
        ]
        await store.store("os", "default", file, answers)
