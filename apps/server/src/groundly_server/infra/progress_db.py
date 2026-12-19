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
from sqlalchemy.exc import StatementError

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

    def engine(self, subject: str, *, create: bool = True) -> Engine:
        """Refused once the subject's manifest is gone, so a race with a removal never recreates
        the subject's folder."""
        if not (self._home / "subjects" / subject / "manifest.json").is_file():
            raise SubjectNotFound(subject)
        path = self._path(subject)
        engine = self._engines.get(subject)
        if engine is not None and path.is_file():  # a removed subject starts a fresh file
            return engine
        # Only initialization may create the file. Cached engines never recreate a path when
        # a delayed worker opens a connection after removal.
        initializer = sqlite_engine(
            path, foreign_keys=True, existing=not create, hide_parameters=True
        )
        try:
            with initializer.begin() as conn:
                # The write lock comes before the version is read, so two openers create in turn.
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                version = conn.exec_driver_sql("PRAGMA user_version").scalar() or 0
                if version > SCHEMA_VERSION:
                    raise StoreTooNew(path.name, version)
                if version < SCHEMA_VERSION:
                    metadata.create_all(conn)
                    conn.exec_driver_sql(f"PRAGMA user_version = {SCHEMA_VERSION}")
        except (StatementError, sqlite3.DatabaseError) as error:
            raise progress_error(error) from None
        finally:
            initializer.dispose()
        engine = sqlite_engine(path, foreign_keys=True, existing=True, hide_parameters=True)
        self._engines[subject] = engine
        return engine


def progress_error(error: StatementError | sqlite3.DatabaseError) -> ProgressUnreadable:
    """Never include SQL, parameters or SQLite's potentially private error text."""
    original = error.orig if isinstance(error, StatementError) else error
    code = getattr(original, "sqlite_errorcode", 0) & 0xFF
    if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
        return ProgressUnreadable()
    if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return ProgressUnreadable(reason="is busy — try again")
    return ProgressUnreadable(reason="could not be read or written")
