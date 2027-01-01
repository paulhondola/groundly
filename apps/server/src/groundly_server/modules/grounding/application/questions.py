"""Put questions through the gate and store the ones that pass; remove stored ones."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from groundly_contracts.api import (
    AcceptedQuestion,
    QuestionRejection,
    QuestionResult,
    QuestionsRemoved,
)
from groundly_contracts.ids import CourseId
from groundly_contracts.rag import HANDLE_PATTERN, RagBatchSearchRequest, RagPassagesRequest
from mediary.cqrs import Command, command

from groundly_server.infra.workers import IndexNotBuilt, RagFailed
from groundly_server.modules.grounding.application.evidence import (
    file_states,
    files_waiting,
    known_subject,
    leave_out,
    outcome_times,
)
from groundly_server.modules.grounding.domain import (
    MAX_QUESTIONS,
    QUESTION_CHANNELS,
    QUESTION_DEPTH,
    QUESTION_FUSION,
    QUESTION_POOL,
    Checked,
    Fault,
    Passage,
    QuestionDraft,
    Topic,
    clean_question,
    outdated,
    question_query,
    same_text,
    structural_fault,
)
from groundly_server.modules.grounding.ports import (
    Admissions,
    BankStore,
    CourseFiles,
    PassageLookup,
    PassageSearch,
    QuestionStore,
)
from groundly_server.modules.subjects import CourseFiles as Course
from groundly_server.modules.subjects import (
    IndexChanged,
    OutdatedId,
    SubjectNotFound,
    index_kept,
    refuse_other_course,
)

_HANDLE = re.compile(HANDLE_PATTERN)
_NOT_INDEXED = (
    "not in this course's index: {handles} — the course's index may have changed: call `topic` "
    "again for its handles, or search for the passage's text and copy the handle of the result"
)
_INCOMPLETE = (
    "some of this course's files are waiting to be indexed, or the course's index may have "
    "changed — call `topic` again for its handles. If that doesn't help, connect any unplugged "
    "source, run `groundly index {subject}` and let it finish, then submit again"
)


def _find(topics: Sequence[Topic], topic_id: int) -> Topic | None:
    for topic in topics:
        if topic.id == topic_id:
            return topic
        if found := _find(topic.subtopics, topic_id):
            return found
    return None


def _named(handles: Sequence[str]) -> str:
    """Handles as the agent wrote them, shortened when one is not a handle at all."""
    return ", ".join(h[:40] or "(empty)" for h in handles)


@command
@dataclass(frozen=True)
class SubmitQuestions(Command[QuestionResult]):
    subject: str
    topic: CourseId
    questions: tuple[QuestionDraft, ...]


class SubmitQuestionsHandler:
    def __init__(
        self,
        files: CourseFiles,
        bank: BankStore,
        lookup: PassageLookup,
        search: PassageSearch,
        questions: QuestionStore,
        admissions: Admissions,
    ) -> None:
        self._files = files
        self._bank = bank
        self._lookup = lookup
        self._search = search
        self._questions = questions
        self._admissions = admissions

    async def handle(self, cmd: SubmitQuestions) -> QuestionResult:
        """The lookup and the search hold no admission and no transaction. `add` decides again
        under the write lock, so a topic, a file or a stored question that changed meanwhile
        is caught there."""
        subject = known_subject(self._files, cmd.subject)
        created = self._files.created(subject)
        marker, stored_map = await self._bank.overview(subject)
        refuse_other_course(subject, marker, [cmd.topic])
        topic = _find(stored_map, cmd.topic.number)
        if call := _call_fault(topic, len(cmd.questions)):
            return _result([], [(None, call)])
        assert topic is not None
        stems = {same_text(q.stem) for q in topic.questions}
        rejected: list[tuple[int | None, Fault]] = []
        sound: list[tuple[int, QuestionDraft]] = []
        for index, draft in enumerate(map(clean_question, cmd.questions)):
            if fault := structural_fault(draft, stems, len(topic.questions)):
                rejected.append((index, fault))
            else:
                sound.append((index, draft))
        if not sound:
            return _result([], rejected)

        # A replaced course is named even when it is why RAG failed.
        try:
            course = await self._files.course(subject)
            checked = await self._check(subject, course, sound, created, cmd.topic)
        except (IndexChanged, IndexNotBuilt, RagFailed):
            self._check_same(subject, created, cmd.topic)
            raise
        async with self._admissions.admission(subject):
            # A removal and an import's placing hold this admission too, so the subject cannot
            # change from here on.
            self._check_same(subject, created, cmd.topic)
            # A deletion holds the same admission, so from here on none can begin, and a refusal
            # of unknown handles can't hide one.
            await self._files.reread(subject, course)
            stored, refused = await self._questions.add(subject, course.index, cmd.topic, checked)
        # The store has just checked the topic's tag, so it is the course's own.
        shown = [(i, str(CourseId(q, cmd.topic.tag))) for i, q in stored]
        return _result(shown, [*rejected, *refused])

    def _check_same(self, subject: str, created: str | None, topic: CourseId) -> None:
        if (now := self._files.created(subject)) is None:
            raise SubjectNotFound(subject)
        if now != created:  # another subject was put at the name; its topic ids are its own
            raise OutdatedId(topic, subject)

    async def _check(
        self,
        subject: str,
        course: Course,
        sound: list[tuple[int, QuestionDraft]],
        created: str | None,
        topic: CourseId,
    ) -> list[Checked]:
        # At most 50 questions cite 5 handles each: one lookup takes them all.
        wanted = list(dict.fromkeys(h for _, q in sound for h in q.handles if _HANDLE.fullmatch(h)))
        found: dict[str, Passage] = {}
        before = course.materials
        times = outcome_times(before)
        if wanted:
            async with index_kept(self._files, subject, course):
                response = await self._lookup.passages(
                    RagPassagesRequest(subject=subject, representation=course.index, handles=wanted)
                )
            found = {
                p.handle: Passage(
                    p.handle,
                    p.source,
                    p.relative_path,
                    p.sha256,
                    p.page,
                    p.heading_path,
                    p.text,
                    indexed_at=times.get((p.source, p.relative_path)),
                )
                for p in response.passages
            }
        self._check_same(subject, created, topic)
        after = await self._files.reread(subject, course)
        files = file_states(subject, after)
        waiting = files_waiting(before, after)

        checked: list[Checked] = []
        for index, q in sound:
            passages = tuple(found[h] for h in q.handles if h in found)
            missing = [h for h in q.handles if h not in found]
            fault: Fault | None = None
            if missing:
                fault = Fault("unknown_passage", _NOT_INDEXED.format(handles=_named(missing)))
                if waiting and all(_HANDLE.fullmatch(h) for h in q.handles):
                    fault = Fault("index_incomplete", _INCOMPLETE.format(subject=subject))
            else:
                fault = outdated(passages, files)
            checked.append(Checked(index, q, passages, fault, False))

        asked = [c for c in checked if c.fault is None]
        if asked:
            async with index_kept(self._files, subject, course):
                response = await self._search.search_batch(
                    RagBatchSearchRequest(
                        subject=subject,
                        representation=course.index,
                        queries=[question_query(c.question) for c in asked],
                        k=QUESTION_POOL,
                        channels=list(QUESTION_CHANNELS),
                        depth=QUESTION_DEPTH,
                        fusion=QUESTION_FUSION,
                        rerank=False,
                        leave_out=leave_out(after),
                    )
                )
            by_index = {
                c.index: any(h.handle in c.question.handles for h in hits)
                for c, hits in zip(asked, response.results, strict=True)
            }
            checked = [replace(c, found=by_index.get(c.index, False)) for c in checked]
        return checked


def _call_fault(topic: Topic | None, count: int) -> Fault | None:
    if topic is None:
        return Fault("unknown_topic_id", "this course has no such topic — call outline for its ids")
    if topic.subtopics:
        return Fault(
            "not_a_leaf_topic", "this topic has subtopics — write questions for one of them"
        )
    if count == 0:
        return Fault("no_questions", "the call has no questions")
    if count > MAX_QUESTIONS:
        return Fault(
            "too_large", f"the call has {count} questions; the limit is {MAX_QUESTIONS} a call"
        )
    return None


def _result(
    stored: Sequence[tuple[int, str]], rejected: Sequence[tuple[int | None, Fault]]
) -> QuestionResult:
    return QuestionResult(
        accepted=[AcceptedQuestion(index=i, id=q) for i, q in sorted(stored)],
        rejected=[
            QuestionRejection(index=i, reason=f.reason, detail=f.detail)
            for i, f in sorted(rejected, key=lambda r: -1 if r[0] is None else r[0])
        ],
    )


@command
@dataclass(frozen=True)
class RemoveQuestions(Command[QuestionsRemoved]):
    subject: str
    question_ids: tuple[CourseId, ...]


class RemoveQuestionsHandler:
    def __init__(
        self, files: CourseFiles, questions: QuestionStore, admissions: Admissions
    ) -> None:
        self._files = files
        self._questions = questions
        self._admissions = admissions

    async def handle(self, cmd: RemoveQuestions) -> QuestionsRemoved:
        subject = known_subject(self._files, cmd.subject)
        ids = list(dict.fromkeys(cmd.question_ids))
        async with self._admissions.admission(subject):
            if not self._files.exists(subject):
                raise SubjectNotFound(subject)
            await self._questions.remove(subject, ids)
        return QuestionsRemoved(ids=[str(i) for i in ids])
