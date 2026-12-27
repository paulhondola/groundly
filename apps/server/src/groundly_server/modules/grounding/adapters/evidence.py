"""Evidence rows are written once and never updated, whichever gate stores them first."""

from collections.abc import Collection
from datetime import UTC, datetime

from groundly_contracts.rag import DEFAULT_INDEX
from sqlalchemy import Connection, Table, and_, delete, select
from sqlalchemy.dialects.sqlite import insert

from groundly_server.infra.subject_db import (
    current_outcome_of,
    evidence_confirmations_table,
    evidence_table,
    index_outcomes_table,
    materials_table,
    outcome_of,
    question_evidence_table,
    topic_evidence_table,
)
from groundly_server.modules.grounding.domain import (
    REPRESENTATION,
    Evidence,
    Files,
    FileState,
    MaterialChanged,
    Passage,
    PassageMismatch,
    evidence_state,
    usable,
)
from groundly_server.modules.subjects import unread_cause

_evidence = evidence_table.c
_confirmed = evidence_confirmations_table.c
_materials = materials_table.c
SAME_FILE = and_(
    _materials.source == _evidence.source, _materials.relative_path == _evidence.relative_path
)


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


def read_files(conn: Connection, subject: str) -> Files:
    """Every file as `conn`'s transaction sees it."""
    outcome = index_outcomes_table.c
    rows = conn.execute(
        select(
            _materials.source,
            _materials.relative_path,
            _materials.sha256,
            _materials.available,
            outcome.sha256.label("outcome_sha256"),
            outcome.status,
            outcome.error,
        ).select_from(materials_table.outerjoin(index_outcomes_table, outcome_of(DEFAULT_INDEX)))
    )
    files = {}
    for row in rows:
        status = row.status if row.outcome_sha256 == row.sha256 else None
        changed = status is None and row.status is not None
        cause = None
        if row.available and status != "indexed":
            cause = unread_cause(subject, status, changed, row.error)
        files[row.source, row.relative_path] = FileState(
            row.sha256, row.available, status == "indexed", cause
        )
    return files


def check_files(conn: Connection, subject: str, passages: list[Passage]) -> None:
    files = read_files(conn, subject)
    for p in passages:
        if not usable(p, files):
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


def evidence_by_owner(
    conn: Connection, link: Table, owner: str, only: Collection[int] | None = None
) -> dict[int, list[Evidence]]:
    """Each topic's or question's passages in citation order, as they read today. `link` is the
    table that cites them, `owner` its column naming who does, and `only` limits it to those ids.
    A passage's state, page and handle are decided here for both."""
    owner_column = link.c[owner]
    rows = (
        select(
            owner_column.label("owner_id"),
            _evidence.source,
            _evidence.relative_path,
            _evidence.sha256,
            _evidence.page,
            _evidence.heading_path,
            _evidence.text,
            _confirmed.sha256.label("confirmed_sha256"),
            _confirmed.page.label("confirmed_page"),
            _confirmed.handle.label("confirmed_handle"),
            _evidence.handle,
            _materials.sha256.label("file_sha256"),
            _materials.available,
            index_outcomes_table.c.status,
        )
        .select_from(
            link.join(evidence_table)
            .outerjoin(evidence_confirmations_table)
            .outerjoin(materials_table, SAME_FILE)
            .outerjoin(index_outcomes_table, current_outcome_of(DEFAULT_INDEX))
        )
        .order_by(owner_column, link.c.position)
    )
    if only is not None:
        rows = rows.where(owner_column.in_(only))
    found: dict[int, list[Evidence]] = {}
    for row in conn.execute(rows):
        indexed = row.status == "indexed"
        file = (
            None
            if row.file_sha256 is None
            else FileState(row.file_sha256, row.available, indexed, None)
        )
        state = evidence_state(row.sha256, row.confirmed_sha256, file)
        moved = state == "current" and row.confirmed_sha256 == row.file_sha256
        # The index holds a passage only while its file's last indexing succeeded.
        present = (row.confirmed_handle if moved else row.handle) if indexed else None
        found.setdefault(row.owner_id, []).append(
            Evidence(
                row.source,
                row.relative_path,
                row.confirmed_page if moved else row.page,
                row.heading_path,
                row.text,
                state,
                present if state == "current" else None,
                indexed,
            )
        )
    return found
