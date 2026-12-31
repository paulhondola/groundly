"""The topic map in subject.db. Evidence rows are written once and never updated: what happens to
a file afterwards is recorded beside them."""

from sqlalchemy import Connection, delete, select, update
from sqlalchemy.dialects.sqlite import insert

from groundly_server.infra.db import run_unit_of_work
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    created_at,
    index_lost,
    index_name,
    topic_evidence_table,
    topics_table,
)
from groundly_server.modules.grounding.adapters.evidence import (
    check_files,
    check_stored,
    drop_unused_evidence,
    evidence_by_owner,
    store_evidence,
)
from groundly_server.modules.grounding.adapters.questions import read_questions
from groundly_server.modules.grounding.domain import (
    PROFILE,
    MapChanged,
    MapExists,
    MapShape,
    PlannedTopic,
    Topic,
    lost_questions,
    shape,
    tree_ids,
)
from groundly_server.modules.subjects import IndexChanged, refuse_other_course

_topics = topics_table.c


class SqlMapStore:
    def __init__(self, database: SubjectDatabase) -> None:
        self._database = database

    async def read(self, subject: str) -> list[Topic]:
        if not self._database.exists(subject):
            return []
        engine = self._database.engine(subject)

        def work(_check) -> list[Topic]:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN")  # both selects see one map
                return read_map(conn)

        return await run_unit_of_work(work)

    async def replace(
        self,
        subject: str,
        index: str,
        topics: list[PlannedTopic],
        expected: MapShape,
        first_map: bool = False,
    ) -> None:
        engine = self._database.engine(subject)

        def work(check) -> None:
            with engine.begin() as conn:
                # The write lock comes before anything is read, so what is checked here still
                # holds at the commit.
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                refuse_other_course(subject, created_at(conn), tree_ids(topics))
                _replace(conn, subject, index, topics, expected, first_map)
                check()

        await run_unit_of_work(work)


def read_map(conn: Connection) -> list[Topic]:
    sources = evidence_by_owner(conn, topic_evidence_table, "topic_id", index_name(conn))
    children: dict[int | None, list] = {}
    for row in conn.execute(select(topics_table).order_by(_topics.position)):
        children.setdefault(row.parent_id, []).append(row)

    questions = read_questions(conn)

    def build(parent: int | None) -> tuple[Topic, ...]:
        return tuple(
            Topic(
                r.id,
                r.title,
                r.summary,
                tuple(sources.get(r.id, ())),
                build(r.id),
                questions.get(r.id, ()),
            )
            for r in children.get(parent, ())
        )

    return list(build(None))


def _replace(
    conn: Connection,
    subject: str,
    index: str,
    topics: list[PlannedTopic],
    expected: MapShape,
    first_map: bool,
) -> None:
    passages = {p.handle: p for big in topics for t in (big, *big.subtopics) for p in t.sources}
    if passages and index_lost(conn, index):
        raise IndexChanged(subject)
    stored = read_map(conn)
    if first_map and stored:
        raise MapExists()
    if shape(stored) != expected or lost_questions(stored, topics):
        raise MapChanged()
    check_stored(conn, list(passages.values()))
    check_files(conn, subject, index, list(passages.values()))
    evidence_ids = store_evidence(conn, list(passages.values()), PROFILE, index)

    conn.execute(delete(topic_evidence_table))
    kept: list[int] = []

    def write(siblings, parent: int | None) -> None:
        for position, topic in enumerate(siblings):
            values = {
                "parent_id": parent,
                "position": position,
                "title": topic.title,
                "summary": topic.summary,
            }
            if topic.id is None:
                topic_id = conn.execute(insert(topics_table).values(values)).lastrowid
            else:
                topic_id = topic.id.number
                conn.execute(update(topics_table).where(_topics.id == topic_id).values(values))
            kept.append(topic_id)
            for rank, passage in enumerate(topic.sources):
                conn.execute(
                    insert(topic_evidence_table).values(
                        topic_id=topic_id,
                        evidence_id=evidence_ids[passage.handle],
                        position=rank,
                        score=passage.score,
                    )
                )
            write(topic.subtopics, topic_id)

    write(topics, None)
    # Only now that every kept topic has its new parent: dropping a parent cascades to the rows
    # still under it.
    conn.execute(delete(topics_table).where(_topics.id.not_in(kept)))
    drop_unused_evidence(conn)
