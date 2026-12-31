"""An agent's review of written answers, against a real question bank and progress.db."""

import asyncio
from contextlib import asynccontextmanager

import pytest
from groundly_contracts.ids import CourseId
from groundly_server.modules.grounding.domain import Passage
from groundly_server.modules.practice import Review, ReviewRefused
from groundly_server.modules.practice.application import GetProgress
from groundly_server.modules.subjects import OutdatedId

from tests.ids import number, present
from tests.server.practice_bank import Admissions, Bank, passage


@pytest.fixture
async def bank(tmp_path):
    return await Bank(tmp_path).build()


def _open(bank, topic=None):
    return bank.ids[topic or bank.subs[0]][4]


async def _waiting_ids(bank):
    return [number(a.answer_id) for a in (await bank.waiting()).answers]


def _faults(err):
    return tuple((i.number, reason) for i, reason in err.value.faults)


def _old(n):
    return CourseId.of(n, "an earlier course")


async def _open_attempt(bank, text="Threads wait on each other.", topic=None, token="t1"):
    qid = _open(bank, topic)
    await bank.submit([bank.given(qid, text=text)], token=token)
    return qid, (await _waiting_ids(bank))[-1]


async def test_pending_reviews_carry_the_stem_reference_answer_and_sources(bank):
    qid, answer_id = await _open_attempt(bank)
    (p,) = (await bank.waiting()).answers
    assert (p.answer_id, p.question_id) == (
        str(present(bank.home, answer_id)),
        str(present(bank.home, qid)),
    )
    assert p.stem == f"open {bank.subs[0]} 4"
    assert (p.reference_answer, p.answer) == ("The reference.", "Threads wait on each other.")
    assert [(s.source, s.page, s.heading_path, s.text) for s in p.sources] == [
        ("course", 1, "Intro", f"text of h{bank.subs[0]}-4")
    ]


async def test_a_verdict_makes_the_score_final_and_counts_toward_mastery(bank):
    _, answer_id = await _open_attempt(bank)
    (attempt,) = await bank.stored()
    before = await bank.result(attempt.id)
    assert (before.score.graded, before.score.awaiting) == (0, 1)
    done = await bank.review(Review(answer_id, True, "Yes."))
    assert (done.ids, done.remaining) == ([str(present(bank.home, answer_id))], 0)
    after = await bank.result(attempt.id)
    assert (after.score.correct, after.score.graded, after.score.awaiting) == (1, 1, 0)
    assert after.answers[0].state == "correct"
    progress = (await bank.progress.handle(GetProgress("os"))).progress
    leaf = progress.topics[0].subtopics[0]
    assert (leaf.graded, progress.awaiting_review) == (1, 0)
    assert (await bank.waiting()).answers == []


async def test_the_comment_is_returned_on_the_result_unchanged(bank):
    _, answer_id = await _open_attempt(bank)
    await bank.review(Review(answer_id, False, "<b>x</b>"))
    (attempt,) = await bank.stored()
    answer = (await bank.result(attempt.id)).answers[0]
    assert (answer.comment, answer.state) == ("<b>x</b>", "wrong")


async def test_a_second_verdict_and_an_unknown_id_are_refused(bank):
    _, answer_id = await _open_attempt(bank)
    await bank.review(Review(answer_id, True, "ok"))
    with pytest.raises(ReviewRefused) as err:
        await bank.review(Review(answer_id, True, "ok"))
    assert _faults(err) == ((answer_id, "already_reviewed"),)
    with pytest.raises(ReviewRefused) as err:
        await bank.review(Review(9999, True, "ok"))
    assert _faults(err) == ((9999, "unknown_answer_id"),)


async def test_one_bad_verdict_records_none(bank):
    _, first = await _open_attempt(bank)
    with pytest.raises(ReviewRefused, match="none recorded"):
        await bank.review(Review(first, True, "ok"), Review(9999, True, "ok"))
    assert await _waiting_ids(bank) == [first]


async def test_an_unreviewable_answer_is_not_listed_and_cannot_be_reviewed(bank):
    qid, answer_id = await _open_attempt(bank)
    await bank.remove(qid)
    assert (await bank.waiting()).answers == []
    with pytest.raises(ReviewRefused) as err:
        await bank.review(Review(answer_id, True, "ok"))
    assert _faults(err) == ((answer_id, "unknown_answer_id"),)


async def test_answers_awaiting_review_come_in_batches_oldest_first(bank):
    first, second = _open(bank, bank.subs[0]), _open(bank, bank.subs[1])
    await bank.submit([bank.given(first, text="a")], token="a")
    await bank.submit([bank.given(second, text="b")], token="b")
    shown = await bank.waiting()
    assert [number(a.question_id) for a in shown.answers] == [
        first,
        second,
    ] and shown.remaining == 0


async def _many(bank, count, size):
    """`count` waiting answers on as many open questions, each with a passage of `size` chars."""
    for i in range(count):
        qid = await bank.add_question(
            bank.subs[0],
            [Passage(f"long-{i}", "course", "a.pdf", "s1", 1, "Intro", "x" * size)],
            "open",
            f"long {i}",
        )
        await bank.submit([bank.given(qid, text="y" * size)], token=f"t{i}")


async def test_the_reply_stays_under_40000_characters(bank):
    await _many(bank, 25, 1_000)
    shown = await bank.waiting()
    assert len(shown.model_dump_json()) < 40_000
    assert 0 < len(shown.answers) < 20
    assert len(shown.answers) + shown.remaining == 25
    assert [number(a.answer_id) for a in shown.answers] == sorted(
        number(a.answer_id) for a in shown.answers
    )
    assert shown.answers[0].answer == "y" * 1_000


async def test_short_answers_come_twenty_at_a_time(bank):
    await _many(bank, 25, 10)
    shown = await bank.waiting()
    assert (len(shown.answers), shown.remaining) == (20, 5)


async def test_one_oversized_answer_still_comes_whole(bank):
    huge = [
        Passage(f"huge-{i}", "course", "a.pdf", "s1", 1, "Intro", "q" * 9_000) for i in range(5)
    ]
    qid = await bank.add_question(bank.subs[0], huge, "open")
    await bank.submit([bank.given(qid, text="w" * 4_000)], token="huge")
    await bank.submit([bank.given(_open(bank), text="small")], token="small")
    shown = await bank.waiting()
    assert [number(a.question_id) for a in shown.answers] == [qid] and shown.remaining == 1
    assert len(shown.answers[0].answer) == 4_000 and len(shown.answers[0].sources) == 5
    assert len(shown.model_dump_json()) > 40_000


async def test_a_question_removed_between_the_two_reads_is_not_offered(bank):
    qid, _ = await _open_attempt(bank)
    other = _open(bank, bank.subs[1])
    await bank.submit([bank.given(other, text="b")], token="b")

    class Racing:
        async def overview(self, subject):
            return await bank.reader.overview(subject)

        availability = bank.reader.availability
        sources = bank.reader.sources

        async def questions(self, subject, ids, availability=None):
            marker, found = await bank.reader.questions(subject, ids, availability)
            return marker, {i: q for i, q in found.items() if i != qid}

    shown = await bank.waiting(Racing())
    assert [number(a.question_id) for a in shown.answers] == [other] and shown.remaining == 0


async def test_every_id_at_fault_is_named(bank):
    _, good = await _open_attempt(bank)
    _, reviewed = await _open_attempt(bank, topic=bank.subs[1], token="t2")
    await bank.review(Review(reviewed, True, "ok"))
    await bank.submit([bank.given(bank.ids[bank.subs[0]][0])], token="t3")
    choice = (await bank.stored())[-1].answers[0].id
    gone_q = await bank.add_question(bank.subs[0], [passage("gone")], "open")
    await bank.submit([bank.given(gone_q, text="x")], token="t4")
    gone = (await _waiting_ids(bank))[-1]
    await bank.remove(gone_q)
    reviews = [
        Review(good, True, "ok"),
        Review(9999, True, "ok"),
        Review(2**63, True, "ok"),
        Review(choice, True, "ok"),
        Review(gone, True, "ok"),
        Review(reviewed, True, "ok"),
        Review(good, False, "again"),
        Review(reviewed, False, "again"),
    ]
    with pytest.raises(ReviewRefused) as err:
        await bank.review(*reviews)
    assert _faults(err) == (
        (9999, "unknown_answer_id"),
        (2**63, "unknown_answer_id"),
        (choice, "unknown_answer_id"),
        (gone, "unknown_answer_id"),
        (reviewed, "already_reviewed"),
        (good, "duplicate_answer_id"),
    )
    assert await _waiting_ids(bank) == [good]


async def test_a_blank_answer_needs_no_review(bank):
    await bank.submit([bank.given(_open(bank), text="   ")])
    assert (await bank.waiting()).answers == []
    (attempt,) = await bank.stored()
    with pytest.raises(ReviewRefused) as err:
        await bank.review(Review(attempt.answers[0].id, True, "ok"))
    assert _faults(err) == ((attempt.answers[0].id, "already_reviewed"),)


async def test_two_agents_recording_at_once_record_once(bank):
    _, answer_id = await _open_attempt(bank)
    results = await asyncio.gather(
        bank.review(Review(answer_id, True, "one")),
        bank.review(Review(answer_id, False, "two")),
        return_exceptions=True,
    )
    assert sum(isinstance(r, ReviewRefused) for r in results) == 1
    refused = next(r for r in results if isinstance(r, ReviewRefused))
    assert [(i.number, r) for i, r in refused.faults] == [(answer_id, "already_reviewed")]
    assert len([r for r in results if not isinstance(r, BaseException)]) == 1


async def test_a_review_moves_the_score_and_mastery_at_its_place_in_time(bank):
    topic = bank.subs[0]
    single = bank.ids[topic][0]
    await bank.submit([bank.given(_open(bank, topic), text="a")], token="open")
    for i in range(10):
        await bank.submit([bank.given(single)], token=f"t{i}")

    async def leaf():
        return (await bank.progress.handle(GetProgress("os"))).progress.topics[0].subtopics[0]

    before = await leaf()
    assert (before.graded, before.recent_correct, before.state) == (10, 10, "mastered")
    (answer_id,) = await _waiting_ids(bank)
    await bank.review(Review(answer_id, False, "no"))
    after = await leaf()  # the oldest answer: judged late, it still sits outside the window
    assert (after.graded, after.recent, after.recent_correct) == (11, 10, 10)
    assert after.state == "mastered"
    (first, *_) = await bank.stored()
    assert (await bank.result(first.id)).score.graded == 1


async def test_removed_questions_are_excluded_from_all_waiting_answers(bank):
    oldest, newest = _open(bank, bank.subs[0]), _open(bank, bank.subs[1])
    for i in range(20):
        await bank.submit([bank.given(oldest)], token=f"old-{i}")
    for i in range(2):
        await bank.submit([bank.given(newest)], token=f"new-{i}")
    await bank.submit([bank.given(oldest)], token="last")

    class Racing:
        async def overview(self, subject):
            return await bank.reader.overview(subject)

        availability = bank.reader.availability
        sources = bank.reader.sources

        async def questions(self, subject, ids, availability=None):
            marker, found = await bank.reader.questions(subject, ids, availability)
            return marker, {i: q for i, q in found.items() if i != oldest}

    shown = await bank.waiting(Racing())
    assert [number(a.question_id) for a in shown.answers] == [newest, newest]
    assert shown.remaining == 0


async def test_review_hydrates_only_the_first_batch_of_existing_questions(bank):
    await _many(bank, 25, 10)
    old = (await bank.stored())[0].answers[0].question_id
    await bank.remove(old)
    calls = []

    class Recording:
        async def overview(self, subject):
            return await bank.reader.overview(subject)

        availability = bank.reader.availability
        sources = bank.reader.sources

        async def questions(self, subject, ids, availability=None):
            calls.append(tuple(ids))
            assert len(ids) <= 20
            assert old not in ids
            return await bank.reader.questions(subject, ids, availability)

    shown = await bank.waiting(Recording())
    assert len(shown.answers) == 20 and shown.remaining == 4
    assert [number(a.answer_id) for a in shown.answers] == list(range(2, 22))
    assert calls == [(), tuple(number(a.question_id) for a in shown.answers)]


async def test_an_outdated_answer_id_records_none(bank):
    _, first = await _open_attempt(bank)
    _, second = await _open_attempt(bank, topic=bank.subs[1], token="t2")
    with pytest.raises(OutdatedId) as err:
        await bank.review(Review(first, True, "ok"), Review(_old(second), True, "ok"))
    assert str(err.value) == (
        f"{_old(second)} doesn't belong to the present os — read the course again"
    )
    assert await _waiting_ids(bank) == [first, second]


async def test_an_outdated_answer_id_wins_over_already_reviewed(bank):
    _, answer_id = await _open_attempt(bank)
    await bank.review(Review(answer_id, True, "ok"))
    with pytest.raises(OutdatedId):
        await bank.review(Review(_old(answer_id), True, "ok"))


async def test_a_course_replaced_before_the_admission_refuses_its_ids(bank):
    _, answer_id = await _open_attempt(bank)
    review = Review(present(bank.home, answer_id), True, "ok")

    class Replacing(Admissions):
        @asynccontextmanager
        async def admission(self, subject):
            bank.replace_bank()
            async with super().admission(subject):
                yield

    bank.admissions = Replacing()
    with pytest.raises(OutdatedId):
        await bank.review(review)
    (attempt,) = await bank.stored()
    assert attempt.answers[0].correct is None


async def test_a_refusal_shows_whole_ids(bank):
    await _open_attempt(bank)
    with pytest.raises(ReviewRefused) as err:
        await bank.review(Review(9999, True, "ok"))
    assert f"answer {present(bank.home, 9999)} (unknown_answer_id)" in str(err.value)
