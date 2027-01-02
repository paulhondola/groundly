"""Which citations have no handle that counts in an index, and what a lookup stores of them."""

from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import Connection, Select, and_, delete, not_, or_, select
from sqlalchemy.dialects.sqlite import insert

from groundly_server.infra.db import run_unit_of_work
from groundly_server.infra.subject_db import (
    SubjectDatabase,
    current_outcome_of,
    evidence_confirmations_table,
    evidence_handles_table,
    evidence_marks_table,
    evidence_table,
    index_outcomes_table,
    materials_table,
)
from groundly_server.modules.grounding.adapters.evidence import COUNTING, SAME_FILE
from groundly_server.modules.grounding.domain import (
    NOT_FOUND,
    Found,
    LookupFile,
    Wanted,
    standing,
)

_evidence = evidence_table.c
_confirmed = evidence_confirmations_table.c
_handles = evidence_handles_table.c
_marks = evidence_marks_table.c
_materials = materials_table.c
_outcomes = index_outcomes_table.c


def _wanted(index: str, *columns) -> Select:
    """The citations of searchable files that are changed, or lack a handle that counts."""
    # `evidence_state`'s rule, for a file that is there.
    current = or_(
        _confirmed.sha256.is_not_distinct_from(_materials.sha256),
        and_(
            _evidence.sha256 == _materials.sha256,
            _marks.sha256.is_distinct_from(_materials.sha256),
            _confirmed.sha256.is_distinct_from(NOT_FOUND),
        ),
    )
    return (
        select(*columns)
        .select_from(
            evidence_table.join(materials_table, SAME_FILE)
            .join(index_outcomes_table, current_outcome_of(index))
            .outerjoin(evidence_confirmations_table)
            .outerjoin(evidence_marks_table)
            .outerjoin(evidence_handles_table, COUNTING)
        )
        .where(
            _materials.available,
            _outcomes.status == "indexed",
            not_(and_(_handles.evidence_id.is_not(None), current)),
        )
    )


def _through(file: LookupFile):
    """The file is still the one, searchable through the same outcome."""
    return and_(
        _materials.source == file.source,
        _materials.relative_path == file.relative_path,
        _materials.sha256 == file.sha256,
        _outcomes.indexed_at == file.indexed_at,
    )


class SqlCitationStore:
    def __init__(self, database: SubjectDatabase) -> None:
        self._database = database

    def at(self, home: Path) -> "SqlCitationStore":
        return SqlCitationStore(SubjectDatabase(home))

    async def files(self, subject: str, index: str) -> list[LookupFile]:
        if not self._database.exists(subject):
            return []
        engine = self._database.engine(subject)
        query = (
            _wanted(
                index,
                _materials.source,
                _materials.relative_path,
                _materials.sha256,
                _outcomes.indexed_at,
            )
            .distinct()
            .order_by(_materials.source, _materials.relative_path)
        )

        def work(_check) -> list[LookupFile]:
            with engine.connect() as conn:
                return [LookupFile(*row) for row in conn.execute(query)]

        return await run_unit_of_work(work)

    async def wanted(
        self, subject: str, index: str, file: LookupFile, after: int, limit: int
    ) -> list[Wanted]:
        engine = self._database.engine(subject)
        query = (
            _wanted(
                index,
                _evidence.id,
                _evidence.handle,
                _evidence.sha256,
                _evidence.page,
                _evidence.text,
                _confirmed.sha256.label("confirmed_sha256"),
                _confirmed.page.label("confirmed_page"),
                _marks.sha256.label("marked_sha256"),
            )
            .where(_through(file), _evidence.id > after)
            .order_by(_evidence.id)
            .limit(limit)
        )

        def work(_check) -> list[Wanted]:
            found = []
            with engine.connect() as conn:
                for row in conn.execute(query):
                    state, page = standing(
                        row.sha256,
                        row.page,
                        row.confirmed_sha256,
                        row.confirmed_page,
                        file.sha256,
                        row.marked_sha256,
                    )
                    current = state == "current"
                    # Rule 3 of `evidence_state` decided.
                    marked = row.marked_sha256 == file.sha256 and row.confirmed_sha256 not in (
                        NOT_FOUND,
                        file.sha256,
                    )
                    own_page = current or row.sha256 == file.sha256
                    found.append(
                        Wanted(row.id, row.handle, page, row.text, current, own_page, marked)
                    )
            return found

        return await run_unit_of_work(work)

    async def store(
        self, subject: str, index: str, file: LookupFile, answers: Sequence[Found]
    ) -> None:
        engine = self._database.engine(subject)

        def work(check) -> None:
            with engine.begin() as conn:
                # The write lock comes before anything is read, so what is checked here still
                # holds at the commit.
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                # A scan that finds an edit keeps the old outcome, so the material is asked too.
                searchable = select(_materials.id).select_from(
                    materials_table.join(index_outcomes_table, current_outcome_of(index))
                )
                where = (_through(file), _materials.available, _outcomes.status == "indexed")
                if conn.execute(searchable.where(*where)).first() is None:
                    return
                for answer in answers:
                    _store(conn, index, file, answer)
                check()

        await run_unit_of_work(work)


def _store(conn: Connection, index: str, file: LookupFile, answer: Found) -> None:
    # By key, never by row id: a map stored since the citations were read may have dropped this
    # one and given its row id to another.
    row = conn.execute(
        select(
            _evidence.id,
            _evidence.sha256,
            _evidence.page,
            _confirmed.sha256.label("confirmed_sha256"),
            _confirmed.page.label("confirmed_page"),
            _marks.sha256.label("marked_sha256"),
        )
        .select_from(
            evidence_table.outerjoin(evidence_confirmations_table).outerjoin(evidence_marks_table)
        )
        .where(
            _evidence.handle == answer.key,
            _evidence.source == file.source,
            _evidence.relative_path == file.relative_path,
        )
    ).first()
    if row is None:
        return
    if answer.mark:
        _confirm(conn, row.id, NOT_FOUND, None)
    elif answer.found:
        state, page = standing(
            row.sha256,
            row.page,
            row.confirmed_sha256,
            row.confirmed_page,
            file.sha256,
            row.marked_sha256,
        )
        if state == "current" and page != answer.page:
            return  # it became current meanwhile, and keeps its page
        own_revision = state != "current" and file.sha256 == row.sha256
        if own_revision and answer.page != row.page:
            return  # the text isn't on its own page, so it stays marked
        conn.execute(delete(evidence_marks_table).where(_marks.evidence_id == row.id))
        if own_revision:
            # A passage's own revision needs no confirmation, and `load` refuses one.
            conn.execute(
                delete(evidence_confirmations_table).where(
                    _confirmed.evidence_id == row.id, _confirmed.sha256 == NOT_FOUND
                )
            )
        elif state != "current":
            _confirm(conn, row.id, file.sha256, answer.page)
    if answer.handle is None:
        conn.execute(
            delete(evidence_handles_table).where(
                _handles.evidence_id == row.id, _handles.representation == index
            )
        )
        return
    handle = {"handle": answer.handle, "indexed_at": file.indexed_at}
    conn.execute(
        insert(evidence_handles_table)
        .values(evidence_id=row.id, representation=index, **handle)
        .on_conflict_do_update(index_elements=["evidence_id", "representation"], set_=handle)
    )


def _confirm(conn: Connection, evidence_id: int, sha256: str, page: int | None) -> None:
    confirmation = {"sha256": sha256, "page": page}
    conn.execute(
        insert(evidence_confirmations_table)
        .values(evidence_id=evidence_id, **confirmation)
        .on_conflict_do_update(index_elements=["evidence_id"], set_=confirmation)
    )
