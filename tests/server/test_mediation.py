import sqlite3
from dataclasses import dataclass

import pytest
from groundly_server.infra.mediation import build_mediator
from groundly_telemetry import setup_tracing, shutdown_tracing
from mediary import notification
from mediary.cqrs import Command, command


@command
@dataclass(frozen=True)
class Explode(Command[int]):
    path: str


async def explode(cmd: Explode) -> int:
    raise FileNotFoundError(f"cannot open {cmd.path}")


@notification
@dataclass(frozen=True)
class Happened:
    n: int


async def bad_subscriber(event: Happened) -> None:
    raise RuntimeError("subscriber broke")


async def test_a_failed_operation_never_puts_its_message_in_a_trace(tmp_path):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    m = build_mediator(lambda m: m.register(Explode, explode))
    with pytest.raises(FileNotFoundError):
        await m.send(Explode("/Users/someone/private/Secret Notes.pdf"))
    shutdown_tracing()
    rows = sqlite3.connect(db).execute("select name, status, attributes from spans").fetchall()
    assert rows and rows[0][0] == "Explode"
    assert "FileNotFoundError" in rows[0][1]
    assert "Secret Notes" not in repr(rows) and "/Users/someone" not in repr(rows)


async def test_a_raising_subscriber_never_fails_the_publisher():
    m = build_mediator(lambda m: m.register(Happened, bad_subscriber))
    await m.publish(Happened(1))
