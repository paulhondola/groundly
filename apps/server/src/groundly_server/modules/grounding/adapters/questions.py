"""The question bank in subject.db. A question's evidence is shared with the topic map, so both
stores write it through `adapters/evidence.py`."""

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import Connection, and_, delete, select
from sqlalchemy.dialects.sqlite import insert

from groundly_server.infra.db import run_unit_of_work
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    evidence_confirmations_table,
    evidence_table,
    materials_table,
    question_evidence_table,
    question_options_table,
    questions_table,
    topics_table,
)
from groundly_server.modules.grounding.adapters.evidence import (
    check_stored,
    drop_unused_evidence,
    store_evidence,
)
from groundly_server.modules.grounding.domain import (
    QUESTION_PROFILE,
    Checked,
    Fault,
    FileState,
    Question,
    TopicChanged,
    UnknownQuestions,
    evidence_state,
    same_text,
    settle,
)

_questions = questions_table.c
_cited = question_evidence_table.c
_evidence = evidence_table.c
_confirmed = evidence_confirmations_table.c
_materials = materials_table.c
_topics = topics_table.c
_SAME_FILE = and_(
    _materials.source == _evidence.source, _materials.relative_path == _evidence.relative_path
)


class SqlQuestionStore:
    def __init__(self, database: SubjectDatabase) -> None:
        self._database = database

    async def add(
        self, subject: str, topic_id: int, checked: Sequence[Checked]
    ) -> tuple[list[tuple[int, int]], list[tuple[int, Fault]]]:
        engine = self._database.engine(subject)

        def work(check) -> tuple[list[tuple[int, int]], list[tuple[int, Fault]]]:
            with engine.begin() as conn:
                # The write lock comes before anything is read, so what is checked here still
                # holds at the commit.
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                result = _add(conn, subject, topic_id, checked)
                check()
                return result

        return await run_unit_of_work(work)

    async def remove(self, subject: str, ids: Sequence[int]) -> None:
        engine = self._database.engine(subject)
        wanted = sorted(set(ids))

        def work(check) -> None:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                known = set(conn.scalars(select(_questions.id).where(_questions.id.in_(wanted))))
                if unknown := [i for i in wanted if i not in known]:
                    raise UnknownQuestions(subject, unknown)
                conn.execute(delete(questions_table).where(_questions.id.in_(wanted)))
                drop_unused_evidence(conn)
                check()

        await run_unit_of_work(work)


def read_questions(conn: Connection) -> dict[int, tuple[Question, ...]]:
    """Each topic's own questions in id order, in two queries and without passage text, code or
    options. A question is `source_changed` when none of its passages is current."""
    states: dict[int, list[bool]] = {}
    rows = conn.execute(
        select(
            _cited.question_id,
            _evidence.sha256,
            _confirmed.sha256.label("confirmed_sha256"),
            _materials.sha256.label("file_sha256"),
            _materials.available,
        ).select_from(
            question_evidence_table.join(evidence_table)
            .outerjoin(evidence_confirmations_table)
            .outerjoin(materials_table, _SAME_FILE)
        )
    )
    for row in rows:
        file = None if row.file_sha256 is None else FileState(row.file_sha256, row.available)
        current = evidence_state(row.sha256, row.confirmed_sha256, file) == "current"
        states.setdefault(row.question_id, []).append(current)

    by_topic: dict[int, list[Question]] = {}
    for q in conn.execute(
        select(_questions.id, _questions.topic_id, _questions.kind, _questions.stem).order_by(
            _questions.id
        )
    ):
        changed = not any(states.get(q.id, ()))
        by_topic.setdefault(q.topic_id, []).append(Question(q.id, q.kind, q.stem, changed))
    return {topic: tuple(qs) for topic, qs in by_topic.items()}


def _add(
    conn: Connection, subject: str, topic_id: int, checked: Sequence[Checked]
) -> tuple[list[tuple[int, int]], list[tuple[int, Fault]]]:
    if conn.scalar(select(_topics.id).where(_topics.id == topic_id)) is None or conn.scalar(
        select(_topics.id).where(_topics.parent_id == topic_id).limit(1)
    ):
        raise TopicChanged(topic_id)
    passages = {p.handle: p for c in checked for p in c.passages}
    check_stored(conn, list(passages.values()))
    held = list(conn.scalars(select(_questions.stem).where(_questions.topic_id == topic_id)))
    files = {
        (row.source, row.relative_path): FileState(row.sha256, row.available)
        for row in conn.execute(select(materials_table))
    }
    accepted, rejected = settle(checked, {same_text(s) for s in held}, len(held), files, subject)

    evidence_ids = store_evidence(
        conn, list({p.handle: p for c in accepted for p in c.passages}.values()), QUESTION_PROFILE
    )
    now = datetime.now(UTC).isoformat()
    stored: list[tuple[int, int]] = []
    for c in accepted:
        q = c.question
        question_id = conn.execute(
            insert(questions_table).values(
                topic_id=topic_id,
                kind=q.kind,
                stem=q.stem,
                code=q.code,
                reference_answer=q.reference_answer,
                created_at=now,
            )
        ).lastrowid
        for position, option in enumerate(q.options):
            conn.execute(
                insert(question_options_table).values(
                    question_id=question_id,
                    position=position,
                    text=option.text,
                    correct=option.correct,
                )
            )
        for position, p in enumerate(c.passages):
            conn.execute(
                insert(question_evidence_table).values(
                    question_id=question_id, evidence_id=evidence_ids[p.handle], position=position
                )
            )
        stored.append((c.index, question_id))
    return stored, rejected
