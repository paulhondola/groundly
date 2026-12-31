"""Results, past tests and progress, against a real question bank and progress.db."""

import asyncio
import sqlite3

import pytest
from groundly_server.modules.grounding.domain import PlannedTopic, shape
from groundly_server.modules.practice import (
    GetProgress,
    InvalidTest,
    ListAttempts,
    Review,
    UnknownAttempt,
)
from groundly_server.modules.subjects import Manifest

from tests.ids import present
from tests.server.practice_bank import Bank, passage


@pytest.fixture
async def bank(tmp_path):
    return await Bank(tmp_path).build()


async def _progress(bank):
    return (await bank.progress.handle(GetProgress("os"))).progress


def _by_id(topics):
    return {t.id: t for t in topics}


def _all(bank, topic):
    return [bank.given(q) for q in bank.ids[topic]]


async def test_progress_counts_changed_questions_and_waiting_answers(bank):
    await bank.submit(_all(bank, bank.subs[0]))  # one open answer waits
    bank.change("a.pdf", sha256="s2")  # every question cites a.pdf: all of them changed
    shown = await _progress(bank)
    mapped = (await bank.maps.read("os"))[0]
    (big,) = shown.topics
    assert (
        (big.question_count, big.changed_question_count)
        == (
            mapped.question_count,
            mapped.changed_question_count,
        )
        == (10, 10)
    )
    assert [(s.question_count, s.changed_question_count) for s in big.subtopics] == [(5, 5)] * 2
    assert shown.awaiting_review == 1
    await bank.remove(bank.ids[bank.subs[0]][4])  # the awaiting open question goes
    assert (await _progress(bank)).awaiting_review == 0


async def test_progress_of_a_subject_without_tests_creates_no_file(bank):
    shown = await _progress(bank)
    assert shown.awaiting_review == 0
    (big,) = shown.topics
    assert {big.state, *(s.state for s in big.subtopics)} == {"not_started"}
    assert big.subtopics_mastered == 0 and big.subtopics[0].subtopics_mastered is None
    assert (await bank.history.handle(ListAttempts("os"))).attempts == []
    assert not bank.progress_file().exists()


async def test_progress_has_mastery_from_the_graded_answers(bank):
    await bank.submit(_all(bank, bank.subs[0]))
    shown = _by_id((await _progress(bank)).topics[0].subtopics)
    one = shown[bank.subs[0]]
    assert (one.graded, one.recent, one.recent_correct, one.state) == (4, 4, 4, "in_progress")
    assert shown[bank.subs[1]].state == "not_started"


async def test_a_result_tells_how_many_questions_were_drawn(bank):
    ids = bank.ids[bank.subs[0]]
    made = await bank.submit([bank.given(q) for q in ids[:4]])
    assert (await bank.result(made)).drawn == 4
    drawn_five = await bank.submit([bank.given(q) for q in ids[:4]], token="t2")
    assert drawn_five != made


async def test_the_result_shows_keys_sources_and_topic_mastery(bank):
    ids = bank.ids[bank.subs[0]]
    made = await bank.submit(
        [bank.given(ids[0]), bank.given(ids[1], selected=(1,)), bank.given(ids[2], selected=(0,))],
        topic=bank.subs[0],
    )
    result = await bank.result(made)
    assert result.scope_topic_id == bank.subs[0] and result.scope_title == "One"
    assert (result.score.correct, result.score.graded, result.score.awaiting) == (1, 3, 0)
    first, second, third = result.answers
    assert (first.state, second.state, third.state) == ("correct", "wrong", "wrong")
    assert first.kind == "single" and first.selected == [0] and first.text is None
    assert [(o.position, o.correct) for o in first.options] == [(0, True), (1, False), (2, False)]
    assert first.sources[0].text == f"text of h{bank.subs[0]}-0" and not first.removed
    assert [t.id for t in result.topics] == [bank.subs[0]]
    assert result.topics[0].graded == 3


async def test_an_open_answer_is_awaiting_and_the_result_provisional(bank):
    open_id = bank.ids[bank.subs[0]][4]
    made = await bank.submit([bank.given(bank.ids[bank.subs[0]][0]), bank.given(open_id)])
    result = await bank.result(made)
    assert (result.score.correct, result.score.graded, result.score.awaiting) == (1, 1, 1)
    answer = result.answers[1]
    assert answer.state == "awaiting" and answer.text == "An answer." and answer.selected is None
    assert answer.reference_answer == "The reference." and answer.comment is None
    await bank.attempts.record("os", [Review(present(bank.home, answer.answer_id), True, "Good")])
    reviewed = await bank.result(made)
    assert reviewed.score.awaiting == 0 and reviewed.score.graded == 2
    assert reviewed.answers[1].state == "correct" and reviewed.answers[1].comment == "Good"


async def test_an_unknown_attempt_has_no_result(bank):
    made = await bank.submit(_all(bank, bank.subs[0]))
    with pytest.raises(UnknownAttempt):
        await bank.result(made + 1)
    with pytest.raises(UnknownAttempt):
        await bank.result(10**6)


async def test_an_attempt_id_too_large_for_sqlite_is_malformed(bank):
    for n in (2**63, 0, -1):
        with pytest.raises(InvalidTest):
            await bank.result(n)


async def test_the_history_lists_attempts_newest_first(bank):
    ids = bank.ids[bank.subs[0]]
    first = await bank.submit([bank.given(ids[0])], topic=bank.subs[0], token="a")
    second = await bank.submit([bank.given(ids[4])], token="b")
    listed = (await bank.history.handle(ListAttempts("os"))).attempts
    assert [a.id for a in listed] == [second, first]
    assert listed[0].scope_topic_id is None and listed[0].scope_title is None
    assert listed[0].score.awaiting == 1 and listed[1].scope_title == "One"


async def test_the_history_does_not_load_question_sources(bank):
    await bank.submit(_all(bank, bank.subs[0]))

    class NoQuestions:
        overview = bank.reader.overview
        availability = bank.reader.availability
        sources = bank.reader.sources

        async def questions(self, subject, ids, availability=None):
            raise AssertionError("the history read a question")

    from groundly_server.modules.practice.application import ListAttemptsHandler

    handler = ListAttemptsHandler(bank.files, NoQuestions(), bank.attempts, bank.admissions)
    assert len((await handler.handle(ListAttempts("os"))).attempts) == 1


async def test_a_removed_question_keeps_its_outcome_and_loses_its_text(bank):
    ids = bank.ids[bank.subs[0]]
    made = await bank.submit(_all(bank, bank.subs[0]))
    await bank.remove(ids[0], ids[2], ids[4])  # a single, a multiple, the open one
    result = await bank.result(made)
    by_kind = {a.kind: a for a in result.answers if a.removed}
    assert set(by_kind) == {"single", "multiple", "open"}
    for answer in by_kind.values():
        assert (answer.stem, answer.code, answer.reference_answer) == (None, None, None)
        assert answer.options == [] and answer.sources == []
    assert by_kind["single"].state == "correct" and by_kind["single"].selected == [0]
    assert by_kind["open"].state == "unreviewable" and by_kind["open"].text == "An answer."
    assert (result.score.correct, result.score.graded, result.score.awaiting) == (4, 4, 0)
    progress = _by_id((await _progress(bank)).topics[0].subtopics)[bank.subs[0]]
    assert progress.graded == 4  # answers to removed questions keep counting


async def test_a_result_opens_after_its_topics_left_the_map(bank):
    one, two = bank.subs
    made = await bank.submit(_all(bank, one) + _all(bank, two), topic=bank.big)
    await bank.remove(*bank.ids[two])
    kept = PlannedTopic(one, "One", "One", (passage("t-One"),), ())
    await bank.maps.replace(
        "os",
        "default",
        [PlannedTopic(bank.big, "Big", "Big", (), (kept,))],
        shape(await bank.maps.read("os")),
    )
    result = await bank.result(made)
    assert [t.id for t in result.topics] == [one]
    assert result.scope_title == "Big"
    assert sum(a.removed for a in result.answers) == 5


async def test_an_attempt_keeps_a_scope_a_re_map_removed(bank):
    one, two = bank.subs
    made = await bank.submit(_all(bank, two), topic=two)
    await bank.remove(*bank.ids[two])
    kept = PlannedTopic(one, "One", "One", (passage("t-One"),), ())
    await bank.maps.replace(
        "os",
        "default",
        [PlannedTopic(bank.big, "Big", "Big", (), (kept,))],
        shape(await bank.maps.read("os")),
    )
    (listed,) = (await bank.history.handle(ListAttempts("os"))).attempts
    assert listed.id == made and listed.scope_topic_id == two and listed.scope_title is None
    assert (await bank.result(made)).topics == []


async def test_a_question_removed_between_the_two_reads_shows_as_removed(bank):
    ids = bank.ids[bank.subs[0]]
    made = await bank.submit([bank.given(ids[0]), bank.given(ids[1])])
    before = await bank.reader.overview("os")  # still lists both
    await bank.remove(ids[0])

    class Stale:
        async def overview(self, subject):
            return before

        questions = bank.reader.questions
        availability = bank.reader.availability
        sources = bank.reader.sources

    result = await bank.result(made, reader=Stale())
    assert [a.removed for a in result.answers] == [True, False]
    assert result.answers[0].stem is None and result.answers[1].stem is not None


async def test_last_practised_follows_attempts_not_clocks(bank):
    one, two = bank.subs
    assert (await _progress(bank)).study_next.model_dump() == {
        "id": one,
        "title": "One",
        "last_practised_at": None,
    }
    await bank.submit(_all(bank, one))
    await bank.submit(_all(bank, two), token="t2")
    await bank.submit(_all(bank, one)[:1], token="t3")
    with sqlite3.connect(bank.progress_file()) as conn:
        for attempt_id, at in ((1, "2030-01-01"), (2, "2029-01-01"), (3, "2020-01-01")):
            conn.execute("UPDATE attempts SET submitted_at = ? WHERE id = ?", (at, attempt_id))
        conn.execute("UPDATE answers SET reviewed_at = '2031-01-01'")
    # Two was practised longest ago; its attempt is the second
    assert (await _progress(bank)).study_next.last_practised_at == "2029-01-01"
    await bank.submit(_all(bank, two)[:1], token="t4")
    with sqlite3.connect(bank.progress_file()) as conn:
        conn.execute("UPDATE attempts SET submitted_at = '2019-01-01' WHERE id = 4")
    shown = (await _progress(bank)).study_next
    assert (shown.id, shown.last_practised_at) == (one, "2020-01-01")


async def test_standings_count_leaves_only(bank):
    one, _two = bank.subs
    for token in ("a", "b", "c"):  # 12 graded right answers on One, 3 written ones waiting
        await bank.submit(_all(bank, one), token=token)
    reply = await bank.standings()
    (standing,) = reply.subjects
    assert reply.broken == []
    assert (standing.subject, standing.topics, standing.mastered) == ("os", 2, 1)
    assert standing.awaiting_review == (await _progress(bank)).awaiting_review == 3


async def test_a_standing_holds_the_marker_a_drawn_test_has(bank, tmp_path):
    async def marker():
        return {s.subject: s.bank for s in (await bank.standings()).subjects}

    first = (await bank.draw()).bank
    assert first is not None and (await marker())["os"] == first
    await bank.remove(*(q for ids in bank.ids.values() for q in ids))  # or a re-map is refused
    await bank.maps.replace(
        "os",
        "default",
        [PlannedTopic(None, "Other", "Other", (passage("t-other"),), ())],
        shape(await bank.maps.read("os")),
    )
    assert [t.title for t in (await bank.maps.read("os"))] == ["Other"]
    assert (await marker())["os"] == first
    bank.registry.write_manifest(Manifest("bare", None, "t"))
    assert (await marker())["bare"] is None
    bank.forget()
    again = await Bank(tmp_path).build()
    assert (await marker())["os"] == (await again.draw()).bank != first


async def test_standings_need_no_admission(bank):
    async with bank.admissions.admission("os"):
        reply = await asyncio.wait_for(bank.standings(), 5)
    assert [s.subject for s in reply.subjects] == ["os"]
