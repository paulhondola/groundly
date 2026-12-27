"""`materials` rows written by hand, each with its outcomes."""

from groundly_server.infra.subject_db import index_outcomes_table, indexes_table, materials_table
from sqlalchemy import Connection, delete, insert, select, update


def insert_material(
    conn: Connection, path: str, sha="s1", available=True, status="indexed", index="default"
) -> None:
    row = {"source": "course", "relative_path": path, "sha256": sha, "available": available}
    conn.execute(insert(materials_table).values(**row, size=1, mtime_ns=1))
    if status is not None:
        insert_outcome(conn, path, index, sha, status)


def insert_outcome(conn: Connection, path: str, index: str, sha="s1", status="indexed") -> None:
    material_id = conn.scalar(
        select(materials_table.c.id).where(materials_table.c.relative_path == path)
    )
    conn.execute(
        insert(index_outcomes_table).values(
            material_id=material_id,
            representation=index,
            sha256=sha,
            status=status,
            chunks=1,
            error=None if status == "indexed" else "broken",
            indexed_at="t",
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
    indexed at that revision unless `status` says otherwise."""
    of_path = materials_table.c.relative_path == path
    file = {k: v for k, v in values.items() if k in ("sha256", "available")}
    outcome = {k: v for k, v in values.items() if k in ("sha256", "status")}
    assert file.keys() | outcome.keys() == values.keys(), values
    if file:
        conn.execute(update(materials_table).where(of_path).values(file))
    if outcome:
        ids = select(materials_table.c.id).where(of_path)
        conn.execute(
            update(index_outcomes_table)
            .where(
                index_outcomes_table.c.material_id.in_(ids),
                index_outcomes_table.c.representation == index,
            )
            .values(outcome)
        )
