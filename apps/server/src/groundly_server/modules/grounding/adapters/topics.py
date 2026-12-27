"""The topic map in subject.db. Evidence rows are written once and never updated: what happens to
a file afterwards is recorded beside them."""

from groundly_contracts.rag import DEFAULT_INDEX
from sqlalchemy import Connection, Select, delete, literal, or_, select, update
from sqlalchemy.dialects.sqlite import insert

from groundly_server.infra.db import run_unit_of_work
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    current_outcome_of,
    evidence_confirmations_table,
    evidence_table,
    index_name,
    index_outcomes_table,
    materials_table,
    topic_evidence_table,
    topics_table,
)
from groundly_server.modules.grounding.adapters.evidence import (
    SAME_FILE,
    check_files,
    check_stored,
    drop_unused_evidence,
    evidence_by_owner,
    store_evidence,
)
from groundly_server.modules.grounding.adapters.questions import read_questions
from groundly_server.modules.grounding.domain import (
    PROFILE,
    Confirmation,
    MapChanged,
    MapExists,
    MapShape,
    PlannedTopic,
    Topic,
    Unconfirmed,
    shape,
)

_topics = topics_table.c
_evidence = evidence_table.c
_materials = materials_table.c
_links = topic_evidence_table.c
_confirmed = evidence_confirmations_table.c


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
                _replace(conn, subject, index, topics, expected, first_map)
                check()

        await run_unit_of_work(work)

    async def unconfirmed(self, subject: str) -> tuple[str, list[Unconfirmed]]:
        if not self._database.exists(subject):
            return DEFAULT_INDEX, []
        engine = self._database.engine(subject)

        def work(_check) -> tuple[str, list[Unconfirmed]]:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN")  # the name and the snapshots are of one moment
                index = index_name(conn)
                query = _unconfirmed_in(index)
                return index, [Unconfirmed(*row) for row in conn.execute(query)]

        return await run_unit_of_work(work)

    async def confirm(self, subject: str, confirmations: list[Confirmation]) -> None:
        if not confirmations or not self._database.exists(subject):
            return
        engine = self._database.engine(subject)

        def work(check) -> None:
            with engine.begin() as conn:
                for c in confirmations:
                    # By handle, never row id: a map stored since `unconfirmed` may have dropped
                    # the snapshot and given its row id to another one.
                    snapshot = select(
                        _evidence.id, literal(c.sha256), literal(c.page), literal(c.new_handle)
                    ).where(_evidence.handle == c.handle)
                    conn.execute(
                        insert(evidence_confirmations_table)
                        .from_select(["evidence_id", "sha256", "page", "handle"], snapshot)
                        .on_conflict_do_update(
                            index_elements=["evidence_id"],
                            set_={"sha256": c.sha256, "page": c.page, "handle": c.new_handle},
                        )
                    )
                check()

        await run_unit_of_work(work)


def _unconfirmed_in(index: str) -> Select:
    return (
        select(
            _evidence.handle,
            _evidence.source,
            _evidence.relative_path,
            _materials.sha256,
            _evidence.page,
            _evidence.text,
        )
        .select_from(
            evidence_table.join(materials_table, SAME_FILE)
            .join(index_outcomes_table, current_outcome_of(index))
            .outerjoin(evidence_confirmations_table)
        )
        .where(
            _materials.available,
            index_outcomes_table.c.status == "indexed",
            _materials.sha256 != _evidence.sha256,
            # no confirmation, one at another revision, or one made before handles were kept
            or_(
                _confirmed.sha256.is_(None),
                _confirmed.sha256 != _materials.sha256,
                _confirmed.handle.is_(None),
            ),
        )
        .order_by(_evidence.id)
    )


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


def _loses_questions(stored: list[Topic], topics: list[PlannedTopic]) -> bool:
    """True when a topic that has questions would go, or would get subtopics."""
    kept = {t.id: t for big in topics for t in (big, *big.subtopics) if t.id is not None}

    def lost(found: list[Topic]) -> bool:
        return any(
            (t.questions and (t.id not in kept or kept[t.id].subtopics)) or lost(list(t.subtopics))
            for t in found
        )

    return lost(stored)


def _replace(
    conn: Connection,
    subject: str,
    index: str,
    topics: list[PlannedTopic],
    expected: MapShape,
    first_map: bool,
) -> None:
    stored = read_map(conn)
    if first_map and stored:
        raise MapExists()
    if shape(stored) != expected or _loses_questions(stored, topics):
        raise MapChanged()
    passages = {p.handle: p for big in topics for t in (big, *big.subtopics) for p in t.sources}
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
                topic_id = topic.id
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
