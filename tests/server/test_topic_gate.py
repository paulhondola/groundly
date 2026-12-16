"""The topic gate's rules: what is refused before any search, which passages support a topic, and
whether a stored passage still matches its file."""

import pytest
from groundly_server.modules.grounding.domain import (
    FileState,
    Passage,
    TopicDraft,
    clean,
    evidence_state,
    plan,
    queries,
    structural_rejections,
)

SHA, OTHER, THIRD = "a" * 64, "b" * 64, "c" * 64
FILES = {
    ("course", "lec.pdf"): FileState(SHA, present=True),
    ("course", "deleted.pdf"): FileState(SHA, present=False),
}


def _passage(score, *, source="course", relative_path="lec.pdf", sha256=SHA, page=1):
    handle = f"{source}/{relative_path}/{sha256}/{page}/{score}"
    return Passage(handle, source, relative_path, sha256, page, "Intro", "Threads wait.", score)


def _topic(title="Deadlocks", summary="Why threads wait", **rest):
    return TopicDraft(title, summary, **rest)


def _reasons(tree, known_ids=frozenset()):
    return [r.reason for r in structural_rejections(clean(tree), known_ids)]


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
        4,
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
        {"relative_path": "unknown.pdf"},
        {"source": "unknown"},
    ],
    ids=["another revision", "file not found by the scan", "unknown file", "unknown source"],
)
def test_only_present_passages_count(unusable):
    good = _passage(2.0)
    topics, rejections = plan([_topic()], [[_passage(9.0, **unusable), good]], FILES)
    assert rejections == []
    assert topics[0].sources == (good,)


def test_outdated_sources_are_named_as_such():
    nearest = _passage(0.5)
    outdated = _passage(5.0, sha256=OTHER)

    _, (rejection,) = plan([_topic()], [[outdated, nearest]], FILES)
    assert rejection.reason == "sources_outdated"
    assert "`groundly index`" in rejection.detail
    assert (rejection.score, rejection.nearest) == (0.5, nearest)

    _, (rejection,) = plan([_topic()], [[outdated]], FILES)
    assert rejection.reason == "sources_outdated"
    assert (rejection.score, rejection.nearest) == (None, None)

    _, (rejection,) = plan([_topic()], [[_passage(0.9, sha256=OTHER), nearest]], FILES)
    assert rejection.reason == "below_relevance_cutoff"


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
    paths = [r.path for r in structural_rejections(clean(tree), frozenset())]
    assert paths == [("#2",), ("#2", "#2")]


def test_too_deep():
    assert _reasons([_topic(subtopics=(_topic(),))]) == []
    deep = [_topic("A", subtopics=(_topic("B", subtopics=(_topic("C"),)),))]
    (rejection,) = structural_rejections(deep, frozenset())
    assert (rejection.reason, rejection.path) == ("too_deep", ("A", "B"))


def test_unknown_topic_id():
    assert _reasons([_topic(id=7)], {7}) == []
    assert _reasons([_topic(id=8)], {7}) == ["unknown_topic_id"]


def test_duplicate_topic_id_is_found_across_levels():
    assert _reasons([_topic(id=7, subtopics=(_topic(id=8),))], {7, 8}) == []
    assert _reasons([_topic(id=7, subtopics=(_topic(id=7),))], {7, 8}) == ["duplicate_topic_id"]


def test_every_fault_in_a_tree_is_reported():
    assert _reasons([_topic(title=""), _topic(id=9)]) == ["invalid_text", "unknown_topic_id"]


@pytest.mark.parametrize(
    "confirmed, file, expected",
    [
        (None, FileState(SHA, present=True), "current"),
        (OTHER, FileState(OTHER, present=True), "current"),
        (OTHER, FileState(SHA, present=True), "current"),
        (None, FileState(OTHER, present=True), "changed"),
        (OTHER, FileState(THIRD, present=True), "changed"),
        (None, FileState(SHA, present=False), "removed"),
        (None, None, "removed"),
    ],
)
def test_evidence_state(confirmed, file, expected):
    assert evidence_state(SHA, confirmed, file) == expected
