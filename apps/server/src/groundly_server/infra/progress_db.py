"""progress.db has one owner: its engine, tables and version. Only the `practice` module maps
rows onto these tables. It holds the student's answers, so it is never rebuilt."""

import sqlite3
from pathlib import Path

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Engine,
    ForeignKey,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.exc import DatabaseError, OperationalError

from groundly_server.infra.db import sqlite_engine
from groundly_server.modules.practice import ProgressUnreadable
from groundly_server.modules.subjects import StoreTooNew, SubjectNotFound

SCHEMA_VERSION = 1

metadata = MetaData()
attempts_table = Table(
    "attempts",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("token", Text, nullable=False, unique=True),
    Column("submitted_at", Text, nullable=False),
    Column("scope_topic_id", Integer),
    Column("drawn", Integer, nullable=False),
    sqlite_autoincrement=True,  # order follows ids, never the clock
)
answers_table = Table(
    "answers",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("attempt_id", Integer, ForeignKey("attempts.id", ondelete="CASCADE"), nullable=False),
    Column("position", Integer, nullable=False),
    Column("question_id", Integer, nullable=False),
    Column("topic_id", Integer, nullable=False),
    Column("kind", Text, nullable=False),
    Column("response", Text, nullable=False),  # JSON
    Column("correct", Boolean),
    Column("comment", Text),
    Column("reviewed_at", Text),
    UniqueConstraint("attempt_id", "position"),
    CheckConstraint("kind IN ('single','multiple','open')", name="answer_kind"),
    sqlite_autoincrement=True,
)


class ProgressDatabase:
    def __init__(self, home: Path) -> None:
        self._home = home
        self._engines: dict[str, Engine] = {}

    def _path(self, subject: str) -> Path:
        return self._home / "subjects" / subject / "progress.db"

    def exists(self, subject: str) -> bool:
        return self._path(subject).is_file()

    def engine(self, subject: str) -> Engine:
        """Refused once the subject's manifest is gone, so a race with a removal never recreates
        the subject's folder."""
        if not (self._home / "subjects" / subject / "manifest.json").is_file():
            raise SubjectNotFound(subject)
        path = self._path(subject)
        engine = self._engines.get(subject)
        if engine is not None and path.is_file():  # a removed subject starts a fresh file
            return engine
        engine = sqlite_engine(path, foreign_keys=True)
        try:
            with engine.begin() as conn:
                # The write lock comes before the version is read, so two openers create in turn.
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                version = conn.exec_driver_sql("PRAGMA user_version").scalar() or 0
                if version > SCHEMA_VERSION:
                    raise StoreTooNew(path.name, version)
                if version < SCHEMA_VERSION:
                    metadata.create_all(conn)
                    conn.exec_driver_sql(f"PRAGMA user_version = {SCHEMA_VERSION}")
        except (DatabaseError, sqlite3.DatabaseError) as error:
            if isinstance(error, (OperationalError, sqlite3.OperationalError)):
                raise  # a lock is not damage
            raise ProgressUnreadable(path.name) from error
        self._engines[subject] = engine
        return engine
