"""The question bank in subject.db. A question's evidence is shared with the topic map, so both
stores write it through `adapters/evidence.py`."""

from collections.abc import Sequence
from datetime import UTC, datetime

from groundly_contracts.ids import CourseId
from sqlalchemy import Connection, delete, select
from sqlalchemy.dialects.sqlite import insert

from groundly_server.infra.db import run_unit_of_work
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    created_at,
    evidence_confirmations_table,
    evidence_marks_table,
    evidence_table,
    index_lost,
    materials_table,
    question_evidence_table,
    question_options_table,
    questions_table,
    topics_table,
)
from groundly_server.modules.grounding.adapters.evidence import (
    SAME_FILE,
    check_stored,
    drop_unused_evidence,
    read_files,
    store_evidence,
)
from groundly_server.modules.grounding.domain import (
    QUESTION_PROFILE,
    Checked,
    Fault,
    Question,
    TopicChanged,
    UnknownQuestions,
    evidence_state,
    same_text,
    settle,
)
from groundly_server.modules.subjects import IndexChanged, refuse_other_course

_questions = questions_table.c
_cited = question_evidence_table.c
_evidence = evidence_table.c
_confirmed = evidence_confirmations_table.c
_marks = evidence_marks_table.c
_materials = materials_table.c
_topics = topics_table.c


class SqlQuestionStore:
    def __init__(self, database: SubjectDatabase) -> None:
        self._database = database

    async def add(
        self, subject: str, index: str, topic: CourseId, checked: Sequence[Checked]
    ) -> tuple[list[tuple[int, int]], list[tuple[int, Fault]]]:
        engine = self._database.engine(subject)

        def work(check) -> tuple[list[tuple[int, int]], list[tuple[int, Fault]]]:
            with engine.begin() as conn:
                # The write lock comes before anything is read, so what is checked here still
                # holds at the commit.
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                refuse_other_course(subject, created_at(conn), [topic])
                result = _add(conn, subject, index, topic, checked)
                check()
                return result

        return await run_unit_of_work(work)

    async def remove(self, subject: str, ids: Sequence[CourseId]) -> None:
        engine = self._database.engine(subject)
        wanted = sorted(set(ids), key=lambda i: i.number)
        numbers = [i.number for i in wanted]

        def work(check) -> None:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                refuse_other_course(subject, created_at(conn), ids)
                known = set(conn.scalars(select(_questions.id).where(_questions.id.in_(numbers))))
                if unknown := [i for i in wanted if i.number not in known]:
                    raise UnknownQuestions(subject, unknown)
                conn.execute(delete(questions_table).where(_questions.id.in_(numbers)))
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
            _marks.sha256.label("marked_sha256"),
            _materials.sha256.label("file_sha256"),
            _materials.available,
        ).select_from(
            question_evidence_table.join(evidence_table)
            .outerjoin(evidence_confirmations_table)
            .outerjoin(evidence_marks_table)
            .outerjoin(materials_table, SAME_FILE)
        )
    )
    for row in rows:
        present = row.file_sha256 if row.available else None
        state = evidence_state(row.sha256, row.confirmed_sha256, present, row.marked_sha256)
        current = state == "current"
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
    conn: Connection, subject: str, index: str, topic: CourseId, checked: Sequence[Checked]
) -> tuple[list[tuple[int, int]], list[tuple[int, Fault]]]:
    topic_id = topic.number
    passages = {p.handle: p for c in checked for p in c.passages}
    if passages and index_lost(conn, index):
        raise IndexChanged(subject)
    if conn.scalar(select(_topics.id).where(_topics.id == topic_id)) is None or conn.scalar(
        select(_topics.id).where(_topics.parent_id == topic_id).limit(1)
    ):
        raise TopicChanged(topic)
    check_stored(conn, list(passages.values()))
    held = list(conn.scalars(select(_questions.stem).where(_questions.topic_id == topic_id)))
    files = read_files(conn, subject, index)
    accepted, rejected = settle(checked, {same_text(s) for s in held}, len(held), files)

    cited = list({p.handle: p for c in accepted for p in c.passages}.values())
    evidence_ids = store_evidence(conn, cited, QUESTION_PROFILE, index)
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
