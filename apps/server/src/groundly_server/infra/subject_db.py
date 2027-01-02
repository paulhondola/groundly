"""subject.db has one owner: its engine, tables, version and upgrade. Modules map their own rows
onto these tables. It holds what cannot be rebuilt from the sources, so an earlier file is
upgraded in place, never rebuilt."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from groundly_contracts.paths import UNSHOWN_CAUSE, without_path
from groundly_contracts.rag import DEFAULT_INDEX
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    ColumnElement,
    Connection,
    Engine,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    and_,
    delete,
    or_,
    select,
    update,
)
from sqlalchemy.exc import SQLAlchemyError

from groundly_server.infra.db import sqlite_engine
from groundly_server.modules.subjects import CourseIndex, StoreTooNew, SubjectNotFound

SCHEMA_VERSION = 8

metadata = MetaData()
subject_table = Table(
    "subject",
    metadata,
    Column("name", Text, primary_key=True),
    Column("created_at", Text, nullable=False),
)
# What the last scans know of each file. `available` means the last recorded scan found it.
materials_table = Table(
    "materials",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("source", Text, nullable=False),
    Column("relative_path", Text, nullable=False),
    Column("sha256", Text, nullable=False),
    Column("size", Integer, nullable=False),
    Column("mtime_ns", Integer, nullable=False),
    Column("available", Boolean, nullable=False),
    UniqueConstraint("source", "relative_path"),
)
# What an index did with one material, at the revision it did it.
index_outcomes_table = Table(
    "index_outcomes",
    metadata,
    Column(
        "material_id", Integer, ForeignKey("materials.id", ondelete="CASCADE"), primary_key=True
    ),
    Column("representation", Text, primary_key=True),
    Column("sha256", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("pages", Integer),
    Column("chunks", Integer, nullable=False),
    Column("error", Text),
    Column("indexed_at", Text, nullable=False),
    CheckConstraint("status IN ('indexed','failed','skipped')", name="outcome_status"),
)


# Join conditions. The representation belongs in ON: in a WHERE it would drop materials that
# have no outcome.
def outcome_of(index: str) -> ColumnElement[bool]:
    return and_(
        index_outcomes_table.c.material_id == materials_table.c.id,
        index_outcomes_table.c.representation == index,
    )


def current_outcome_of(index: str) -> ColumnElement[bool]:
    """The outcome of the file's present revision."""
    return and_(outcome_of(index), index_outcomes_table.c.sha256 == materials_table.c.sha256)


# The course's indexes. A recorded index is one with a row; at most one is active.
indexes_table = Table(
    "indexes",
    metadata,
    Column("name", Text, primary_key=True),
    Column("title", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    Column("active", Boolean, nullable=False),
)
Index(
    "ix_indexes_active",
    indexes_table.c.active,
    unique=True,
    sqlite_where=indexes_table.c.active,
)
topics_table = Table(
    "topics",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("parent_id", Integer, ForeignKey("topics.id", ondelete="CASCADE")),
    Column("position", Integer, nullable=False),
    Column("title", Text, nullable=False),
    Column("summary", Text, nullable=False),
    sqlite_autoincrement=True,  # a deleted topic's id is never given to another
)
evidence_table = Table(
    "evidence",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("handle", Text, nullable=False, unique=True),
    Column("source", Text, nullable=False),
    Column("relative_path", Text, nullable=False),
    Column("sha256", Text, nullable=False),
    Column("page", Integer),
    Column("heading_path", Text),
    Column("text", Text, nullable=False),
    Column("representation", Text, nullable=False),
    Column("profile", Text, nullable=False),
    Column("created_at", Text, nullable=False),
)
evidence_confirmations_table = Table(
    "evidence_confirmations",
    metadata,
    Column("evidence_id", Integer, ForeignKey("evidence.id", ondelete="CASCADE"), primary_key=True),
    Column("sha256", Text, nullable=False),
    Column("page", Integer),
)
# The handle a citation's passage has in one index. It counts only while the file's outcome there
# is the one written at `indexed_at`, so no scan has to delete it.
evidence_handles_table = Table(
    "evidence_handles",
    metadata,
    Column("evidence_id", Integer, ForeignKey("evidence.id", ondelete="CASCADE"), primary_key=True),
    Column(
        "representation", Text, ForeignKey("indexes.name", ondelete="CASCADE"), primary_key=True
    ),
    Column("handle", Text, nullable=False),
    Column("indexed_at", Text, nullable=False),
)
# The revision at which a citation's text wasn't found in an index. Only an import stores one.
evidence_marks_table = Table(
    "evidence_marks",
    metadata,
    Column("evidence_id", Integer, ForeignKey("evidence.id", ondelete="CASCADE"), primary_key=True),
    Column("sha256", Text, nullable=False),
)
topic_evidence_table = Table(
    "topic_evidence",
    metadata,
    Column("topic_id", Integer, ForeignKey("topics.id", ondelete="CASCADE"), primary_key=True),
    Column(
        "evidence_id", Integer, ForeignKey("evidence.id", ondelete="RESTRICT"), primary_key=True
    ),
    Column("position", Integer, nullable=False),
    Column("score", Float, nullable=False),
)
questions_table = Table(
    "questions",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("topic_id", Integer, ForeignKey("topics.id", ondelete="RESTRICT"), nullable=False),
    Column("kind", Text, nullable=False),
    Column("stem", Text, nullable=False),
    Column("code", Text),
    Column("reference_answer", Text),
    Column("created_at", Text, nullable=False),
    CheckConstraint("kind IN ('single','multiple','open')", name="question_kind"),
    Index("ix_questions_topic_id", "topic_id"),
    sqlite_autoincrement=True,  # Phase 7's answers refer to ids, so none is given twice
)
question_options_table = Table(
    "question_options",
    metadata,
    Column(
        "question_id", Integer, ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True
    ),
    Column("position", Integer, primary_key=True),
    Column("text", Text, nullable=False),
    Column("correct", Boolean, nullable=False),
)
question_evidence_table = Table(
    "question_evidence",
    metadata,
    Column(
        "question_id", Integer, ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True
    ),
    Column(
        "evidence_id", Integer, ForeignKey("evidence.id", ondelete="RESTRICT"), primary_key=True
    ),
    Column("position", Integer, nullable=False),
)
# Deleting a snapshot checks this table by evidence, which the primary key cannot serve.
question_evidence_index = Index(
    "ix_question_evidence_evidence_id", question_evidence_table.c.evidence_id
)


def created_at(conn: Connection) -> str:
    """When the subject's database was created: it changes if the subject is removed and made again."""
    return conn.execute(select(subject_table.c.created_at)).scalar_one()


def marker_at(folder: Path) -> str | None:
    """`created_at` of the subject.db in `folder`; None when it is missing or cannot be read as
    one. Creates and upgrades nothing, and leaves no connection open: the folder is renamed next."""
    path = folder / "subject.db"
    try:
        if not path.is_file():
            return None
        engine = sqlite_engine(path, existing=True)
        try:
            with engine.connect() as conn:
                marker = created_at(conn)
        finally:
            engine.dispose()
    except (OSError, sqlite3.Error, SQLAlchemyError):
        return None
    return marker if isinstance(marker, str) else None


def course_index(conn: Connection) -> CourseIndex | None:
    """The active index, else the recorded one."""
    columns = indexes_table.c
    row = conn.execute(
        select(columns.name, columns.title, columns.active).order_by(columns.active.desc()).limit(1)
    ).first()
    return None if row is None else CourseIndex(row.name, row.title, row.active)


def index_name(conn: Connection) -> str:
    """The name of the course's index, which every course has, also before it is recorded."""
    found = course_index(conn)
    return DEFAULT_INDEX if found is None else found.name


def activate(conn: Connection, index: str) -> None:
    """Makes the recorded `index` active once the course holds an `indexed` outcome of it, at any
    revision, or any stored evidence. An active index is never changed here: only a switch does
    that. Nothing else decides activity."""
    others = indexes_table.alias()
    indexed = select(index_outcomes_table.c.material_id).where(
        index_outcomes_table.c.representation == index,
        index_outcomes_table.c.status == "indexed",
    )
    conn.execute(
        update(indexes_table)
        .where(
            indexes_table.c.name == index,
            ~select(others.c.name).where(others.c.active).exists(),
            or_(indexed.exists(), select(evidence_table.c.id).exists()),
        )
        .values(active=True)
    )


def index_lost(conn: Connection, index: str) -> bool:
    """`index` isn't active and holds no outcome: it was deleted, a deletion of it has begun, or it
    never held anything. Only a reader that got something from it before can tell which."""
    columns, outcomes = indexes_table.c, index_outcomes_table.c
    active = select(columns.name).where(columns.name == index, columns.active)
    held = select(outcomes.material_id).where(outcomes.representation == index)
    return not conn.scalar(select(or_(active.exists(), held.exists())))


def clear_index(conn: Connection, index: str) -> None:
    """Drops what every module stored for `index`. Its row stays."""
    conn.execute(delete(index_outcomes_table).where(index_outcomes_table.c.representation == index))
    conn.execute(
        delete(evidence_handles_table).where(evidence_handles_table.c.representation == index)
    )


def _split_materials(conn: Connection) -> None:
    """Each row of `materials_old` keeps its id, and its result becomes its outcome at the
    row's revision. An earlier build stored causes as they were raised: one that holds a path
    on this computer is replaced. The old table goes last: dropping it first would lose both."""
    conn.exec_driver_sql(
        "INSERT INTO materials (id, source, relative_path, sha256, size, mtime_ns, available) "
        "SELECT id, source, relative_path, sha256, size, mtime_ns, available FROM materials_old"
    )
    conn.exec_driver_sql(
        "INSERT INTO index_outcomes "
        "(material_id, representation, sha256, status, pages, chunks, error, indexed_at) "
        "SELECT id, ?, sha256, status, pages, chunks, error, indexed_at FROM materials_old",
        (DEFAULT_INDEX,),
    )
    causes = conn.exec_driver_sql(
        "SELECT id, error FROM materials_old WHERE error IS NOT NULL"
    ).all()
    for material_id, error in causes:
        cause = without_path(error, UNSHOWN_CAUSE)
        if cause != error:
            conn.exec_driver_sql(
                "UPDATE index_outcomes SET error = ? WHERE material_id = ?", (cause, material_id)
            )
    conn.exec_driver_sql("DROP TABLE materials_old")


def _file_handles(conn: Connection) -> None:
    """Files the handles shown before there was a table for them under the course's index, at
    each file's present revision, and drops the confirmations' own column."""
    columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(evidence_confirmations)")}
    confirmed = (
        "WHEN c.sha256 = m.sha256 AND c.handle IS NOT NULL THEN c.handle"
        if "handle" in columns  # schemas 1 and 2 kept none
        else ""
    )
    if (index := course_index(conn)) is not None:
        conn.exec_driver_sql(
            "INSERT INTO evidence_handles (evidence_id, representation, handle, indexed_at) "
            "SELECT id, ?, handle, indexed_at FROM ("
            f"SELECT e.id AS id, CASE {confirmed} WHEN e.sha256 = m.sha256 THEN e.handle END "
            "AS handle, o.indexed_at AS indexed_at FROM evidence e "
            "JOIN materials m ON m.source = e.source AND m.relative_path = e.relative_path "
            "JOIN index_outcomes o ON o.material_id = m.id AND o.representation = ? "
            "AND o.sha256 = m.sha256 AND o.status = 'indexed' "
            "LEFT JOIN evidence_confirmations c ON c.evidence_id = e.id "
            "WHERE m.available) WHERE handle IS NOT NULL",
            (index.name, index.name),
        )
    if "handle" in columns:
        conn.exec_driver_sql("ALTER TABLE evidence_confirmations DROP COLUMN handle")


class SubjectDatabase:
    def __init__(self, home: Path) -> None:
        self._home = home
        self._engines: dict[str, Engine] = {}

    def _path(self, subject: str) -> Path:
        return self._home / "subjects" / subject / "subject.db"

    def exists(self, subject: str) -> bool:
        return self._path(subject).is_file()

    def engine(self, subject: str) -> Engine:
        """Refused once the subject's manifest is gone: a job that races a removal fails by name
        and never recreates the subject's folder."""
        if not (self._home / "subjects" / subject / "manifest.json").is_file():
            raise SubjectNotFound(subject)
        path = self._path(subject)
        engine = self._engines.get(subject)
        if engine is not None and path.is_file():  # a removed subject starts a fresh db
            return engine
        engine = sqlite_engine(path, foreign_keys=True)
        with engine.begin() as conn:
            # The write lock comes before the version is read, so two openers upgrade in turn,
            # and pysqlite would otherwise commit each CREATE TABLE on its own.
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            version = conn.exec_driver_sql("PRAGMA user_version").scalar() or 0
            if version > SCHEMA_VERSION:
                raise StoreTooNew(path.name, version)
            if version < SCHEMA_VERSION:
                # Renamed, not altered: SQLite can't drop a column that a check names.
                if 0 < version < 5:
                    conn.exec_driver_sql("ALTER TABLE materials RENAME TO materials_old")
                metadata.create_all(conn)  # adds only the missing tables, with their indexes
                if version == 3:
                    question_evidence_index.create(conn)
                if 0 < version < 5:
                    _split_materials(conn)
                if 0 < version < 6:  # every file without indexes was built with the one there was
                    conn.execute(
                        indexes_table.insert().values(
                            name=DEFAULT_INDEX,
                            title="Standard",
                            created_at=created_at(conn),
                            active=False,
                        )
                    )
                    activate(conn, DEFAULT_INDEX)
                if 0 < version < 7:
                    _file_handles(conn)
                if version == 0:
                    conn.execute(
                        subject_table.insert().values(
                            name=subject, created_at=datetime.now(UTC).isoformat()
                        )
                    )
                conn.exec_driver_sql(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._engines[subject] = engine
        return engine
