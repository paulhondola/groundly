"""The rules of a test: the draw, grading and mastery, with no store behind them."""

import pytest
from groundly_server.modules.practice.domain import (
    Answer,
    Given,
    InvalidTest,
    Item,
    Key,
    Topic,
    UnknownScope,
    answer_state,
    check_call,
    check_id,
    draw,
    grade,
    mastery,
    study_next,
)


def _items(*ids, usable=True):
    return tuple(Item(i, usable) for i in ids)


def _answers(*rows, start=0):
    """(question_id, topic_id, correct) in stored order."""
    return [
        Answer(q, t, "single", (0,), c, start + i + 1, None) for i, (q, t, c) in enumerate(rows)
    ]


def _course():
    # big topic 1 has leaves 2 (questions 21-25) and 3 (31-35)
    return [
        Topic(
            1,
            "Deadlocks",
            (),
            (
                Topic(2, "Conditions", _items(21, 22, 23, 24, 25)),
                Topic(3, "Cures", _items(31, 32, 33, 34, 35)),
            ),
        )
    ]


def _mastery(topics, rows, topic_id):
    return mastery(topics, _answers(*rows))[topic_id]


@pytest.mark.parametrize(
    ("graded", "right_in_last_ten", "state"),
    [
        (0, 0, "not_started"),
        (9, 9, "in_progress"),
        (10, 8, "in_progress"),
        (10, 9, "mastered"),
        (12, 9, "mastered"),
    ],
)
def test_leaf_mastery_at_its_boundaries(graded, right_in_last_ten, state):
    recent = min(graded, 10)
    rows = [(21, 2, True)] * (graded - recent)
    rows += [(21, 2, True)] * right_in_last_ten + [(21, 2, False)] * (recent - right_in_last_ten)
    m = _mastery(_course(), rows, 2)
    assert (m.state, m.graded, m.recent, m.recent_correct) == (
        state,
        graded,
        recent,
        right_in_last_ten,
    )
    assert m.subtopics_mastered is None


def test_only_the_last_ten_answers_count():
    rows = [(21, 2, False)] * 10 + [(21, 2, True)] * 10
    assert _mastery(_course(), rows, 2).state == "mastered"


def test_an_awaiting_answer_does_not_count():
    m = _mastery(_course(), [(21, 2, True)] * 9 + [(21, 2, None)], 2)
    assert m.graded == 9 and m.state == "in_progress"


def test_a_parent_is_mastered_only_when_every_subtopic_is():
    m = _mastery(_course(), [(21, 2, True)] * 10, 1)
    assert (m.state, m.subtopics_mastered) == ("in_progress", 1)
    m = _mastery(_course(), [(21, 2, True)] * 10 + [(31, 3, True)] * 10, 1)
    assert (m.state, m.subtopics_mastered) == ("mastered", 2)


def test_a_parent_with_no_answers_is_not_started():
    assert _mastery(_course(), [], 1).state == "not_started"


def test_a_big_topics_window_is_its_subtopics_answers_together():
    rows = [(21, 2, True)] * 8 + [(31, 3, False)] * 8
    m = _mastery(_course(), rows, 1)
    assert (m.graded, m.recent, m.recent_correct) == (16, 10, 2)


def test_old_answers_of_a_topic_that_got_subtopics_do_not_decide_its_state():
    m = mastery(_course(), _answers(*[(10, 1, True)] * 10))
    assert (m[1].state, m[1].subtopics_mastered, m[1].graded) == ("not_started", 0, 0)


def _ids(topics, history, topic_id, n):
    return draw(topics, history, topic_id, n)


def test_a_drawn_test_is_the_scope_cut_to_its_length():
    assert len(_ids(_course(), [], None, 10)) == 10
    assert len(_ids(_course(), [], 2, 20)) == 5


def test_the_draw_prefers_unanswered_then_last_wrong():
    history = _answers((21, 2, False), (22, 2, True), (23, 2, True), (24, 2, True), (22, 2, False))
    assert _ids(_course(), history, 2, 5) == [25, 21, 22, 23, 24]


def test_wrong_answers_come_back_least_recent_first():
    topics = [Topic(1, "t", _items(1, 2))]
    history = _answers((2, 1, False), (1, 1, False))
    assert _ids(topics, history, 1, 5) == [2, 1]


def test_an_answer_awaiting_review_counts_as_answered_not_wrong():
    topics = [Topic(1, "t", _items(1, 2, 3))]
    history = _answers((1, 1, None), (2, 1, False), (3, 1, True))
    assert _ids(topics, history, 1, 5) == [2, 1, 3]  # wrong first, then 1 (older) before 3


def test_ties_go_by_question_id():
    assert _ids([Topic(1, "t", _items(7, 3, 5))], [], 1, 5) == [3, 5, 7]


def test_a_parent_scope_is_spread_across_its_subtopics():
    drawn = _ids(_course(), [], 1, 5)
    assert [sum(q // 10 == 2 for q in drawn), sum(q // 10 == 3 for q in drawn)] == [3, 2]


def test_a_wide_scope_reaches_every_subtopic_over_successive_tests():
    topics = [Topic(i, "t", _items(i * 10, i * 10 + 1)) for i in range(1, 9)]
    history, reached = [], set()
    for _ in range(4):
        drawn = _ids(topics, history, None, 5)
        reached |= {q // 10 for q in drawn}
        history += _answers(*[(q, q // 10, True) for q in drawn], start=len(history))
    assert reached == set(range(1, 9))


def test_the_least_recently_practised_topic_goes_first():
    topics = [Topic(1, "a", _items(11)), Topic(2, "b", _items(21)), Topic(3, "c", _items(31))]
    history = _answers((21, 2, None), (11, 1, True))
    assert _ids(topics, history, None, 5) == [31, 21, 11]


def test_a_changed_question_is_never_drawn():
    topics = [
        Topic(1, "a", _items(1) + _items(2, usable=False)),
        Topic(2, "b", _items(3, usable=False)),
    ]
    assert _ids(topics, [], None, 5) == [1]
    assert _ids(topics, [], 2, 5) == []


def test_a_big_topic_without_subtopics_is_its_own_scope():
    topics = [Topic(1, "a", _items(11, 12)), Topic(2, "b", _items(21))]
    assert _ids(topics, [], 1, 5) == [11, 12]


def test_the_whole_course_follows_map_order():
    topics = [
        Topic(1, "a", (), (Topic(2, "x", _items(21)), Topic(3, "y", _items(31)))),
        Topic(4, "plain", _items(41)),
        Topic(5, "b", (), (Topic(6, "z", _items(61)),)),
    ]
    assert _ids(topics, [], None, 5) == [21, 31, 41, 61]


def test_an_unknown_scope_is_refused():
    with pytest.raises(UnknownScope):
        draw(_course(), [], 999, 5)
    with pytest.raises(InvalidTest):
        draw(_course(), [], None, 7)


def _key(kind="single", options=3, correct=(0,)):
    return Key(9, 4, kind, options if kind != "open" else 0, frozenset(correct))


def test_a_multiple_answer_is_right_only_when_the_set_matches():
    key = _key("multiple", 3, (0, 1))
    for chosen, expected in (((1, 0), True), ((0,), False), ((0, 1, 2), False)):
        assert grade(key, Given(9, chosen, None)).correct is expected
    assert grade(key, Given(9, (1, 0, 1), None)).response == (0, 1)


def test_the_same_option_twice_is_one_choice():
    answer = grade(_key(), Given(9, (0, 0), None))
    assert answer.response == (0,) and answer.correct is True


def test_an_unanswered_question_is_wrong_and_a_blank_written_answer_too():
    assert grade(_key(), Given(9, (), None)).correct is False
    assert grade(_key("open"), Given(9, None, " \n")).correct is False
    assert grade(_key("open"), Given(9, None, " a ")).correct is None
    assert grade(_key("open"), Given(9, None, " a ")).response == " a "


def test_a_written_answer_at_the_limit_is_kept_unchanged():
    text = "ăîșț😀" * 800 + "x" * 0
    text = text[:4000]
    assert grade(_key("open"), Given(9, None, text)).response == text


def _call(**kw):
    args = {"token": "t", "topic_id": None, "answers": [Given(1, (0,), None)]}
    args.update(kw)
    return lambda: check_call(args["token"], args["topic_id"], args["answers"])


_BIG = 2**63
FAULTS = [
    ("an empty token", _call(token=""), "token"),
    ("a long token", _call(token="x" * 101), "token"),
    ("no answers", _call(answers=[]), "not 0"),
    ("21 answers", _call(answers=[Given(i, (0,), None) for i in range(1, 22)]), "not 21"),
    ("a question twice", _call(answers=[Given(5, (0,), None)] * 2), "question 5 is answered twice"),
    ("a question id of 0", _call(answers=[Given(0, (0,), None)]), "question id"),
    ("a question id too large", _call(answers=[Given(_BIG, (0,), None)]), "question id"),
    ("a topic id too large", _call(topic_id=_BIG), "topic id"),
    ("both", _call(answers=[Given(6, (0,), "secret")]), "question 6"),
    ("neither", _call(answers=[Given(6, None, None)]), "question 6"),
    ("long text", _call(answers=[Given(6, None, "secret" * 1000)]), "question 6"),
    ("a negative position", _call(answers=[Given(6, (-1,), None)]), "question 6"),
    ("text for a choice", lambda: grade(_key(), Given(9, None, "secret")), "question 9"),
    ("positions for an open", lambda: grade(_key("open"), Given(9, (0,), None)), "question 9"),
    ("a position past the options", lambda: grade(_key(), Given(9, (3,), None)), "question 9"),
    ("two for single", lambda: grade(_key(), Given(9, (0, 1), None)), "question 9"),
    ("long text graded", lambda: grade(_key("open"), Given(9, None, "x" * 4001)), "question 9"),
]


@pytest.mark.parametrize(("name", "run", "names"), FAULTS, ids=[f[0] for f in FAULTS])
def test_every_fault_in_an_attempt_is_named(name, run, names):
    with pytest.raises(InvalidTest) as err:
        run()
    assert names in str(err.value) and "secret" not in str(err.value)


def test_check_id_accepts_the_edges():
    check_id("x", 1)
    check_id("x", 2**63 - 1)
    for bad in (0, -1, 2**63, True):
        with pytest.raises(InvalidTest):
            check_id("x", bad)


def test_an_answer_state_follows_its_review_and_its_question():
    a = _answers((1, 1, None), (1, 1, True), (1, 1, False))
    assert [answer_state(x, True) for x in a] == ["awaiting", "correct", "wrong"]
    assert answer_state(a[0], False) == "unreviewable" and answer_state(a[1], False) == "correct"


def _next(topics, rows):
    history = _answers(*rows)
    found = study_next(topics, history, mastery(topics, history))
    return None if found is None else found.id


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [(21, 2, True)],
        [(31, 3, False)],
        [(31, 3, True), (21, 2, True)],
        [(21, 2, True), (31, 3, True)],
        [(21, 2, True), (31, 3, True), (22, 2, False)],
    ],
)
def test_study_next_is_the_topic_a_whole_test_starts_with(rows):
    topics = _course()
    first = draw(topics, _answers(*rows), None, 5)[0]
    assert _next(topics, rows) == (2 if first < 30 else 3)


def test_study_next_skips_mastered_topics_and_topics_without_a_usable_question():
    mastered = [(21 + i % 5, 2, True) for i in range(10)]
    assert _next(_course(), [(31, 3, True), *mastered]) == 3  # 3 was practised longer ago
    assert _next(_course(), mastered) == 3
    assert _next(_course(), [*mastered, (31, 3, True)]) == 3  # 2 is first in turn, and mastered
    topics = [
        Topic(1, "No questions", ()),
        Topic(2, "All changed", _items(21, 22, usable=False)),
        Topic(3, "Usable", _items(31)),
    ]
    assert _next(topics, []) == 3


def test_study_next_is_none_when_nothing_is_left():
    mastered = [(q, t, True) for t in (2, 3) for q in [t * 10 + 1 + i % 5 for i in range(10)]]
    assert _next(_course(), mastered) is None
    assert _next([Topic(1, "All changed", _items(11, usable=False))], []) is None
    assert _next([], []) is None
