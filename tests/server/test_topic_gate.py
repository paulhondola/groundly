"""The topic gate's rules: what is refused before any search, which passages support a topic, and
whether a stored passage still matches its file."""

import pytest
from groundly_contracts.ids import CourseId
from groundly_server.modules.grounding.domain import (
    FileState,
    Passage,
    Question,
    Topic,
    TopicDraft,
    clean,
    evidence_state,
    lost_questions,
    plan,
    queries,
    shape,
    structural_rejections,
)

SHA, OTHER, THIRD = "a" * 64, "b" * 64, "c" * 64


def _file(sha=SHA, present=True, indexed=True):
    return FileState(sha, present, indexed, None)


FILES = {
    ("course", "lec.pdf"): _file(),
    ("course", "deleted.pdf"): _file(present=False),
    ("course", "waiting.pdf"): _file(indexed=False),
}


def _passage(score, *, source="course", relative_path="lec.pdf", sha256=SHA, page=1):
    handle = f"{source}/{relative_path}/{sha256}/{page}/{score}"
    return Passage(handle, source, relative_path, sha256, page, "Intro", "Threads wait.", score)


MARKER = "the present course"


def _topic(title="Deadlocks", summary="Why threads wait", **rest):
    if isinstance(rest.get("id"), int):
        rest["id"] = CourseId.of(rest["id"], MARKER)
    return TopicDraft(title, summary, **rest)


def _stored(id, title="Stored", *subtopics, questions=0):
    asked = tuple(Question(100 * id + n, "open", f"Q{n}?", False) for n in range(questions))
    return Topic(id, title, "about it", (), tuple(subtopics), asked)


def _reasons(tree, stored=()):
    return [r.reason for r in structural_rejections(clean(tree), stored, MARKER)]


def test_off_topic_node_rejects_whole_tree_with_score_and_nearest():
    tree = [_topic(subtopics=(_topic("French Revolution"),))]
    nearest = _passage(-5.0, page=2)

    topics, rejections = plan(tree, [[_passage(3.0)], [_passage(-7.0), nearest]], FILES)

    assert topics == []
    (rejection,) = rejections
    assert rejection.path == ("Deadlocks", "French Revolution")
    assert rejection.reason == "below_relevance_cutoff"
    assert "needs a score of 1.0" in rejection.detail
    assert (rejection.score, rejection.nearest) == (-5.0, nearest)

    # a failing big topic does not hide its subtopic's failure
    _, rejections = plan(tree, [[_passage(-5.0)], [_passage(-5.0)]], FILES)
    assert [r.path for r in rejections] == [("Deadlocks",), ("Deadlocks", "French Revolution")]


def test_score_exactly_at_cutoff_passes_and_below_is_rejected():
    at = _passage(1.0)
    topics, rejections = plan([_topic()], [[at]], FILES)
    assert rejections == []
    assert [t.sources for t in topics] == [(at,)]

    topics, rejections = plan([_topic()], [[_passage(0.999)]], FILES)
    assert topics == []
    assert [(r.reason, r.score) for r in rejections] == [("below_relevance_cutoff", 0.999)]


def test_an_accepted_tree_keeps_its_shape_and_ids():
    tree = [_topic(id=4, subtopics=(_topic("Detection", "Finding the cycle"),)), _topic("Locks")]
    first, second, third = _passage(2.0, page=1), _passage(2.0, page=2), _passage(2.0, page=3)

    (big, other), rejections = plan(tree, [[first], [second], [third]], FILES)

    assert rejections == []
    assert (big.id, big.title, big.summary, big.sources) == (
        CourseId.of(4, MARKER),
        "Deadlocks",
        "Why threads wait",
        (first,),
    )
    (sub,) = big.subtopics
    assert (sub.id, sub.title, sub.sources) == (None, "Detection", (second,))
    assert (other.title, other.sources, other.subtopics) == ("Locks", (third,), ())


def test_sources_are_the_best_five_at_or_above_the_cutoff():
    scores = [0.5, 4.0, 0.999, 1.0, 7.0, 2.0, -3.0, 6.0, 1.5, 3.0, 5.0, 0.0]
    topics, _ = plan([_topic()], [[_passage(s) for s in scores]], FILES)
    assert [p.score for p in topics[0].sources] == [7.0, 6.0, 5.0, 4.0, 3.0]

    topics, _ = plan([_topic()], [[_passage(s) for s in (0.999, 1.0, 2.0)]], FILES)
    assert [p.score for p in topics[0].sources] == [2.0, 1.0]


@pytest.mark.parametrize(
    "unusable",
    [
        {"sha256": OTHER},
        {"relative_path": "deleted.pdf"},
        {"relative_path": "waiting.pdf"},
        {"relative_path": "unknown.pdf"},
        {"source": "unknown"},
    ],
    ids=[
        "another revision",
        "file not found by the scan",
        "file without an outcome",
        "unknown file",
        "unknown source",
    ],
)
def test_only_usable_passages_count(unusable):
    good = _passage(2.0)
    topics, rejections = plan([_topic()], [[_passage(9.0, **unusable), good]], FILES)
    assert rejections == []
    assert topics[0].sources == (good,)


def test_the_nearest_passage_is_the_best_usable_one_or_none():
    best, worse = _passage(0.9, page=2), _passage(0.2, page=3)
    stale = _passage(9.0, sha256=OTHER)
    _, (rejection,) = plan([_topic()], [[worse, stale, best]], FILES)
    assert (rejection.reason, rejection.score, rejection.nearest) == (
        "below_relevance_cutoff",
        0.9,
        best,
    )
    _, (rejection,) = plan([_topic()], [[stale]], FILES)
    assert (rejection.reason, rejection.score, rejection.nearest) == (
        "below_relevance_cutoff",
        None,
        None,
    )


def test_a_shape_is_the_nested_ids_titles_and_summaries_without_questions():
    stored = [_stored(1, "A", _stored(2, "B", questions=1), questions=0), _stored(3, "C")]
    assert shape(stored) == (
        (1, "A", "about it", ((2, "B", "about it", ()),)),
        (3, "C", "about it", ()),
    )


def test_queries_follow_the_tree_order():
    tree = [_topic("A", "a", subtopics=(_topic("B", "b"),)), _topic("C", "c")]
    assert queries(tree) == ["A\na", "B\nb", "C\nc"]


def test_clean_strips_titles_and_summaries_on_both_levels():
    tree = [_topic(" A ", "\na\n", id=1, subtopics=(_topic("B\t", " b "),))]
    assert clean(tree) == (_topic("A", "a", id=1, subtopics=(_topic("B", "b"),)),)


@pytest.mark.parametrize("size, expected", [(0, ["empty_tree"]), (1, [])])
def test_empty_tree(size, expected):
    assert _reasons([_topic()] * size) == expected


@pytest.mark.parametrize("subtopics, expected", [(75, []), (76, ["too_large"])])
def test_too_large_counts_both_levels_and_is_reported_alone(subtopics, expected):
    fault = _topic(title="") if expected else _topic()
    tree = [_topic(subtopics=(_topic(),) * subtopics), fault] + [_topic()] * 73
    assert len(tree) + subtopics in (150, 151)
    assert _reasons(tree) == expected


@pytest.mark.parametrize(
    "topic, expected",
    [
        (_topic(title="x" * 200), []),
        (_topic(title=f"  {'x' * 200}  "), []),
        (_topic(title="x" * 201), ["invalid_text"]),
        (_topic(summary="x" * 500), []),
        (_topic(summary="x" * 501), ["invalid_text"]),
        (_topic(title=" \n "), ["invalid_text"]),
        (_topic(summary=""), ["invalid_text"]),
    ],
)
def test_invalid_text(topic, expected):
    assert _reasons([topic]) == expected


def test_an_untitled_topic_is_named_by_its_position():
    tree = [_topic(), _topic(title="  ", subtopics=(_topic(), _topic(title="")))]
    paths = [r.path for r in structural_rejections(clean(tree), (), MARKER)]
    assert paths == [("#2",), ("#2", "#2")]


def test_too_deep():
    assert _reasons([_topic(subtopics=(_topic(),))]) == []
    deep = [_topic("A", subtopics=(_topic("B", subtopics=(_topic("C"),)),))]
    (rejection,) = structural_rejections(deep, (), MARKER)
    assert (rejection.reason, rejection.path) == ("too_deep", ("A", "B"))


def test_unknown_topic_id():
    assert _reasons([_topic(id=7)], [_stored(7)]) == []
    assert _reasons([_topic(id=8)], [_stored(7)]) == ["unknown_topic_id"]


def test_duplicate_topic_id_is_found_across_levels():
    stored = [_stored(7, "A", _stored(8, "B"))]
    assert _reasons([_topic(id=7, subtopics=(_topic(id=8),))], stored) == []
    assert _reasons([_topic(id=7, subtopics=(_topic(id=7),))], stored) == ["duplicate_topic_id"]


def test_leaving_out_a_topic_with_questions_names_its_stored_path():
    stored = [
        _stored(12, "Locks", questions=3),
        _stored(13, "Big", _stored(14, "Sub", questions=1), _stored(15, "Other")),
        _stored(16, "Empty"),
    ]
    found = structural_rejections(clean([_topic("Anything")]), stored, MARKER)
    assert [(r.reason, r.path) for r in found] == [
        ("topic_has_questions", ("Locks",)),
        ("topic_has_questions", ("Big", "Sub")),
    ]
    assert (
        found[0].detail
        == f"it has 3 questions — keep it with id {CourseId.of(12, MARKER)}, or remove its questions first"
    )
    assert (
        found[1].detail
        == f"it has 1 question — keep it with id {CourseId.of(14, MARKER)}, or remove its questions first"
    )


def test_a_topic_with_questions_cannot_be_sent_with_subtopics():
    stored = [_stored(12, "Locks", questions=3)]
    tree = [_topic("Mutexes", id=12, subtopics=(_topic("Spin"),))]
    (rejection,) = structural_rejections(clean(tree), stored, MARKER)
    assert (rejection.reason, rejection.path) == ("topic_has_questions", ("Mutexes",))
    assert rejection.detail == (
        "it has 3 questions, and a topic with subtopics can't hold any — keep it without "
        "subtopics, or remove its questions first"
    )
    stored = [_stored(13, "Big", _stored(14, "Sub", questions=1))]
    tree = [_topic("Big", id=13, subtopics=(_topic("Sub", id=14, subtopics=(_topic("X"),)),))]
    assert "topic_has_questions" in _reasons(tree, stored)


def test_a_topic_with_questions_may_be_renamed_moved_or_made_a_big_topic():
    stored = [
        _stored(12, "Locks", questions=3),
        _stored(13, "Big", _stored(14, "Sub", questions=1)),
    ]
    renamed = [_topic("Mutexes", id=12), _topic("Big", id=13, subtopics=(_topic("S", id=14),))]
    assert _reasons(renamed, stored) == []
    moved = [_topic("Big", id=13, subtopics=(_topic("Locks", id=12), _topic("Sub", id=14)))]
    assert _reasons(moved, stored) == []
    big = [_topic("Locks", id=12), _topic("Sub", id=14), _topic("Big", id=13)]
    assert _reasons(big, stored) == []


def test_a_topic_without_questions_may_be_left_out():
    stored = [_stored(1, "A"), _stored(2, "Big", _stored(3, "Kept", questions=2))]
    tree = [_topic("Kept", id=3)]
    assert _reasons(tree, stored) == []


def test_topic_has_questions_comes_with_the_other_faults_but_not_the_whole_tree_ones():
    stored = [_stored(12, "Locks", questions=3)]
    assert _reasons([_topic(title=""), _topic("New", id=9)], stored) == [
        "invalid_text",
        "unknown_topic_id",
        "topic_has_questions",
    ]
    assert _reasons([], stored) == ["empty_tree"]
    tree = [_topic()] * 151
    assert _reasons(tree, stored) == ["too_large"]


def test_every_fault_in_a_tree_is_reported():
    assert _reasons([_topic(title=""), _topic(id=9)]) == ["invalid_text", "unknown_topic_id"]


def test_lost_questions_names_what_goes_and_what_is_split():
    kept, removed = _stored(1, questions=1), _stored(2, questions=1)
    split, sub_removed = _stored(3, questions=2), _stored(5, questions=1)
    empty = _stored(6)
    parent = _stored(4, "Stored", sub_removed)
    stored = [kept, removed, split, parent, empty]
    tree = [_topic(id=1), _topic(id=3, subtopics=(_topic(),)), _topic(id=4)]

    assert lost_questions(stored, tree) == [
        (removed, "removed"),
        (split, "split"),
        (sub_removed, "removed"),
    ]
    # a repeated id is split when any of its occurrences has subtopics
    repeated = [_topic(id=1, subtopics=(_topic(),)), _topic(id=1)]
    assert lost_questions([kept], repeated) == [(kept, "split")]


@pytest.mark.parametrize(
    "confirmed, present, expected",
    [
        (None, SHA, "current"),
        (OTHER, OTHER, "current"),
        (OTHER, SHA, "current"),
        (None, OTHER, "changed"),
        (OTHER, THIRD, "changed"),
        (None, None, "removed"),  # not found by the last scan, or no file at all
    ],
)
def test_evidence_state(confirmed, present, expected):
    assert evidence_state(SHA, confirmed, present, None) == expected
