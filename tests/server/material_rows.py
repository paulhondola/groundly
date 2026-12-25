"""`materials` rows written by hand, each with its outcome."""

from groundly_server.infra.subject_db import index_outcomes_table, materials_table
from sqlalchemy import Connection, insert, select, update


def insert_material(
    conn: Connection, path: str, sha="s1", available=True, status="indexed"
) -> None:
    row = {"source": "course", "relative_path": path, "sha256": sha, "available": available}
    (material_id,) = conn.execute(
        insert(materials_table).values(**row, size=1, mtime_ns=1)
    ).inserted_primary_key
    conn.execute(
        insert(index_outcomes_table).values(
            material_id=material_id,
            representation="default",
            sha256=sha,
            status=status,
            chunks=1,
            indexed_at="t",
        )
    )


def change_material(conn: Connection, path: str, **values) -> None:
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
            .where(index_outcomes_table.c.material_id.in_(ids))
            .values(outcome)
        )
