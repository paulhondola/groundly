"""The topic map in subject.db. Evidence rows are written once and never updated: what happens to
a file afterwards is recorded beside them."""

from datetime import UTC, datetime

from sqlalchemy import Connection, and_, delete, literal, or_, select, update
from sqlalchemy.dialects.sqlite import insert

from groundly_server.infra.db import run_unit_of_work
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    evidence_confirmations_table,
    evidence_table,
    materials_table,
    topic_evidence_table,
    topics_table,
)
from groundly_server.modules.grounding.domain import (
    PROFILE,
    REPRESENTATION,
    Confirmation,
    Evidence,
    FileState,
    MapChanged,
    MaterialChanged,
    Passage,
    PlannedTopic,
    Topic,
    Unconfirmed,
    evidence_state,
)

_topics = topics_table.c
_evidence = evidence_table.c
_materials = materials_table.c
_links = topic_evidence_table.c
_confirmed = evidence_confirmations_table.c
_SAME_FILE = and_(
    _materials.source == _evidence.source, _materials.relative_path == _evidence.relative_path
)


class SqlMapStore:
    def __init__(self, database: SubjectDatabase) -> None:
        self._database = database

    async def topic_ids(self, subject: str) -> frozenset[int]:
        if not self._database.exists(subject):
            return frozenset()
        engine = self._database.engine(subject)

        def work(_check) -> frozenset[int]:
            with engine.connect() as conn:
                return frozenset(conn.scalars(select(_topics.id)))

        return await run_unit_of_work(work)

    async def read(self, subject: str) -> list[Topic]:
        if not self._database.exists(subject):
            return []
        engine = self._database.engine(subject)

        def work(_check) -> list[Topic]:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN")  # both selects see one map
                return _read(conn)

        return await run_unit_of_work(work)

    async def replace(
        self, subject: str, topics: list[PlannedTopic], expected: frozenset[int]
    ) -> None:
        engine = self._database.engine(subject)

        def work(check) -> None:
            with engine.begin() as conn:
                # The write lock comes before anything is read, so what is checked here still
                # holds at the commit.
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                _replace(conn, topics, expected)
                check()

        await run_unit_of_work(work)

    async def unconfirmed(self, subject: str) -> list[Unconfirmed]:
        if not self._database.exists(subject):
            return []
        engine = self._database.engine(subject)
        query = (
            select(
                _evidence.id,
                _evidence.source,
                _evidence.relative_path,
                _materials.sha256,
                _evidence.page,
                _evidence.text,
            )
            .select_from(
                evidence_table.join(materials_table, _SAME_FILE).outerjoin(
                    evidence_confirmations_table
                )
            )
            .where(
                _materials.available,
                _materials.status == "indexed",
                _materials.sha256 != _evidence.sha256,
                or_(_confirmed.sha256.is_(None), _confirmed.sha256 != _materials.sha256),
            )
            .order_by(_evidence.id)
        )

        def work(_check) -> list[Unconfirmed]:
            with engine.connect() as conn:
                return [Unconfirmed(*row) for row in conn.execute(query)]

        return await run_unit_of_work(work)

    async def confirm(self, subject: str, confirmations: list[Confirmation]) -> None:
        if not confirmations or not self._database.exists(subject):
            return
        engine = self._database.engine(subject)

        def work(check) -> None:
            with engine.begin() as conn:
                for c in confirmations:
                    # A map stored since `unconfirmed` may have dropped the snapshot and given
                    # its row id to a newer one, taken from this very revision.
                    snapshot = select(_evidence.id, literal(c.sha256), literal(c.page)).where(
                        _evidence.id == c.evidence_id, _evidence.sha256 != c.sha256
                    )
                    conn.execute(
                        insert(evidence_confirmations_table)
                        .from_select(["evidence_id", "sha256", "page"], snapshot)
                        .on_conflict_do_update(
                            index_elements=["evidence_id"],
                            set_={"sha256": c.sha256, "page": c.page},
                        )
                    )
                check()

        await run_unit_of_work(work)


def _read(conn: Connection) -> list[Topic]:
    rows = conn.execute(
        select(
            _links.topic_id,
            _evidence.source,
            _evidence.relative_path,
            _evidence.sha256,
            _evidence.page,
            _evidence.heading_path,
            _evidence.text,
            _confirmed.sha256.label("confirmed_sha256"),
            _confirmed.page.label("confirmed_page"),
            _materials.sha256.label("file_sha256"),
            _materials.available,
        )
        .select_from(
            topic_evidence_table.join(evidence_table)
            .outerjoin(evidence_confirmations_table)
            .outerjoin(materials_table, _SAME_FILE)
        )
        .order_by(_links.topic_id, _links.position)
    )
    sources: dict[int, list[Evidence]] = {}
    for row in rows:
        file = None if row.file_sha256 is None else FileState(row.file_sha256, row.available)
        state = evidence_state(row.sha256, row.confirmed_sha256, file)
        moved = state == "current" and row.confirmed_sha256 == row.file_sha256
        sources.setdefault(row.topic_id, []).append(
            Evidence(
                row.source,
                row.relative_path,
                row.confirmed_page if moved else row.page,
                row.heading_path,
                row.text,
                state,
            )
        )
    children: dict[int | None, list] = {}
    for row in conn.execute(select(topics_table).order_by(_topics.position)):
        children.setdefault(row.parent_id, []).append(row)

    def build(parent: int | None) -> tuple[Topic, ...]:
        return tuple(
            Topic(r.id, r.title, r.summary, tuple(sources.get(r.id, ())), build(r.id))
            for r in children.get(parent, ())
        )

    return list(build(None))


def _replace(conn: Connection, topics: list[PlannedTopic], expected: frozenset[int]) -> None:
    if frozenset(conn.scalars(select(_topics.id))) != expected:
        raise MapChanged()
    passages = {p.handle: p for big in topics for t in (big, *big.subtopics) for p in t.sources}
    _check_files(conn, list(passages.values()))
    evidence_ids = _store_evidence(conn, list(passages.values()))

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
    conn.execute(delete(evidence_table).where(_evidence.id.not_in(select(_links.evidence_id))))


def _check_files(conn: Connection, passages: list[Passage]) -> None:
    files = {
        (row.source, row.relative_path): FileState(row.sha256, row.available)
        for row in conn.execute(select(materials_table))
    }
    for p in passages:
        file = files.get((p.source, p.relative_path))
        if evidence_state(p.sha256, None, file) != "current":
            raise MaterialChanged(p.relative_path)


def _store_evidence(conn: Connection, passages: list[Passage]) -> dict[str, int]:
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
                profile=PROFILE,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["handle"])
        )
    handles = [p.handle for p in passages]
    query = select(_evidence.handle, _evidence.id).where(_evidence.handle.in_(handles))
    return {row.handle: row.id for row in conn.execute(query)}
