"""subject.db's map and bank as data-file rows. It writes only grounding's tables."""

from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any, TypeVar

from sqlalchemy import Connection, and_, func, or_, select, text
from sqlalchemy.dialects.sqlite import insert

from groundly_server.infra.subject_db import (
    SubjectDatabase,
    current_outcome_of,
    evidence_confirmations_table,
    evidence_marks_table,
    evidence_table,
    index_name,
    index_outcomes_table,
    materials_table,
    question_evidence_table,
    question_options_table,
    questions_table,
    topic_evidence_table,
    topics_table,
)
from groundly_server.infra.threads import run_to_end
from groundly_server.modules.grounding.adapters.evidence import SAME_FILE
from groundly_server.modules.grounding.domain import NOT_FOUND, evidence_state
from groundly_server.modules.grounding.ports import (
    Numbered,
    Row,
    TransferSnapshot,
    TransferWriter,
)

_T = TypeVar("_T")
_evidence = evidence_table.c
_confirmed = evidence_confirmations_table.c
_EVIDENCE_FIELDS = (
    "handle",
    "source",
    "relative_path",
    "sha256",
    "page",
    "heading_path",
    "text",
    "profile",
    "created_at",
)
_EVIDENCE_ROWS = (
    select(
        _evidence.id,
        *(_evidence[name] for name in _EVIDENCE_FIELDS),
        _confirmed.sha256.label("confirmed_sha256"),
        _confirmed.page.label("confirmed_page"),
        evidence_marks_table.c.sha256.label("marked_sha256"),
    )
    .select_from(
        evidence_table.outerjoin(evidence_confirmations_table).outerjoin(evidence_marks_table)
    )
    .order_by(_evidence.id)
)


def _evidence_row(found: Any) -> Row:
    # A handle belongs to this computer's index, so none travels. The empty field stays for the
    # format.
    confirmation = (
        None
        if found.confirmed_sha256 in (None, NOT_FOUND)
        else {"sha256": found.confirmed_sha256, "page": found.confirmed_page, "handle": None}
    )
    mark = {} if found.marked_sha256 is None else {"not_found_at": found.marked_sha256}
    return {name: getattr(found, name) for name in _EVIDENCE_FIELDS} | {
        "confirmation": confirmation,
        **mark,
    }


class _Snapshot:
    def __init__(self, conn: Connection) -> None:
        self._conn = conn

    def highest_id(self, table: Numbered) -> int:
        query = text("SELECT seq FROM sqlite_sequence WHERE name = :name")
        return self._conn.execute(query, {"name": table}).scalar() or 0

    def topics(self) -> Iterator[Row]:
        cited: dict[int, list[Row]] = {}
        links = topic_evidence_table.c
        query = (
            select(links.topic_id, links.score, _evidence.handle)
            .select_from(topic_evidence_table.join(evidence_table))
            .order_by(links.topic_id, links.position)
        )
        for c in self._conn.execute(query):
            cited.setdefault(c.topic_id, []).append({"handle": c.handle, "score": c.score})
        for row in self._conn.execute(select(topics_table).order_by(topics_table.c.id)):
            yield row._asdict() | {"evidence": cited.get(row.id, [])}

    def questions(self) -> Iterator[Row]:
        cited: dict[int, list[str]] = {}
        links = question_evidence_table.c
        for c in self._conn.execute(
            select(links.question_id, _evidence.handle)
            .select_from(question_evidence_table.join(evidence_table))
            .order_by(links.question_id, links.position)
        ):
            cited.setdefault(c.question_id, []).append(c.handle)
        options: dict[int, list[Row]] = {}
        columns = question_options_table.c
        for o in self._conn.execute(
            select(question_options_table).order_by(columns.question_id, columns.position)
        ):
            options.setdefault(o.question_id, []).append({"text": o.text, "correct": o.correct})
        for row in self._conn.execute(select(questions_table).order_by(questions_table.c.id)):
            yield row._asdict() | {
                "options": options.get(row.id, []),
                "evidence": cited.get(row.id, []),
            }

    def evidence(self, cited_by: Numbered) -> Iterator[Row]:
        by_topics = select(topic_evidence_table.c.evidence_id)
        if cited_by == "topics":
            query = _EVIDENCE_ROWS.where(_evidence.id.in_(by_topics))
        else:
            query = _EVIDENCE_ROWS.where(
                _evidence.id.in_(select(question_evidence_table.c.evidence_id)),
                _evidence.id.not_in(by_topics),
            )
        for row in self._conn.execute(query):
            yield _evidence_row(row)

    def lost(self) -> Mapping[str, str]:
        files = materials_table.c
        marks = evidence_marks_table.c
        query = (
            select(_evidence.handle, files.sha256)
            .select_from(
                evidence_table.join(materials_table, SAME_FILE)
                .join(index_outcomes_table, current_outcome_of(index_name(self._conn)))
                .outerjoin(evidence_confirmations_table)
                .outerjoin(evidence_marks_table)
            )
            .where(
                or_(
                    _confirmed.sha256 == NOT_FOUND,
                    # a stored mark holds until the file changes or the text is confirmed again
                    and_(
                        marks.sha256 == files.sha256,
                        func.coalesce(_confirmed.sha256, "") != files.sha256,
                    ),
                ),
                files.available,
                index_outcomes_table.c.status == "indexed",
            )
        )
        return {row.handle: row.sha256 for row in self._conn.execute(query)}

    def unread(self) -> set[str]:
        files = materials_table.c
        marks = evidence_marks_table.c
        query = (
            select(
                _evidence.handle,
                _evidence.sha256,
                _confirmed.sha256.label("confirmed_sha256"),
                files.sha256.label("present_sha256"),
                marks.sha256.label("marked_sha256"),
            )
            .select_from(
                evidence_table.join(materials_table, SAME_FILE)
                .join(index_outcomes_table, current_outcome_of(index_name(self._conn)))
                .outerjoin(evidence_confirmations_table)
                .outerjoin(evidence_marks_table)
            )
            .where(files.available, index_outcomes_table.c.status == "failed")
        )
        return {
            row.handle
            for row in self._conn.execute(query)
            if evidence_state(
                row.sha256, row.confirmed_sha256, row.present_sha256, row.marked_sha256
            )
            == "current"
        }


class _Writer:
    def __init__(self, conn: Connection, index: str | None) -> None:
        self._conn = conn
        self._index = index

    def topic(self, row: Row) -> None:
        self._conn.execute(insert(topics_table).values(dict(row)))

    def question(self, row: Row) -> None:
        values = {k: v for k, v in row.items() if k != "options"}
        self._conn.execute(insert(questions_table).values(values))
        for position, option in enumerate(row["options"]):
            self._conn.execute(
                insert(question_options_table).values(
                    question_id=row["id"], position=position, **option
                )
            )

    def evidence(self, row: Row) -> int:
        values = {name: row[name] for name in _EVIDENCE_FIELDS}
        stored = self._conn.execute(
            insert(evidence_table).values(representation=self._index, **values)
        ).lastrowid
        if confirmation := row["confirmation"]:
            self._conn.execute(
                insert(evidence_confirmations_table).values(
                    evidence_id=stored,
                    sha256=confirmation["sha256"],
                    page=confirmation["page"],
                )
            )
        if mark := row["not_found_at"]:
            self._conn.execute(insert(evidence_marks_table).values(evidence_id=stored, sha256=mark))
        return stored

    def cite_topic(self, topic_id: int, evidence_id: int, position: int, score: float) -> None:
        self._conn.execute(
            insert(topic_evidence_table).values(
                topic_id=topic_id, evidence_id=evidence_id, position=position, score=score
            )
        )

    def cite_question(self, question_id: int, evidence_id: int, position: int) -> None:
        self._conn.execute(
            insert(question_evidence_table).values(
                question_id=question_id, evidence_id=evidence_id, position=position
            )
        )

    def highest_id(self, table: Numbered, value: int) -> None:
        # The table has no unique column, and no row until the first insert.
        self._conn.execute(text("DELETE FROM sqlite_sequence WHERE name = :name"), {"name": table})
        self._conn.execute(
            text("INSERT INTO sqlite_sequence (name, seq) VALUES (:name, :seq)"),
            {"name": table, "seq": value},
        )


class SqlTransferStore:
    def __init__(self, database: SubjectDatabase) -> None:
        self._database = database

    def at(self, home: Path) -> "SqlTransferStore":
        return SqlTransferStore(SubjectDatabase(home))

    async def dump(self, subject: str, work: Callable[[TransferSnapshot | None], _T]) -> _T:
        if not self._database.exists(subject):
            return await run_to_end(work, None)
        engine = self._database.engine(subject)

        def read() -> _T:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN")  # every file comes from one snapshot
                return work(_Snapshot(conn))

        return await run_to_end(read)

    async def load(
        self, subject: str, work: Callable[[TransferWriter], _T], index: str | None
    ) -> _T:
        engine = self._database.engine(subject)

        def write() -> _T:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                return work(_Writer(conn, index))

        return await run_to_end(write)
