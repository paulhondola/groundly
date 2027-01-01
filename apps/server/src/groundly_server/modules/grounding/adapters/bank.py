"""Reads of the question bank for another module. Nothing here writes."""

from collections.abc import Sequence

from sqlalchemy import select, text

from groundly_server.infra.db import run_unit_of_work
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    created_at,
    index_name,
    question_evidence_table,
    question_options_table,
    questions_table,
)
from groundly_server.modules.grounding.adapters.evidence import evidence_by_owner
from groundly_server.modules.grounding.adapters.topics import read_map
from groundly_server.modules.grounding.domain import Option, StoredQuestion, Topic

_questions = questions_table.c
_options = question_options_table.c


class SqlBankStore:
    def __init__(self, database: SubjectDatabase) -> None:
        self._database = database

    async def overview(self, subject: str) -> tuple[str | None, list[Topic]]:
        if not self._database.exists(subject):
            return None, []
        engine = self._database.engine(subject)

        def work(_check) -> tuple[str | None, list[Topic]]:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN")  # the marker and the map come from one snapshot
                return created_at(conn), read_map(conn)

        return await run_unit_of_work(work)

    async def highest_topic(self, subject: str) -> int:
        if not self._database.exists(subject):
            return 0
        engine = self._database.engine(subject)

        def work(_check) -> int:
            query = text("SELECT seq FROM sqlite_sequence WHERE name = 'topics'")
            with engine.connect() as conn:
                return conn.execute(query).scalar() or 0

        return await run_unit_of_work(work)

    async def questions(
        self, subject: str, ids: Sequence[int], *, include_sources: bool
    ) -> tuple[str | None, dict[int, StoredQuestion]]:
        if not self._database.exists(subject):
            return None, {}
        engine = self._database.engine(subject)
        wanted = sorted(set(ids))

        def work(_check) -> tuple[str | None, dict[int, StoredQuestion]]:
            with engine.begin() as conn:
                conn.exec_driver_sql("BEGIN")
                marker = created_at(conn)
                if not wanted:
                    return marker, {}
                rows = conn.execute(select(questions_table).where(_questions.id.in_(wanted))).all()
                found = {r.id for r in rows}
                options: dict[int, list[Option]] = {}
                for o in conn.execute(
                    select(question_options_table)
                    .where(_options.question_id.in_(found))
                    .order_by(_options.question_id, _options.position)
                ):
                    options.setdefault(o.question_id, []).append(Option(o.text, o.correct))
                sources = (
                    evidence_by_owner(
                        conn, question_evidence_table, "question_id", index_name(conn), found
                    )
                    if include_sources
                    else {}
                )
                return marker, {
                    r.id: StoredQuestion(
                        r.id,
                        r.topic_id,
                        r.kind,
                        r.stem,
                        r.code,
                        tuple(options.get(r.id, ())),
                        r.reference_answer,
                        tuple(sources.get(r.id, ())),
                    )
                    for r in rows
                }

        return await run_unit_of_work(work)
