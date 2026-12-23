"""SQLite engines and units of work. Every connection runs in WAL with a busy timeout, and a
unit of work never commits after the request that started it was cancelled."""

import asyncio
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.pool import NullPool

from groundly_server.infra.withdrawal import withdrawn

T = TypeVar("T")


class Cancelled(Exception):
    """The request that started this unit of work was cancelled before it committed."""


def sqlite_engine(
    path: Path, *, foreign_keys: bool = False, existing: bool = False, hide_parameters: bool = False
) -> Engine:
    if existing:
        engine = create_engine(
            "sqlite://",
            creator=lambda: sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True),
            poolclass=NullPool,
            hide_parameters=hide_parameters,
        )
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            f"sqlite:///{path}", poolclass=NullPool, hide_parameters=hide_parameters
        )

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        if foreign_keys:
            cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


async def run_unit_of_work(work: Callable[[Callable[[], None]], T]) -> T:
    """Run `work(check)` on a worker thread. Cancelling the awaiting task cannot stop the thread,
    so it sets a flag instead and `check()` raises Cancelled: `work` calls it immediately before
    `session.commit()`. A withdrawn request is refused the same way."""
    cancelled = threading.Event()

    def check() -> None:
        given_up = withdrawn.get()  # to_thread runs `work` in a copy of the context
        if cancelled.is_set() or (given_up is not None and given_up.is_set()):
            raise Cancelled()

    try:
        return await asyncio.to_thread(work, check)
    except asyncio.CancelledError:
        cancelled.set()
        raise
