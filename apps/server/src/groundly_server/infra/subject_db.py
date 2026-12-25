"""subject.db has one owner: its engine, tables, version and upgrade. Modules map their own rows
onto these tables. It holds what cannot be rebuilt from the sources, so an earlier file is
upgraded in place, never rebuilt."""

from datetime import UTC, datetime
from pathlib import Path

from groundly_contracts.paths import without_path
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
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
    select,
)

from groundly_server.infra.db import sqlite_engine
from groundly_server.modules.subjects import StoreTooNew, SubjectNotFound

SCHEMA_VERSION = 5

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
REPRESENTATION = "default"
# Join conditions. The representation belongs in ON: in a WHERE it would drop materials that
# have no outcome.
OUTCOME = and_(
    index_outcomes_table.c.material_id == materials_table.c.id,
    index_outcomes_table.c.representation == REPRESENTATION,
)
CURRENT_OUTCOME = and_(OUTCOME, index_outcomes_table.c.sha256 == materials_table.c.sha256)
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
    Column("handle", Text),  # the passage's handle in the confirmed revision; null from schema 2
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

_OLD_CAUSE = (
    "an earlier version of Groundly recorded no cause that can be shown — index the subject again"
)


def created_at(conn: Connection) -> str:
    """When the subject's database was created: it changes if the subject is removed and made again."""
    return conn.execute(select(subject_table.c.created_at)).scalar_one()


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
        (REPRESENTATION,),
    )
    causes = conn.exec_driver_sql(
        "SELECT id, error FROM materials_old WHERE error IS NOT NULL"
    ).all()
    for material_id, error in causes:
        cause = without_path(error, _OLD_CAUSE)
        if cause != error:
            conn.exec_driver_sql(
                "UPDATE index_outcomes SET error = ? WHERE material_id = ?", (cause, material_id)
            )
    conn.exec_driver_sql("DROP TABLE materials_old")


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
                if version == 2:  # create_all leaves an existing table as it is
                    conn.exec_driver_sql(
                        "ALTER TABLE evidence_confirmations ADD COLUMN handle TEXT"
                    )
                # Renamed, not altered: SQLite can't drop a column that a check names.
                if version > 0:
                    conn.exec_driver_sql("ALTER TABLE materials RENAME TO materials_old")
                metadata.create_all(conn)  # adds only the missing tables, with their indexes
                if version == 3:
                    question_evidence_index.create(conn)
                if version > 0:
                    _split_materials(conn)
                if version == 0:
                    conn.execute(
                        subject_table.insert().values(
                            name=subject, created_at=datetime.now(UTC).isoformat()
                        )
                    )
                conn.exec_driver_sql(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._engines[subject] = engine
        return engine
