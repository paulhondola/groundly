"""The question gate's rules: what a question must look like and which passages it needs. The
gate shows that a question is well formed and about the passages it cites. It never shows that
an answer key is right, and no text may say so."""

from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from typing import Literal

from groundly_server.modules.grounding.domain.evidence import (
    Evidence,
    Files,
    Passage,
    usable,
)

MAX_QUESTIONS, MAX_BANK, MAX_HANDLES = 50, 200, 5
MAX_STEM, MAX_CODE, MAX_OPTION, MAX_ANSWER = 500, 2_000, 300, 1_000
QUESTION_POOL, QUESTION_PROFILE = 20, "question-gate-1"
QUESTION_CHANNELS, QUESTION_DEPTH, QUESTION_FUSION = ("dense", "sparse", "bm25"), 50, "rrf"

QuestionReason = Literal[
    "unknown_topic_id",
    "not_a_leaf_topic",
    "no_questions",
    "too_large",
    "code_questions_unsupported",
    "unknown_kind",
    "invalid_text",
    "wrong_answer_key",
    "duplicate_option",
    "wrong_citation_count",
    "duplicate_question",
    "bank_full",
    "index_incomplete",
    "unknown_passage",
    "sources_outdated",
    "not_answerable_from_sources",
]

# kind -> (fewest options, most options)
_OPTION_COUNTS = {"single": (2, 6), "multiple": (3, 8)}


class TopicChanged(RuntimeError):
    def __init__(self, topic_id: int, *, replaced: bool = False) -> None:
        what = (
            "the subject was replaced while these questions were being checked"
            if replaced
            else f"topic {topic_id} was removed or given subtopics while its questions were "
            "being checked"
        )
        super().__init__(f"{what} — nothing was stored, call outline")


class UnknownQuestions(LookupError):
    def __init__(self, subject: str, ids: Sequence[int]) -> None:
        super().__init__(
            f"{subject} has no question {', '.join(map(str, ids))} — nothing was removed"
        )


@dataclass(frozen=True)
class Question:
    """A stored question as a topic lists it: never its options, code or answer."""

    id: int
    kind: str
    stem: str
    source_changed: bool  # none of its passages is current


@dataclass(frozen=True)
class Option:
    text: str
    correct: bool


@dataclass(frozen=True)
class StoredQuestion:
    """A stored question in full. An option's position is its index; `sources` keep citation
    order."""

    id: int
    topic_id: int
    kind: str
    stem: str
    code: str | None
    options: tuple[Option, ...]
    reference_answer: str | None
    sources: tuple[Evidence, ...]


@dataclass(frozen=True)
class QuestionDraft:
    kind: str
    stem: str
    code: str | None
    options: tuple[Option, ...]
    reference_answer: str | None
    handles: tuple[str, ...]


@dataclass(frozen=True)
class Fault:
    reason: QuestionReason
    detail: str


@dataclass(frozen=True)
class Checked:
    """A structurally sound question with what RAG said about it. `fault` is set when a cited
    passage is missing or outdated; `found` when the search returned a cited passage."""

    index: int
    question: QuestionDraft
    passages: tuple[Passage, ...]
    fault: Fault | None
    found: bool


def _code(code: str | None) -> str | None:
    """Only blank lines at the start and end go: indentation is part of the code."""
    if code is None or not code.strip():
        return None
    # String scans, not regexes: the text is unbounded here, and a pattern over blank-line runs
    # backtracks.
    head = code[: len(code) - len(code.lstrip())]
    code = code[head.rfind("\n") + 1 :]
    end = code.find("\n", len(code.rstrip()))
    return code if end == -1 else code[:end].removesuffix("\r")


def clean_question(draft: QuestionDraft) -> QuestionDraft:
    answer = draft.reference_answer.strip() if draft.reference_answer is not None else None
    return replace(
        draft,
        stem=draft.stem.strip(),
        code=_code(draft.code),
        options=tuple(Option(o.text.strip(), o.correct) for o in draft.options),
        reference_answer=answer or None,
        handles=tuple(dict.fromkeys(draft.handles)),
    )


def same_text(text: str) -> str:
    """The key two equal stems or options share."""
    return text.strip().casefold()


def _invalid_text(q: QuestionDraft) -> Fault | None:
    def fault(detail: str) -> Fault:
        return Fault("invalid_text", detail)

    def sized(name: str, text: str, limit: int) -> Fault | None:
        if not text:
            return fault(f"the {name} is empty")
        if len(text) > limit:
            return fault(f"the {name} is {len(text)} characters; the limit is {limit}")
        return None

    if problem := sized("stem", q.stem, MAX_STEM):
        return problem
    if q.code is not None:
        if q.kind == "open":
            return fault("an open question cannot have code — use single or multiple")
        if len(q.code) > MAX_CODE:
            return fault(f"the code is {len(q.code)} characters; the limit is {MAX_CODE}")
    if q.kind == "open":
        if q.options:
            return fault("an open question cannot have options — give a reference_answer")
        return sized("reference answer", q.reference_answer or "", MAX_ANSWER)
    if q.reference_answer is not None:
        return fault(f"a {q.kind} question cannot have a reference_answer — use open")
    for number, option in enumerate(q.options, start=1):
        if problem := sized(f"option {number}", option.text, MAX_OPTION):
            return problem
    return None


def _answer_key(q: QuestionDraft) -> Fault | None:
    if q.kind == "open":
        return None
    low, high = _OPTION_COUNTS[q.kind]
    count = len(q.options)
    correct = sum(o.correct for o in q.options)
    if not low <= count <= high:
        detail = f"a {q.kind} question needs {low} to {high} options; this one has {count}"
        return Fault("wrong_answer_key", detail)
    if q.kind == "single" and correct != 1:
        detail = f"a single question needs exactly one correct option; this one has {correct}"
        return Fault("wrong_answer_key", detail)
    if q.kind == "multiple" and not 2 <= correct < count:
        detail = "a multiple question needs at least two correct options and at least one wrong"
        return Fault("wrong_answer_key", detail)
    return None


def _room(q: QuestionDraft, stems: AbstractSet[str], stored: int) -> Fault | None:
    if same_text(q.stem) in stems:
        return Fault(
            "duplicate_question", "this topic already has this question — write a different one"
        )
    if stored >= MAX_BANK:
        return Fault("bank_full", f"this topic holds the most it can, {MAX_BANK} questions")
    return None


def structural_fault(q: QuestionDraft, stems: AbstractSet[str], stored: int) -> Fault | None:
    """The first fault that needs no search, over a cleaned question. `stems` holds the
    `same_text` keys of the topic's stored questions, `stored` their number."""
    if q.kind == "code":
        return Fault(
            "code_questions_unsupported",
            "questions answered by writing code aren't supported yet — use single, multiple "
            "or open",
        )
    if q.kind not in ("single", "multiple", "open"):
        return Fault("unknown_kind", f"kind {q.kind!r} is none of single, multiple or open")
    if fault := _invalid_text(q) or _answer_key(q):
        return fault
    if len({same_text(o.text) for o in q.options}) < len(q.options):
        return Fault("duplicate_option", "two options are the same — make each one different")
    if not 1 <= len(q.handles) <= MAX_HANDLES:
        detail = (
            f"cite 1 to {MAX_HANDLES} different passages by their handle; "
            f"this question cites {len(q.handles)}"
        )
        return Fault("wrong_citation_count", detail)
    return _room(q, stems, stored)


def question_query(q: QuestionDraft) -> str:
    """The question's own text, which the index must be able to match to a cited passage."""
    answer = (
        [q.reference_answer or ""] if q.kind == "open" else [o.text for o in q.options if o.correct]
    )
    return "\n".join([q.stem, *([q.code] if q.code else []), *answer])


def outdated(passages: Sequence[Passage], files: Files) -> Fault | None:
    for p in passages:
        if usable(p, files):
            continue
        file = files.get((p.source, p.relative_path))
        if file is None or not file.present:
            why = (
                "is no longer in the course's folders — search again and cite a passage from "
                "the new results"
            )
        else:
            why = file.cause or (
                "changed during this check — search again and cite a passage from the new results"
            )
        return Fault("sources_outdated", f"{p.relative_path!r} {why}")
    return None


def settle(
    checked: Sequence[Checked], stems: AbstractSet[str], stored: int, files: Files
) -> tuple[list[Checked], list[tuple[int, Fault]]]:
    """Decide each question in call order. An accepted question's stem and place count against
    the ones after it; a rejected one counts for nothing."""
    seen, count = set(stems), stored
    accepted: list[Checked] = []
    rejected: list[tuple[int, Fault]] = []
    for c in checked:
        fault = _room(c.question, seen, count) or c.fault or outdated(c.passages, files)
        if fault is None and not c.found:
            fault = Fault(
                "not_answerable_from_sources",
                "searching the course for this question's own text didn't return any passage "
                "it cites — cite the passages it is drawn from, or rewrite it from them",
            )
        if fault:
            rejected.append((c.index, fault))
        else:
            accepted.append(c)
            seen.add(same_text(c.question.stem))
            count += 1
    return accepted, rejected
