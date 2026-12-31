"""progress.db: the student's attempts, stored whole or not at all."""

import asyncio
import sqlite3
import threading

import pytest
from groundly_contracts.ids import CourseId
from groundly_server.infra.progress_db import (
    SCHEMA_VERSION,
    ProgressDatabase,
    answers_table,
    attempts_table,
)
from groundly_server.modules.practice import (
    NewAnswer,
    ProgressUnreadable,
    Review,
    ReviewRefused,
)
from groundly_server.modules.practice import adapters as practice_adapters
from groundly_server.modules.practice.adapters import SqlAttemptStore
from groundly_server.modules.subjects import Manifest, StoreTooNew, SubjectNotFound
from groundly_server.modules.subjects.adapters import FileRegistry
from sqlalchemy import select, update


@pytest.fixture
def database(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    return ProgressDatabase(tmp_path)


@pytest.fixture
def store(database):
    return SqlAttemptStore(database)


def _file(tmp_path):
    return tmp_path / "subjects" / "os" / "progress.db"


def _review(number, correct, comment):
    """The store reads only the number: its caller has checked the tag."""
    return Review(CourseId(number, "abcd"), correct, comment)


def _choice(question_id=1, response=(0,), correct=True):
    return NewAnswer(question_id, 1, "single", response, correct)


def _open(question_id=2, text="Răspuns"):
    return NewAnswer(question_id, 1, "open", text, None)


def _rows(database):
    with database.engine("os").connect() as conn:
        return (
            conn.execute(select(attempts_table)).all(),
            conn.execute(select(answers_table)).all(),
        )


async def test_the_first_attempt_creates_the_file_and_reading_never_does(tmp_path, database, store):
    assert await store.read("os") == []
    assert await store.find("os", "t1") is None
    assert not _file(tmp_path).exists()
    await store.add("os", "t1", None, 1, [_choice()])
    with sqlite3.connect(_file(tmp_path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
        assert conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)
    with database.engine("os").connect() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar() == 5000


async def test_an_attempt_round_trips_choice_and_open_answers(store):
    answers = [
        _choice(1, (2,), True),
        NewAnswer(3, 4, "multiple", (3, 0, 1), False),
        _open(2, "Ă ș ț\nrând doi 😀"),
    ]
    attempt_id = await store.add("os", "t1", None, 7, answers)  # drawn > answered
    [attempt] = await store.read("os")
    assert (attempt.id, attempt.scope_topic_id, attempt.drawn) == (attempt_id, None, 7)
    assert [
        (a.question_id, a.topic_id, a.kind, a.response, a.correct) for a in attempt.answers
    ] == [(a.question_id, a.topic_id, a.kind, a.response, a.correct) for a in answers]
    assert all(a.comment is None for a in attempt.answers)
    await store.add("os", "t2", 5, 1, [_choice()])
    assert (await store.read("os"))[1].scope_topic_id == 5


async def test_attempts_and_answers_keep_the_order_they_were_stored_in(database, store):
    await store.add("os", "t1", None, 3, [_choice(9), _choice(3), _choice(5)])
    await store.add("os", "t2", None, 1, [_choice(1)])
    with database.engine("os").begin() as conn:  # the clock moved back
        conn.execute(
            update(attempts_table)
            .where(attempts_table.c.token == "t2")
            .values(submitted_at="1999-01-01T00:00:00+00:00")
        )
    attempts = await store.read("os")
    assert [a.id for a in attempts] == sorted(a.id for a in attempts)
    assert attempts[1].submitted_at < attempts[0].submitted_at
    assert [a.question_id for a in attempts[0].answers] == [9, 3, 5]


async def test_one_token_is_one_attempt(tmp_path, database, store):
    first = await store.add("os", "t1", None, 1, [_choice(1)])
    again = await store.add("os", "t1", None, 1, [_choice(2)])
    assert again == first
    assert await store.find("os", "t1") == first

    other = SqlAttemptStore(ProgressDatabase(tmp_path))
    ids = await asyncio.gather(
        store.add("os", "t2", None, 1, [_choice(3)]), other.add("os", "t2", None, 1, [_choice(4)])
    )
    assert ids[0] == ids[1]
    attempts, answers = _rows(database)
    assert len(attempts) == 2 and len(answers) == 2
    assert len({a.question_id for a in answers if a.attempt_id == ids[0]}) == 1


async def _cancel_before_commit(monkeypatch, call):
    reached, release = threading.Event(), threading.Event()
    real = practice_adapters.run_unit_of_work

    async def paused(work):
        def held(check):
            def wait_then_check():
                reached.set()
                release.wait(5)
                check()

            return work(wait_then_check)

        return await real(held)

    monkeypatch.setattr(practice_adapters, "run_unit_of_work", paused)
    task = asyncio.create_task(call)
    assert await asyncio.to_thread(reached.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    await asyncio.sleep(0.2)  # the thread finishes and rolls back


async def test_a_cancelled_add_stores_nothing(database, store, monkeypatch):
    await store.add("os", "t0", None, 1, [_choice()])
    before = _rows(database)
    await _cancel_before_commit(monkeypatch, store.add("os", "t1", None, 1, [_choice(8), _open(9)]))
    assert _rows(database) == before


async def test_reviews_are_all_or_none(database, store):
    await store.add("os", "t1", None, 3, [_choice(), _open(2), _open(3)])
    [attempt] = await store.read("os")
    choice, first, second = (a.id for a in attempt.answers)
    await store.record("os", [_review(first, True, "Bine")])
    before = _rows(database)

    for bad, reason in (
        (999, "unknown_answer_id"),
        (choice, "unknown_answer_id"),
        (first, "already_reviewed"),
    ):
        with pytest.raises(ReviewRefused) as refused:
            await store.record("os", [_review(second, True, "ok"), _review(bad, False, "no")])
        assert refused.value.faults == ((CourseId(bad, "abcd"), reason),)
        assert _rows(database) == before
    with pytest.raises(ReviewRefused) as refused:
        await store.record("os", [_review(second, True, "a"), _review(second, False, "b")])
    assert refused.value.faults == ((CourseId(second, "abcd"), "duplicate_answer_id"),)
    assert _rows(database) == before

    await store.record("os", [_review(second, False, "Nu")])
    by_id = {a.id: a for a in (await store.read("os"))[0].answers}
    assert (by_id[second].correct, by_id[second].comment) == (False, "Nu")
    assert (by_id[first].correct, by_id[first].comment) == (True, "Bine")
    with database.engine("os").connect() as conn:
        assert conn.scalar(select(answers_table.c.reviewed_at).where(answers_table.c.id == second))


async def test_a_newer_file_is_refused_by_name(tmp_path, store):
    await store.add("os", "t1", None, 1, [_choice()])
    with sqlite3.connect(_file(tmp_path)) as conn:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    fresh = SqlAttemptStore(ProgressDatabase(tmp_path))
    with pytest.raises(StoreTooNew, match="progress.db"):
        await fresh.read("os")


async def test_a_damaged_file_is_refused_by_name(tmp_path, store):
    _file(tmp_path).write_bytes(bytes(range(256)) * 20)
    with pytest.raises(ProgressUnreadable, match="progress.db"):
        await store.read("os")
    with pytest.raises(ProgressUnreadable, match="progress.db"):
        await store.add("os", "t1", None, 1, [_choice()])


async def test_a_subject_without_a_manifest_never_gets_one(tmp_path):
    store = SqlAttemptStore(ProgressDatabase(tmp_path))
    with pytest.raises(SubjectNotFound):
        await store.add("ghost", "t1", None, 1, [_choice()])
    assert not (tmp_path / "subjects" / "ghost").exists()


async def test_a_removed_subject_starts_an_empty_history(tmp_path, store):
    await store.add("os", "t1", None, 1, [_choice()])
    import shutil

    shutil.rmtree(tmp_path / "subjects" / "os")
    assert await store.read("os") == []
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    assert await store.read("os") == []
    assert await store.find("os", "t1") is None
    await store.add("os", "t1", None, 1, [_choice()])
    assert len(await store.read("os")) == 1


async def test_read_uses_one_snapshot(tmp_path, database, store):
    from sqlalchemy import event

    await store.add("os", "first", None, 1, [_choice()])
    engine = database.engine("os")
    written = False

    @event.listens_for(engine, "before_cursor_execute")
    def interleave(_conn, _cursor, statement, _params, _context, _many):
        nonlocal written
        if written or "FROM answers" not in statement:
            return
        written = True
        with sqlite3.connect(_file(tmp_path)) as writer:
            attempt = writer.execute(
                "INSERT INTO attempts (token, submitted_at, drawn) VALUES ('second', 't', 1)"
            ).lastrowid
            writer.execute(
                "INSERT INTO answers (attempt_id, position, question_id, topic_id, kind, response) "
                "VALUES (?, 0, 1, 1, 'single', '[0]')",
                (attempt,),
            )

    assert len(await store.read("os")) == 1
    assert written
    assert len(await store.read("os")) == 2


async def test_a_delayed_read_cannot_recreate_progress(tmp_path, store, monkeypatch):
    await store.add("os", "first", None, 1, [_choice()])
    entered, release = asyncio.Event(), asyncio.Event()
    real = practice_adapters.run_unit_of_work

    async def delayed(work):
        entered.set()
        await release.wait()
        return await real(work)

    with monkeypatch.context() as patch:
        patch.setattr(practice_adapters, "run_unit_of_work", delayed)
        reading = asyncio.create_task(store.read("os"))
        await entered.wait()
        FileRegistry(tmp_path).remove("os")
        FileRegistry(tmp_path).write_manifest(Manifest("os", None, "new"))
        release.set()
        with pytest.raises(ProgressUnreadable, match="progress.db"):
            await reading
    assert not _file(tmp_path).exists()
    await store.add("os", "second", None, 1, [_choice()])
    assert len(await store.read("os")) == 1


async def test_failed_storage_does_not_expose_private_parameters(database, store):
    import traceback

    await store.add("os", "first", None, 1, [_open()])
    answer = (await store.read("os"))[0].answers[0]
    with database.engine("os").begin() as conn:
        conn.exec_driver_sql(
            "CREATE TRIGGER broken_insert BEFORE INSERT ON answers "
            "BEGIN SELECT RAISE(FAIL, 'storage fault'); END"
        )
        conn.exec_driver_sql(
            "CREATE TRIGGER broken_update BEFORE UPDATE ON answers "
            "BEGIN SELECT RAISE(FAIL, 'storage fault'); END"
        )
    for operation in (
        lambda: store.add("os", "SECRET_TOKEN", None, 1, [_open(text="SECRET_ANSWER")]),
        lambda: store.record("os", [_review(answer.id, True, "SECRET_COMMENT")]),
    ):
        with pytest.raises(ProgressUnreadable, match="progress.db") as fault:
            await operation()
        assert "SECRET" not in "".join(traceback.format_exception(fault.value))
    assert len(await store.read("os")) == 1
    assert (await store.read("os"))[0].answers[0].comment is None
