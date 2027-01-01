"""Topic IDs as hosts see them: a number and its course's tag."""

import pytest
from groundly_contracts.ids import CourseId, MalformedId

MARKER = "2026-12-31T10:00:00+00:00"
TAG = "cdrl"  # fixed, so the rule can't change unnoticed


def test_an_id_round_trips():
    made = CourseId.of(42, MARKER)
    assert CourseId.parse(str(made)) == made
    assert (made.number, str(made)) == (42, f"42-{made.tag}")


def test_the_tag_of_a_marker_never_changes():
    assert str(CourseId.of(42, MARKER)) == f"42-{TAG}"


def test_two_courses_have_two_tags():
    assert CourseId.of(1, MARKER).tag != CourseId.of(1, "another").tag


@pytest.mark.parametrize(
    "raw",
    [
        "42",
        "42-",
        "-k7f3",
        "042-k7f3",
        "0-k7f3",
        "42-K7F3",
        "42-k7f1",
        "42-k7f33",
        " 42-k7f3",
        "42-k7f3\n",
        "٤٢-k7f3",
        "1234567890123456789-k7f3",
        "",
    ],
)
def test_anything_else_is_refused(raw):
    with pytest.raises(MalformedId):
        CourseId.parse(raw)


def test_the_refusal_shows_only_the_start_of_a_long_text():
    with pytest.raises(MalformedId) as refused:
        CourseId.parse("x" * 40 + "y" * 260)
    assert str(refused.value) == f"{'x' * 40!r} is not an ID — copy it whole, as in 42-k7f3"
