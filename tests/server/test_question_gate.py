import subprocess
import sys

import pytest
from groundly_server.modules.grounding.domain import (
    Checked,
    Fault,
    FileState,
    Option,
    Passage,
    QuestionDraft,
    clean_question,
    question_query,
    same_text,
    settle,
    structural_fault,
)

SHA = "a" * 64


def single(**changes) -> QuestionDraft:
    base = QuestionDraft(
        "single", "Why?", None, (Option("a", True), Option("b", False)), None, ("h1",)
    )
    return QuestionDraft(**{**base.__dict__, **changes})


def multiple(**changes) -> QuestionDraft:
    options = (Option("a", True), Option("b", True), Option("c", False))
    return single(**{"kind": "multiple", "options": options, **changes})


def open_question(**changes) -> QuestionDraft:
    return single(**{"kind": "open", "options": (), "reference_answer": "Because.", **changes})


def options(count: int, correct: int) -> tuple[Option, ...]:
    return tuple(Option(f"option {i}", i < correct) for i in range(count))


def reason(q: QuestionDraft, stems=frozenset(), stored: int = 0) -> str | None:
    fault = structural_fault(clean_question(q), stems, stored)
    return fault.reason if fault else None


def test_a_sound_question_of_each_kind_passes():
    assert reason(single()) is None
    assert reason(multiple()) is None
    assert reason(open_question()) is None
    assert reason(single(code="x = 1")) is None


@pytest.mark.parametrize(
    ("make", "field", "limit"),
    [
        (single, "stem", 500),
        (single, "code", 2_000),
        (open_question, "reference_answer", 1_000),
    ],
)
def test_text_limits_are_inclusive(make, field, limit):
    assert reason(make(**{field: "x" * limit})) is None
    fault = structural_fault(clean_question(make(**{field: "x" * (limit + 1)})), frozenset(), 0)
    assert fault and fault.reason == "invalid_text"
    assert str(limit) in fault.detail


def test_an_option_may_have_300_characters():
    long = (Option("x" * 300, True), Option("b", False))
    assert reason(single(options=long)) is None
    too_long = (Option("x" * 301, True), Option("b", False))
    fault = structural_fault(clean_question(single(options=too_long)), frozenset(), 0)
    assert fault and fault.reason == "invalid_text" and "300" in fault.detail


def test_empty_text_is_invalid():
    assert reason(single(stem="  ")) == "invalid_text"
    assert reason(single(options=(Option(" ", True), Option("b", False)))) == "invalid_text"
    assert reason(open_question(reference_answer=None)) == "invalid_text"
    assert reason(open_question(reference_answer="  ")) == "invalid_text"


def test_text_the_kind_does_not_allow_is_invalid():
    assert reason(single(reference_answer="Because.")) == "invalid_text"
    assert reason(multiple(reference_answer="Because.")) == "invalid_text"
    assert reason(open_question(code="x = 1")) == "invalid_text"
    assert reason(open_question(options=(Option("a", True),))) == "invalid_text"


def test_empty_optional_text_counts_as_not_given():
    for code in ("", "\n  \n\n"):
        assert clean_question(single(code=code)).code is None
    assert clean_question(single(reference_answer="  ")).reference_answer is None
    assert reason(single(code="", reference_answer="")) is None
    assert reason(open_question(code="", options=())) is None


def test_clean_question_strips_text_and_repeated_handles():
    q = clean_question(
        single(
            stem="  Why?\n",
            options=(Option(" a ", True), Option("b", False)),
            handles=("h2", "h1", "h2", "h1"),
        )
    )
    assert q.stem == "Why?"
    assert [o.text for o in q.options] == ["a", "b"]
    assert q.handles == ("h2", "h1")
    assert clean_question(open_question(reference_answer=" Because. ")).reference_answer == (
        "Because."
    )


def test_code_keeps_its_indentation_and_inner_blank_lines():
    body = "    int x;\n\n    x++;"
    for padded in (body, f"\n\n{body}\n\n", f"  \n\t\n{body}\n  \n", f"\r\n{body}\r\n\r\n"):
        assert clean_question(single(code=padded)).code == body


def test_code_blank_lines_go_whatever_their_line_ending():
    assert clean_question(single(code="\r\n\r\n  a\r\n  b\r\n\r\n")).code == "  a\r\n  b"
    assert clean_question(single(code="\n  a  \n \n")).code == "  a  "
    assert clean_question(single(code="  a  ")).code == "  a  "
    assert clean_question(single(code=" \r\n\t\n")).code is None


@pytest.mark.parametrize(
    "code",
    [
        pytest.param("x" + "\r\n" * 40 + "x", id="short-crlf-run"),  # exponential if backtracking
        pytest.param("x" + "\r\n" * 50_000 + "x", id="long-crlf-run"),  # quadratic if rescanned
        pytest.param("x" + "\n " * 50_000 + "x", id="long-space-run"),
    ],
)
def test_cleaning_code_takes_linear_time(code):
    # A subprocess, so a backtracking pattern fails the test instead of freezing the run.
    script = (
        "import sys\n"
        "from groundly_server.modules.grounding.domain import QuestionDraft, clean_question\n"
        "clean_question(QuestionDraft('single', 's', sys.stdin.read(), (), None, ()))\n"
    )
    subprocess.run([sys.executable, "-c", script], input=code, text=True, check=True, timeout=5)


@pytest.mark.parametrize("count", [2, 6])
def test_a_single_question_takes_two_to_six_options(count):
    assert reason(single(options=options(count, 1))) is None


@pytest.mark.parametrize(("count", "correct"), [(1, 1), (7, 1), (3, 2), (3, 0)])
def test_a_single_question_with_a_wrong_key_is_refused(count, correct):
    assert reason(single(options=options(count, correct))) == "wrong_answer_key"


@pytest.mark.parametrize("count", [3, 8])
def test_a_multiple_question_takes_three_to_eight_options(count):
    assert reason(multiple(options=options(count, 2))) is None


@pytest.mark.parametrize(("count", "correct"), [(2, 2), (9, 2), (4, 1), (4, 4), (4, 0)])
def test_a_multiple_question_with_a_wrong_key_is_refused(count, correct):
    assert reason(multiple(options=options(count, correct))) == "wrong_answer_key"


def test_options_and_stems_are_the_same_ignoring_case_and_space():
    same = (Option("Mutex", True), Option(" mutex ", False))
    assert reason(single(options=same)) == "duplicate_option"
    assert same_text(" Mutex ") == same_text("mutex")
    assert reason(single(stem="Why?"), stems={same_text(" WHY? ")}) == "duplicate_question"


def test_kinds_that_are_not_questions_yet_or_at_all():
    fault = structural_fault(clean_question(single(kind="code")), frozenset(), 0)
    assert fault and fault.reason == "code_questions_unsupported"
    assert "single, multiple or open" in fault.detail
    assert reason(single(kind="essay")) == "unknown_kind"
    assert reason(single(kind="")) == "unknown_kind"


def test_a_question_cites_one_to_five_different_handles():
    assert reason(single(handles=())) == "wrong_citation_count"
    five = tuple(f"h{i}" for i in range(5))
    assert reason(single(handles=five)) is None
    assert reason(single(handles=(*five, "h5"))) == "wrong_citation_count"
    assert reason(single(handles=(*five, "h0", "h1"))) is None


def test_the_bank_holds_200_questions():
    assert reason(single(), stored=199) is None
    assert reason(single(), stored=200) == "bank_full"


def test_the_first_fault_is_reported():
    bad_key = options(1, 1)
    long_text = "x" * 501
    cases = [
        (single(kind="essay", stem=""), "unknown_kind"),
        (single(stem=""), "invalid_text"),
        (single(stem="", options=bad_key), "invalid_text"),
        (single(options=bad_key, handles=()), "wrong_answer_key"),
        (single(options=(Option("a", True), Option("A", False)), handles=()), "duplicate_option"),
        (single(handles=()), "wrong_citation_count"),
        (single(stem=long_text, kind="code"), "code_questions_unsupported"),
    ]
    for q, expected in cases:
        assert reason(q, stems={same_text(q.stem)}, stored=200) == expected
    assert reason(single(), stems={same_text("Why?")}, stored=200) == "duplicate_question"
    assert reason(single(), stored=200) == "bank_full"


def test_the_query_is_the_stem_the_code_and_the_right_answers():
    q = clean_question(
        single(
            stem="Why?",
            code="x = 1",
            options=(Option("right", True), Option("wrong", False), Option("also", True)),
        )
    )
    assert question_query(q) == "Why?\nx = 1\nright\nalso"
    assert question_query(clean_question(open_question())) == "Why?\nBecause."


def passage(path: str = "a.pdf", sha: str = SHA, source: str = "course") -> Passage:
    return Passage("h", source, path, sha, 1, None, "text")


def checked(index: int, stem: str, **changes) -> Checked:
    base = Checked(index, single(stem=stem), (passage(),), None, True)
    return Checked(**{**base.__dict__, **changes})


def _file(sha=SHA, present=True, indexed=True, cause=None):
    return {("course", "a.pdf"): FileState(sha, present, indexed, cause)}


FILES = _file()


def test_of_two_questions_with_one_stem_the_second_is_the_duplicate():
    accepted, rejected = settle([checked(0, "Why?"), checked(1, " why? ")], set(), 0, FILES)
    assert [c.index for c in accepted] == [0]
    assert [(i, f.reason) for i, f in rejected] == [(1, "duplicate_question")]


def test_a_rejected_question_does_not_make_its_twin_a_duplicate():
    fault = checked(0, "Why?", found=False)
    accepted, rejected = settle([fault, checked(1, "Why?")], set(), 0, FILES)
    assert [c.index for c in accepted] == [1]
    assert [i for i, _ in rejected] == [0]


def test_accepted_questions_fill_the_bank():
    accepted, rejected = settle([checked(0, "One"), checked(1, "Two")], set(), 199, FILES)
    assert [c.index for c in accepted] == [0]
    assert [(i, f.reason) for i, f in rejected] == [(1, "bank_full")]


@pytest.mark.parametrize(
    "files, why",
    [
        (
            _file("b" * 64, indexed=False, cause="changed since it was indexed"),
            "'a.pdf' changed since it was indexed",
        ),
        (
            _file(indexed=False, cause="couldn't be read: locked"),
            "'a.pdf' couldn't be read: locked",
        ),
        (_file(present=False), "'a.pdf' is no longer in the course's folders"),
        ({}, "'a.pdf' is no longer in the course's folders"),
        (
            _file("b" * 64),
            (
                "'a.pdf' changed during this check — search again and cite a passage from the new "
                "results"
            ),
        ),
    ],
    ids=["waiting", "unread", "not found", "unknown", "indexed again"],
)
def test_a_passage_that_is_not_usable_is_outdated_and_says_why(files, why):
    _, rejected = settle([checked(0, "Why?")], set(), 0, files)
    [(index, fault)] = rejected
    assert (index, fault.reason) == (0, "sources_outdated")
    assert fault.detail.startswith(why)


def test_a_question_whose_search_found_no_cited_passage_is_not_answerable():
    _, rejected = settle([checked(0, "Why?", found=False)], set(), 0, FILES)
    assert [f.reason for _, f in rejected] == ["not_answerable_from_sources"]


def test_when_several_faults_apply_the_order_is_fixed():
    missing = Fault("unknown_passage", "gone")
    everything = checked(0, "Why?", fault=missing, found=False)
    changed = _file("b" * 64)

    def first(stems, stored, files):
        _, rejected = settle([everything], stems, stored, files)
        return rejected[0][1].reason

    assert first({same_text("Why?")}, 200, changed) == "duplicate_question"
    assert first(set(), 200, changed) == "bank_full"
    assert first(set(), 0, changed) == "unknown_passage"
    outdated_only = checked(0, "Why?", found=False)
    assert settle([outdated_only], set(), 0, changed)[1][0][1].reason == "sources_outdated"
    assert settle([outdated_only], set(), 0, FILES)[1][0][1].reason == "not_answerable_from_sources"
