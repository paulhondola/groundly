import asyncio
import threading

import pytest
from groundly_server.infra.db import run_unit_of_work, sqlite_engine
from sqlalchemy import text


def test_every_connection_is_wal_with_a_busy_timeout(tmp_path):
    with sqlite_engine(tmp_path / "x" / "s.db").connect() as c:
        assert c.execute(text("pragma journal_mode")).scalar() == "wal"
        assert c.execute(text("pragma busy_timeout")).scalar() == 5000


async def test_a_cancelled_unit_of_work_never_commits(tmp_path):
    engine = sqlite_engine(tmp_path / "s.db")
    with engine.begin() as c:
        c.execute(text("create table t (x int)"))
    reached, release = threading.Event(), threading.Event()

    def work(check):
        with engine.connect() as c:
            c.execute(text("insert into t values (1)"))
            reached.set()
            release.wait(5)
            check()
            c.commit()

    task = asyncio.create_task(run_unit_of_work(work))
    await asyncio.to_thread(reached.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    await asyncio.sleep(0.2)
    with engine.connect() as c:
        assert c.execute(text("select count(*) from t")).scalar() == 0


@pytest.mark.parametrize("on", [False, True])
def test_foreign_keys_are_on_only_when_asked(tmp_path, on):
    engine = sqlite_engine(tmp_path / "s.db", foreign_keys=on)
    with engine.connect() as c:
        assert c.execute(text("pragma foreign_keys")).scalar() == int(on)
