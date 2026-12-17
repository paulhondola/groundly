"""Evidence rows are written once and never updated, whichever gate stores them first."""

from datetime import UTC, datetime

from sqlalchemy import Connection, delete, select
from sqlalchemy.dialects.sqlite import insert

from groundly_server.infra.subject_db import (
    evidence_table,
    materials_table,
    question_evidence_table,
    topic_evidence_table,
)
from groundly_server.modules.grounding.domain import (
    REPRESENTATION,
    FileState,
    MaterialChanged,
    Passage,
    PassageMismatch,
    evidence_state,
)

_evidence = evidence_table.c


def check_stored(conn: Connection, passages: list[Passage]) -> None:
    """A handle the index returns must read as it did when it was stored. This comes before any
    check of the files: another revision would otherwise be reported as a changed file."""
    by_handle = {p.handle: p for p in passages}
    stored = conn.execute(
        select(
            _evidence.handle,
            _evidence.source,
            _evidence.relative_path,
            _evidence.sha256,
            _evidence.page,
            _evidence.text,
        ).where(_evidence.handle.in_(by_handle))
    )
    for row in stored:
        p = by_handle[row.handle]
        if (row.source, row.relative_path, row.sha256, row.page, row.text) != (
            p.source,
            p.relative_path,
            p.sha256,
            p.page,
            p.text,
        ):
            raise PassageMismatch()


def check_files(conn: Connection, passages: list[Passage]) -> None:
    files = {
        (row.source, row.relative_path): FileState(row.sha256, row.available)
        for row in conn.execute(select(materials_table))
    }
    for p in passages:
        file = files.get((p.source, p.relative_path))
        if evidence_state(p.sha256, None, file) != "current":
            raise MaterialChanged(p.relative_path)


def store_evidence(conn: Connection, passages: list[Passage], profile: str) -> dict[str, int]:
    """Each passage's row id by handle. A snapshot already stored is reused as it is."""
    now = datetime.now(UTC).isoformat()
    for p in passages:
        conn.execute(
            insert(evidence_table)
            .values(
                handle=p.handle,
                source=p.source,
                relative_path=p.relative_path,
                sha256=p.sha256,
                page=p.page,
                heading_path=p.heading_path,
                text=p.text,
                representation=REPRESENTATION,
                profile=profile,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["handle"])
        )
    handles = [p.handle for p in passages]
    query = select(_evidence.handle, _evidence.id).where(_evidence.handle.in_(handles))
    return {row.handle: row.id for row in conn.execute(query)}


def drop_unused_evidence(conn: Connection) -> None:
    """A snapshot goes only when neither a topic nor a question cites it."""
    conn.execute(
        delete(evidence_table).where(
            _evidence.id.not_in(select(topic_evidence_table.c.evidence_id)),
            _evidence.id.not_in(select(question_evidence_table.c.evidence_id)),
        )
    )
