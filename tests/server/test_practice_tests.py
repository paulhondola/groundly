from tests.worker import no_agents

"""Drawing, checking and submitting a test, against a real question bank and progress.db."""

import asyncio
import json
import threading
from pathlib import Path

import pytest
from groundly_server.modules.jobs.application import JobRunner
from groundly_server.modules.practice import (
    BankReplaced,
    CheckAnswer,
    DrawTest,
    GetAnswersToReview,
    GetAttempt,
    GetProgress,
    Given,
    InvalidTest,
    ListAttempts,
    NothingLeft,
    QuestionGone,
    Review,
    ReviewAnswers,
    SubmitAttempt,
    UnknownScope,
)
from groundly_server.modules.practice import adapters as practice_adapters
from groundly_server.modules.practice.application import ReviewAnswersHandler
from groundly_server.modules.subjects import RemoveSubject, Source, SubjectNotFound
from groundly_server.modules.subjects.application import RemoveSubjectHandler

from tests.server.fakes import InMemoryJobStore
from tests.server.practice_bank import Bank, passage


@pytest.fixture
async def bank(tmp_path):
    return await Bank(tmp_path).build()


def _open(bank, topic=0):
    return bank.ids[bank.subs[topic]][4]


async def test_a_drawn_test_carries_no_key_and_no_reference_answer(bank):
    drawn = await bank.draw()
    assert len(drawn.questions) == 10
    dumped = json.dumps(drawn.model_dump())
    assert "correct" not in dumped and "reference" not in dumped
    assert set(drawn.questions[0].model_dump()) == {
        "id",
        "topic_id",
        "kind",
        "stem",
        "code",
        "options",
    }
    assert all(
        set(o.model_dump()) == {"position", "text"} for q in drawn.questions for o in q.options
    )
    assert [o.position for o in drawn.questions[0].options] == [0, 1, 2]


async def test_a_length_outside_5_10_20_and_an_unknown_topic_are_refused(bank):
    with pytest.raises(InvalidTest):
        await bank.draw(n=7)
    with pytest.raises(UnknownScope):
        await bank.draw(9999, 5)


async def test_a_draw_carries_the_banks_marker(bank):
    assert (await bank.draw()).bank == await bank.marker() is not None


async def test_a_scope_without_usable_questions_is_an_empty_test(bank):
    bank.change("a.pdf", sha256="s2")  # every question cites a.pdf
    drawn = await bank.draw(bank.subs[0], 5)
    assert drawn.questions == [] and drawn.bank == await bank.marker()
    assert (await bank.draw(bank.big, 5)).questions == []
    assert (await bank.draw()).questions == []


async def test_an_indexed_subject_without_a_map_has_a_marker_and_no_questions(tmp_path):
    empty = Bank(tmp_path)
    await empty.maps.replace("os", "default", [], ())
    drawn = await empty.draw()
    assert drawn.questions == [] and drawn.bank is not None


async def test_a_subject_without_a_subject_db_has_no_marker(tmp_path):
    bare = Bank(tmp_path)
    drawn = await bare.draw()
    assert drawn.bank is None and drawn.questions == []


async def test_drawing_creates_no_progress_file(bank):
    await bank.draw()
    assert not bank.progress_file().exists()


async def test_a_question_with_one_current_passage_is_drawn(bank):
    topic = bank.subs[0]
    spare = await bank.add_question(topic, [passage("x1", "b.pdf"), passage("x2")])
    bank.change("b.pdf", sha256="s2")
    ids = {q.id for q in (await bank.draw(topic, 10)).questions}
    assert spare in ids
    bank.files.present = {"course": False}  # the source is unplugged
    assert spare in {q.id for q in (await bank.draw(topic, 10)).questions}


async def test_a_question_changed_after_the_draw_is_graded(bank):
    qid = bank.ids[bank.subs[0]][0]
    await bank.draw()
    bank.change("a.pdf", sha256="s2")
    await bank.submit([bank.given(qid)])
    (attempt,) = await bank.stored()
    assert attempt.answers[0].correct is True


async def test_an_unanswered_question_is_recorded_as_wrong(bank):
    qid = bank.ids[bank.subs[0]][0]
    await bank.submit([Given(qid, (), None)])
    (attempt,) = await bank.stored()
    assert attempt.answers[0].correct is False


async def test_a_blank_open_answer_is_wrong_not_awaiting(bank):
    await bank.submit([Given(_open(bank), None, "   \n")])
    (attempt,) = await bank.stored()
    assert attempt.answers[0].correct is False


async def test_an_open_answer_is_saved_awaiting_review(bank):
    await bank.submit([bank.given(_open(bank))], bank.subs[0])
    (attempt,) = await bank.stored()
    assert attempt.scope_topic_id == bank.subs[0]
    assert attempt.answers[0].correct is None and attempt.answers[0].response == "An answer."


def _bad(bank, case):
    single, other = bank.ids[bank.subs[0]][0], bank.ids[bank.subs[1]][0]
    pick = bank.given(single)
    return {
        "none": [],
        "twenty_one": [Given(q, (), None) for q in range(1, 22)],
        "repeated_question": [pick, pick],
        "no_such_position": [Given(single, (7,), None)],
        "two_on_a_single": [Given(single, (0, 1), None)],
        "text_for_a_choice": [Given(single, None, "x")],
        "positions_for_an_open": [Given(_open(bank), (0,), None)],
        "open_text_4001": [Given(_open(bank), None, "x" * 4001)],
        "both": [Given(other, (0,), "x")],
    }[case]


@pytest.mark.parametrize(
    "case",
    [
        "none",
        "twenty_one",
        "repeated_question",
        "no_such_position",
        "two_on_a_single",
        "text_for_a_choice",
        "positions_for_an_open",
        "open_text_4001",
        "both",
    ],
)
async def test_a_bad_attempt_is_refused_and_nothing_is_written(bank, case):
    with pytest.raises(InvalidTest):
        await bank.submit(_bad(bank, case))
    assert not bank.progress_file().exists()


async def test_the_same_token_twice_records_one_attempt(bank):
    answers = [bank.given(bank.ids[bank.subs[0]][0])]
    first = await bank.submit(answers, token="same")
    assert await bank.submit(answers, token="same") == first
    assert len(await bank.stored()) == 1


async def test_the_same_token_returns_its_attempt_whatever_changed_since(bank):
    ids = bank.ids[bank.subs[0]]
    answers = [bank.given(q) for q in ids[:2]]
    first = await bank.submit(answers, token="t")
    again, together = await asyncio.gather(
        bank.submit(answers, token="t"), bank.submit(answers, token="t")
    )
    assert first == again == together
    await bank.remove(ids[0])
    assert await bank.submit(answers, token="t") == first
    await bank.remove(*ids[1:])
    assert await bank.submit(answers, token="t") == first
    assert await bank.submit([], token="t") == first
    assert await bank.submit([Given(1, (-1,), "both")], token="t") == first
    assert len(await bank.stored()) == 1


async def test_two_submits_with_one_token_store_one_attempt(bank):
    answers = [bank.given(bank.ids[bank.subs[0]][0])]
    ids = await asyncio.gather(*(bank.submit(answers, token="race") for _ in range(3)))
    assert len(set(ids)) == 1 and len(await bank.stored()) == 1


async def test_a_removed_question_is_left_out(bank):
    ids = bank.ids[bank.subs[0]]
    await bank.remove(ids[0])
    await bank.submit([bank.given(q) for q in ids])
    (attempt,) = await bank.stored()
    assert len(attempt.answers) == 4 and attempt.drawn == 5
    assert ids[0] not in {a.question_id for a in attempt.answers}


async def test_a_test_with_every_question_removed_is_refused(bank):
    ids = bank.ids[bank.subs[0]]
    await bank.remove(*ids)
    with pytest.raises(NothingLeft, match="every question in this test was removed"):
        await bank.submit([bank.given(q) for q in ids])
    assert not bank.progress_file().exists()


async def test_a_replaced_bank_refuses_submit_and_check(bank):
    qid = bank.ids[bank.subs[0]][0]
    old = await bank.marker()
    bank.replace_bank()
    message = "os was removed and added again since this test was drawn — start a new test"
    with pytest.raises(BankReplaced, match=message):
        await bank.submit([bank.given(qid)], bank=old)
    with pytest.raises(BankReplaced, match=message):
        await bank.check(qid, (0,), bank=old)
    assert not bank.progress_file().exists()


class Holding:
    """Stops the store's save until released, to see what waits for it."""

    def __init__(self, inner, events, entered, release):
        self._inner, self._events = inner, events
        self._entered, self._release = entered, release

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def add(self, *args):
        self._entered.set()
        await self._release.wait()
        result = await self._inner.add(*args)
        self._events.append("saved")
        return result


class NoJobs:
    async def run(self, *args, **kwargs):
        raise AssertionError("no job runs here")


class SlowDrop:
    def __init__(self, events):
        self._events = events

    async def drop(self, subject):
        self._events.append("dropped")


@pytest.mark.parametrize("removal", ["subject", "questions"])
async def test_a_removal_waits_for_a_save(tmp_path, removal):
    runner = JobRunner(InMemoryJobStore(), NoJobs(), now=lambda: "t")
    await runner.start()
    bank = await Bank(tmp_path, runner).build()
    events, entered, release = [], asyncio.Event(), asyncio.Event()
    handler = bank.handler(Holding(bank.attempts, events, entered, release))
    qid = bank.ids[bank.subs[0]][0]
    saving = asyncio.create_task(bank.submit([bank.given(qid)], handler=handler))
    await asyncio.wait_for(entered.wait(), 10)
    if removal == "subject":
        remove = RemoveSubjectHandler(bank.registry, SlowDrop(events), runner).handle(
            RemoveSubject("os")
        )
    else:

        async def remove():
            await bank.remove(qid)
            events.append("removed")

        remove = remove()
    removing = asyncio.create_task(remove)
    await asyncio.sleep(0.05)
    assert not removing.done()
    release.set()
    await asyncio.wait_for(asyncio.gather(saving, removing), 10)
    assert events == ["saved", "dropped" if removal == "subject" else "removed"]
    assert (not (tmp_path / "subjects" / "os").exists()) == (removal == "subject")
    await runner.shutdown()


async def test_a_cancelled_submit_stores_nothing(bank, monkeypatch):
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
    task = asyncio.create_task(bank.submit([bank.given(bank.ids[bank.subs[0]][0])]))
    assert await asyncio.to_thread(reached.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    await asyncio.sleep(0.2)
    monkeypatch.undo()
    assert await bank.stored() == []


async def test_a_written_answer_at_the_limit_is_kept_as_sent(bank):
    text = ("șț😀" * 2000)[:4000]
    assert len(text) == 4000
    await bank.submit([Given(_open(bank), None, text)])
    (attempt,) = await bank.stored()
    assert attempt.answers[0].response == text


async def test_a_topic_id_too_large_for_sqlite_is_malformed(bank):
    with pytest.raises(InvalidTest):
        await bank.draw(2**63, 5)
    with pytest.raises(InvalidTest):
        await bank.submit([bank.given(bank.ids[bank.subs[0]][0])], topic=2**63)
    assert not bank.progress_file().exists()


async def test_a_gone_scope_is_kept_as_a_label(bank):
    gone = bank.subs[1]
    await bank.remove(*bank.ids[gone])
    with bank.subject_db.engine("os").begin() as conn:
        conn.exec_driver_sql("DELETE FROM topics WHERE id = ?", (gone,))
    await bank.submit([bank.given(bank.ids[bank.subs[0]][0])], topic=gone)
    (attempt,) = await bank.stored()
    assert attempt.scope_topic_id == gone


async def test_check_answer_agrees_with_submit_and_reveals_key_and_sources(bank):
    single, multiple = bank.ids[bank.subs[0]][0], bank.ids[bank.subs[0]][2]
    for qid, chosen, expected in (
        (single, (1,), False),
        (single, (0,), True),
        (multiple, (0,), False),
        (multiple, (1, 0), True),
    ):
        result = await bank.check(qid, chosen)
        assert result.correct is expected
        assert result.key == list(bank.right(qid))
        assert result.sources and result.sources[0].state == "current"
        await bank.submit([Given(qid, chosen, None)], token=f"t{qid}{chosen}")
    answers = [a for attempt in await bank.stored() for a in attempt.answers]
    assert [a.correct for a in answers] == [False, True, False, True]


async def test_check_answer_writes_nothing_to_progress(bank):
    await bank.check(bank.ids[bank.subs[0]][0], (0,))
    assert not bank.progress_file().exists()


async def test_check_answer_refuses_open_foreign_positions_and_unknown_ids(bank):
    with pytest.raises(InvalidTest):
        await bank.check(_open(bank), ())
    with pytest.raises(InvalidTest):
        await bank.check(bank.ids[bank.subs[0]][0], (3,))
    with pytest.raises(InvalidTest):
        await bank.check(2**63, (0,))
    with pytest.raises(QuestionGone):
        await bank.check(9999, (0,))


async def test_checking_a_removed_question_is_named(bank):
    qid = bank.ids[bank.subs[0]][0]
    await bank.remove(qid)
    with pytest.raises(QuestionGone):
        await bank.check(qid, (0,))


async def test_an_open_question_has_no_check(bank):
    with pytest.raises(InvalidTest, match="no check"):
        await bank.check(_open(bank), ())


@pytest.mark.parametrize(
    "name", ["draw", "check", "submit", "progress", "history", "result", "waiting", "review"]
)
@pytest.mark.parametrize("removed", [False, True])
async def test_an_unknown_subject_is_refused_by_name(bank, name, removed):
    subject = "os" if removed else "nope"
    if removed:
        bank.forget()
    messages = {
        "draw": DrawTest(subject, None, 5),
        "check": CheckAnswer(subject, 1, "m", (0,)),
        "submit": SubmitAttempt(subject, "t", "m", None, (Given(1, (0,), None),)),
        "progress": GetProgress(subject),
        "history": ListAttempts(subject),
        "result": GetAttempt(subject, 1),
        "waiting": GetAnswersToReview(subject),
        "review": ReviewAnswers(subject, (Review(1, True, "ok"),)),
    }
    handlers = {
        "draw": bank.draws,
        "check": bank.checks,
        "submit": bank.handler(),
        "progress": bank.progress,
        "history": bank.history,
        "result": bank.results,
        "waiting": bank.waiting_handler,
        "review": ReviewAnswersHandler(bank.files, bank.reader, bank.attempts, bank.admissions),
    }
    with pytest.raises(SubjectNotFound):
        await handlers[name].handle(messages[name])
    assert not bank.progress_file().exists()


async def test_the_container_resolves_the_three_handlers(tmp_path):
    import httpx
    from dishka import make_async_container
    from groundly_server.container import providers
    from groundly_server.settings import Settings
    from mediary import Mediator

    from tests.server.test_subject_catalog import FixedWorker

    container = make_async_container(
        *providers(Settings(home=tmp_path / "home"), FixedWorker(httpx.AsyncClient()), *no_agents())
    )
    try:
        async with container() as scope:
            mediator = await scope.get(Mediator)
            with pytest.raises(SubjectNotFound):
                await mediator.send(DrawTest("os", None, 5))
            with pytest.raises(SubjectNotFound):
                await mediator.send(CheckAnswer("os", 1, "m", (0,)))
            with pytest.raises(SubjectNotFound):
                await mediator.send(SubmitAttempt("os", "t", "m", None, (Given(1, (0,), None),)))
    finally:
        await container.close()


async def test_a_removed_question_with_an_oversized_position_is_refused(bank):
    removed, surviving = bank.ids[bank.subs[0]][:2]
    await bank.remove(removed)
    with pytest.raises(InvalidTest, match="option position"):
        await bank.submit([Given(removed, (2**63,), None), bank.given(surviving)])
    assert not bank.progress_file().exists()


async def test_a_subject_removal_waits_for_a_progress_read(tmp_path, monkeypatch):
    runner = JobRunner(InMemoryJobStore(), NoJobs(), now=lambda: "t")
    await runner.start()
    try:
        bank = await Bank(tmp_path, runner).build()
        await bank.submit([bank.given(bank.ids[bank.subs[0]][0])])
        entered, release = asyncio.Event(), asyncio.Event()
        real = bank.attempts.read

        async def hold(subject):
            entered.set()
            await release.wait()
            return await real(subject)

        monkeypatch.setattr(bank.attempts, "read", hold)
        reading = asyncio.create_task(bank.progress.handle(GetProgress("os")))
        await entered.wait()
        removing = asyncio.create_task(
            RemoveSubjectHandler(bank.registry, SlowDrop([]), runner).handle(RemoveSubject("os"))
        )
        await asyncio.sleep(0.05)
        waiting = not removing.done()
        release.set()
        await asyncio.wait_for(asyncio.gather(reading, removing), 10)
        assert waiting
    finally:
        await runner.shutdown()


async def test_draw_and_submit_do_not_probe_linked_source_availability(bank, monkeypatch):
    async def unavailable(subject):
        raise AssertionError("a test that returns no passages probed the filesystem")

    monkeypatch.setattr(bank.files, "source_availability", unavailable)
    assert len((await bank.draw()).questions) == 10
    await bank.submit([bank.given(bank.ids[bank.subs[0]][0])])


@pytest.mark.parametrize("name", ["check", "result", "waiting"])
async def test_a_stalled_availability_probe_does_not_hold_admission(bank, monkeypatch, name):
    choice, written = bank.ids[bank.subs[0]][0], _open(bank)
    attempt = await bank.submit([bank.given(choice), bank.given(written)])
    entered, release = asyncio.Event(), asyncio.Event()
    real = bank.files.source_availability

    async def hold(subject):
        entered.set()
        await release.wait()
        return await real(subject)

    monkeypatch.setattr(bank.files, "source_availability", hold)
    reads = {
        "check": lambda: bank.check(choice, (0,)),
        "result": lambda: bank.result(attempt),
        "waiting": bank.waiting,
    }
    reading = asyncio.create_task(reads[name]())
    try:
        await asyncio.wait_for(entered.wait(), 2)
        # Removing a question requires the same admission. The read must then use the new bank.
        await asyncio.wait_for(bank.remove(choice, written), 2)
        release.set()
        if name == "check":
            with pytest.raises(QuestionGone):
                await asyncio.wait_for(reading, 2)
        else:
            shown = await asyncio.wait_for(reading, 2)
            if name == "result":
                assert all(a.removed for a in shown.answers)
            else:
                assert not shown.answers
    finally:
        release.set()
        await asyncio.gather(reading, return_exceptions=True)


async def test_an_availability_probe_cannot_describe_a_replaced_source(bank, monkeypatch):
    choice = bank.ids[bank.subs[0]][0]
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def hold(subject):
        current = dict(bank.files.present)
        calls.append(current)
        if len(calls) == 1:
            entered.set()
            await release.wait()
        return current

    monkeypatch.setattr(bank.files, "source_availability", hold)
    reading = asyncio.create_task(bank.check(choice, (0,)))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        async with asyncio.timeout(2), bank.admissions.admission("os"):
            bank.files.linked = [Source("course", Path("/new-course"))]
            bank.files.present = {"course": False}
        release.set()
        checked = await asyncio.wait_for(reading, 2)
        assert calls == [{"course": True}, {"course": False}]
        assert checked.sources[0].state == "current" and not checked.sources[0].available
    finally:
        release.set()
        await asyncio.gather(reading, return_exceptions=True)


@pytest.mark.parametrize("name", ["check", "result", "waiting"])
async def test_evidence_reads_refuse_a_bank_replaced_during_availability_probe(
    bank, monkeypatch, name
):
    choice, written = bank.ids[bank.subs[0]][0], _open(bank)
    marker = await bank.marker()
    attempt = await bank.submit([bank.given(choice), bank.given(written)])
    entered, release = asyncio.Event(), asyncio.Event()
    real = bank.files.source_availability

    async def hold(subject):
        entered.set()
        await release.wait()
        return await real(subject)

    monkeypatch.setattr(bank.files, "source_availability", hold)
    reads = {
        "check": lambda: bank.check(choice, (0,), bank=marker),
        "result": lambda: bank.result(attempt),
        "waiting": bank.waiting,
    }
    reading = asyncio.create_task(reads[name]())
    try:
        await asyncio.wait_for(entered.wait(), 2)
        async with asyncio.timeout(2), bank.admissions.admission("os"):
            bank.replace_bank()
        release.set()
        with pytest.raises(BankReplaced):
            await asyncio.wait_for(reading, 2)
    finally:
        release.set()
        await asyncio.gather(reading, return_exceptions=True)
