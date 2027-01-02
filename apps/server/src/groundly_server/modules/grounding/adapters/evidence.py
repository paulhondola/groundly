"""Evidence rows are written once and never updated, whichever gate stores them first."""

from collections.abc import Collection
from datetime import UTC, datetime

from sqlalchemy import Connection, Table, and_, delete, literal, select
from sqlalchemy.dialects.sqlite import insert

from groundly_server.infra.subject_db import (
    current_outcome_of,
    evidence_confirmations_table,
    evidence_handles_table,
    evidence_marks_table,
    evidence_table,
    index_outcomes_table,
    indexes_table,
    materials_table,
    outcome_of,
    question_evidence_table,
    topic_evidence_table,
)
from groundly_server.modules.grounding.domain import (
    NOT_FOUND,
    Evidence,
    Files,
    MaterialChanged,
    Passage,
    PassageMismatch,
    file_state,
    standing,
    usable,
)
from groundly_server.modules.subjects import unread_cause

_evidence = evidence_table.c
_confirmed = evidence_confirmations_table.c
_marks = evidence_marks_table.c
_materials = materials_table.c
_handles = evidence_handles_table.c
_outcomes = index_outcomes_table.c
SAME_FILE = and_(
    _materials.source == _evidence.source, _materials.relative_path == _evidence.relative_path
)
# Joined after the file's outcome in the index: the handle that outcome still counts. Whether the
# citation is current is decided by `standing`.
COUNTING = and_(
    _handles.evidence_id == _evidence.id,
    _handles.representation == _outcomes.representation,
    _handles.indexed_at == _outcomes.indexed_at,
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


def read_files(conn: Connection, subject: str, index: str) -> Files:
    """Every file as `conn`'s transaction sees it, with what `index` did with it."""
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
        ).select_from(materials_table.outerjoin(index_outcomes_table, outcome_of(index)))
    )
    return {
        (row.source, row.relative_path): file_state(
            subject,
            sha256=row.sha256,
            available=row.available,
            status=row.status,
            outcome_sha256=row.outcome_sha256,
            error=row.error,
            unread_cause=unread_cause,
        )
        for row in rows
    }


def check_files(conn: Connection, subject: str, index: str, passages: list[Passage]) -> None:
    files = read_files(conn, subject, index)
    for p in passages:
        if not usable(p, files):
            raise MaterialChanged(p.relative_path)


def store_evidence(
    conn: Connection, passages: list[Passage], profile: str, index: str
) -> dict[str, int]:
    """Each passage's row id by handle. The caller accepted every one at its file's present
    revision. A snapshot already stored is reused as it is, less its mark and a `NOT_FOUND`
    confirmation: the gate has just proved its text is there. Its handle in `index` is recorded unless the file was indexed
    again since the passage was read."""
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
                representation=index,
                profile=profile,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["handle"])
        )
    for p in passages:
        conn.execute(
            insert(evidence_handles_table)
            .from_select(
                ["evidence_id", "representation", "handle", "indexed_at"],
                select(_evidence.id, literal(index), _evidence.handle, _outcomes.indexed_at)
                .select_from(
                    evidence_table.join(materials_table, SAME_FILE).join(
                        index_outcomes_table, outcome_of(index)
                    )
                )
                .where(
                    _evidence.handle == p.handle,
                    _outcomes.sha256 == p.sha256,
                    _outcomes.status == "indexed",
                    _outcomes.indexed_at == p.indexed_at,
                    # A gate keeps the index it started with, also once the course has another.
                    select(indexes_table.c.name).where(indexes_table.c.name == index).exists(),
                ),
            )
            .on_conflict_do_update(
                index_elements=["evidence_id", "representation"],
                set_={"handle": p.handle, "indexed_at": p.indexed_at},
            )
        )
    handles = [p.handle for p in passages]
    query = select(_evidence.handle, _evidence.id).where(_evidence.handle.in_(handles))
    ids = {row.handle: row.id for row in conn.execute(query)}
    conn.execute(
        delete(evidence_confirmations_table).where(
            _confirmed.evidence_id.in_(ids.values()), _confirmed.sha256 == NOT_FOUND
        )
    )
    conn.execute(delete(evidence_marks_table).where(_marks.evidence_id.in_(ids.values())))
    return ids


def drop_unused_evidence(conn: Connection) -> None:
    """A snapshot goes only when neither a topic nor a question cites it."""
    conn.execute(
        delete(evidence_table).where(
            _evidence.id.not_in(select(topic_evidence_table.c.evidence_id)),
            _evidence.id.not_in(select(question_evidence_table.c.evidence_id)),
        )
    )


def evidence_by_owner(
    conn: Connection, link: Table, owner: str, index: str, only: Collection[int] | None = None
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
            _marks.sha256.label("marked_sha256"),
            _handles.handle.label("counting_handle"),
            _materials.sha256.label("file_sha256"),
            _materials.available,
            index_outcomes_table.c.status,
        )
        .select_from(
            link.join(evidence_table)
            .outerjoin(evidence_confirmations_table)
            .outerjoin(evidence_marks_table)
            .outerjoin(materials_table, SAME_FILE)
            .outerjoin(index_outcomes_table, current_outcome_of(index))
            .outerjoin(evidence_handles_table, COUNTING)
        )
        .order_by(owner_column, link.c.position)
    )
    if only is not None:
        rows = rows.where(owner_column.in_(only))
    found: dict[int, list[Evidence]] = {}
    for row in conn.execute(rows):
        indexed = row.status == "indexed"
        found_at = row.file_sha256 if row.available else None
        state, page = standing(
            row.sha256,
            row.page,
            row.confirmed_sha256,
            row.confirmed_page,
            found_at,
            row.marked_sha256,
        )
        found.setdefault(row.owner_id, []).append(
            Evidence(
                row.source,
                row.relative_path,
                page,
                row.heading_path,
                row.text,
                state,
                # The index holds a passage only while its file's last indexing succeeded.
                row.counting_handle if state == "current" and indexed else None,
                indexed,
            )
        )
    return found
