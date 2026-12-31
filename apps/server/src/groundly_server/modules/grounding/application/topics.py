"""Put a topic map through the gate and read the stored one."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, cast

from groundly_contracts.api import (
    NearestPassage,
    SubjectTree,
    SubtopicRef,
    TopicDetail,
    TopicNode,
    TopicPassage,
    TopicQuestion,
    TopicRef,
    TopicSource,
    TopicSummary,
    TreeRejection,
    TreeResult,
)
from groundly_contracts.ids import CourseId
from groundly_contracts.rag import RagBatchSearchRequest
from mediary.cqrs import Command, Query, command, query

from groundly_server.infra.workers import IndexNotBuilt, RagFailed
from groundly_server.modules.grounding.application.evidence import (
    file_states,
    files_waiting,
    known_subject,
    leave_out,
    outcome_times,
    topic_source,
)
from groundly_server.modules.grounding.domain import (
    CHANNELS,
    DEPTH,
    FUSION,
    INDEX_INCOMPLETE,
    MAP_ALREADY_EXISTS,
    POOL,
    MapChanged,
    MapExists,
    Passage,
    Question,
    Rejection,
    Topic,
    TopicDraft,
    UnknownTopic,
    clean,
    plan,
    queries,
    shape,
    structural_rejections,
    tree_ids,
)
from groundly_server.modules.grounding.ports import (
    Admissions,
    BankStore,
    CourseFiles,
    MapStore,
    PassageSearch,
)
from groundly_server.modules.retrieval import citation_uri
from groundly_server.modules.subjects import (
    IndexChanged,
    OutdatedId,
    SubjectNotFound,
    index_kept,
    refuse_other_course,
)


def _id(stored: Topic | Question, marker: str | None) -> str:
    assert marker is not None  # what is stored is in a course
    return str(CourseId.of(stored.id, marker))


def _summary(topic: Topic, marker: str | None) -> TopicSummary:
    return TopicSummary(
        id=_id(topic, marker),
        title=topic.title,
        summary=topic.summary,
        source_count=len(topic.sources),
        source_changed=topic.source_changed,
        question_count=topic.question_count,
        changed_question_count=topic.changed_question_count,
        subtopics=[_summary(t, marker) for t in topic.subtopics],
    )


def _node(subject: str, present: dict[str, bool], topic: Topic) -> TopicNode:
    return TopicNode(
        id=topic.id,
        title=topic.title,
        summary=topic.summary,
        source_changed=topic.source_changed,
        question_count=topic.question_count,
        changed_question_count=topic.changed_question_count,
        sources=[TopicSource(**topic_source(subject, present, s)) for s in topic.sources],
        subtopics=[_node(subject, present, t) for t in topic.subtopics],
    )


def _rejected(subject: str, rejections: Sequence[Rejection]) -> TreeResult:
    return TreeResult(
        accepted=False,
        rejections=[
            TreeRejection(
                path=list(r.path),
                reason=r.reason,
                detail=r.detail,
                score=r.score,
                nearest=None
                if (p := r.nearest) is None
                else NearestPassage(
                    uri=citation_uri(subject, p.source, p.relative_path, p.page),
                    page=p.page,
                    heading_path=p.heading_path,
                ),
            )
            for r in rejections
        ],
        topics=None,
    )


@command
@dataclass(frozen=True)
class SubmitTree(Command[TreeResult]):
    subject: str
    tree: tuple[TopicDraft, ...]
    first_map: bool = False  # store only if the subject has no map


def _map_exists(subject: str) -> TreeResult:
    return _rejected(subject, [Rejection((), "map_already_exists", MAP_ALREADY_EXISTS)])


class SubmitTreeHandler:
    def __init__(
        self,
        files: CourseFiles,
        rag: PassageSearch,
        maps: MapStore,
        bank: BankStore,
        admissions: Admissions,
    ) -> None:
        self._files = files
        self._rag = rag
        self._maps = maps
        self._bank = bank
        self._admissions = admissions

    async def handle(self, cmd: SubmitTree) -> TreeResult:
        """The search holds no admission and no transaction. The map and the files are read before
        it, and `replace` refuses to store if either has moved since. Another subject put at the
        name meanwhile can read the same, so it is told apart by when it was made."""
        subject = known_subject(self._files, cmd.subject)
        created = self._files.created(subject)
        tree = clean(cmd.tree)
        marker, stored = await self._bank.overview(subject)
        if cmd.first_map and stored:
            return _map_exists(subject)
        ids = list(tree_ids(tree))
        refuse_other_course(subject, marker, ids)
        if rejections := structural_rejections(tree, stored, marker):
            return _rejected(subject, rejections)
        # A replaced course is named even when it is why RAG failed.
        try:
            course = await self._files.course(subject)
            before = course.materials
            times = outcome_times(before)
            async with index_kept(self._files, subject, course):
                response = await self._rag.search_batch(
                    RagBatchSearchRequest(
                        subject=subject,
                        representation=course.index,
                        queries=queries(tree),
                        k=POOL,
                        channels=list(CHANNELS),
                        depth=DEPTH,
                        fusion=FUSION,
                        rerank=True,
                        leave_out=leave_out(before),
                    )
                )
            results = [
                [
                    Passage(
                        h.handle,
                        h.source,
                        h.relative_path,
                        h.sha256,
                        h.page,
                        h.heading_path,
                        h.text,
                        h.score,
                        times.get((h.source, h.relative_path)),
                    )
                    for h in hits
                ]
                for hits in response.results
            ]
            # Another subject's files must not be what these results are judged against.
            self._check_same(subject, created, ids)
            after = await self._files.reread(subject, course)
        except (IndexChanged, IndexNotBuilt, RagFailed):
            self._check_same(subject, created, ids)
            raise
        topics, rejections = plan(tree, results, file_states(subject, after))
        if rejections:
            if files_waiting(before, after):
                detail = INDEX_INCOMPLETE.format(subject=subject)
                rejections = [
                    replace(r, reason="index_incomplete", detail=detail)
                    if r.reason == "below_relevance_cutoff"
                    else r
                    for r in rejections
                ]
            return _rejected(subject, rejections)
        async with self._admissions.admission(subject):
            # A removal and an import's placing hold this admission too, so the subject cannot
            # change from here on.
            self._check_same(subject, created, ids)
            try:
                await self._maps.replace(
                    subject, course.index, topics, shape(stored), cmd.first_map
                )
            except MapExists:
                return _map_exists(subject)
            marker, stored = await self._bank.overview(subject)
        topics = [_summary(t, marker) for t in stored]
        return TreeResult(accepted=True, rejections=[], topics=topics)

    def _check_same(self, subject: str, created: str | None, ids: list[CourseId]) -> None:
        """Another course at the name: the tree's first ID is named, else the map."""
        if (now := self._files.created(subject)) is None:
            raise SubjectNotFound(subject)
        if now != created:
            if ids:
                raise OutdatedId(ids[0], subject)
            raise MapChanged(replaced=True)


@query
@dataclass(frozen=True)
class GetTree(Query[SubjectTree]):
    subject: str


class GetTreeHandler:
    def __init__(self, files: CourseFiles, maps: MapStore) -> None:
        self._files = files
        self._maps = maps

    async def handle(self, q: GetTree) -> SubjectTree:
        subject = known_subject(self._files, q.subject)
        topics = await self._maps.read(subject)
        present = await self._files.source_availability(subject)
        return SubjectTree(subject=subject, topics=[_node(subject, present, t) for t in topics])


@query
@dataclass(frozen=True)
class GetTopics(Query[list[TopicSummary]]):
    """The map without its passages."""

    subject: str


class GetTopicsHandler:
    def __init__(self, files: CourseFiles, bank: BankStore) -> None:
        self._files = files
        self._bank = bank

    async def handle(self, q: GetTopics) -> list[TopicSummary]:
        marker, stored = await self._bank.overview(known_subject(self._files, q.subject))
        return [_summary(t, marker) for t in stored]


def _locate(topics: Sequence[Topic], topic_id: int, parent: Topic | None = None):
    for topic in topics:
        if topic.id == topic_id:
            return topic, parent
        if found := _locate(topic.subtopics, topic_id, topic):
            return found
    return None


@query
@dataclass(frozen=True)
class GetTopic(Query[TopicDetail]):
    """One topic with what an agent needs before writing questions for it."""

    subject: str
    topic: CourseId


class GetTopicHandler:
    def __init__(self, files: CourseFiles, bank: BankStore) -> None:
        self._files = files
        self._bank = bank

    async def handle(self, q: GetTopic) -> TopicDetail:
        subject = known_subject(self._files, q.subject)
        marker, stored = await self._bank.overview(subject)
        refuse_other_course(subject, marker, [q.topic])
        found = _locate(stored, q.topic.number)
        if found is None:
            raise UnknownTopic(subject, q.topic)
        topic, parent = found
        present = await self._files.source_availability(subject)
        return TopicDetail(
            subject=subject,
            id=_id(topic, marker),
            title=topic.title,
            summary=topic.summary,
            source_changed=topic.source_changed,
            parent=None if parent is None else TopicRef(id=_id(parent, marker), title=parent.title),
            subtopics=[
                SubtopicRef(
                    id=_id(t, marker),
                    title=t.title,
                    question_count=t.question_count,
                    changed_question_count=t.changed_question_count,
                )
                for t in topic.subtopics
            ],
            sources=[
                TopicPassage(**topic_source(subject, present, s), handle=s.handle)
                for s in topic.sources
            ],
            questions=[
                TopicQuestion(
                    id=_id(question, marker),
                    kind=cast(Any, question.kind),
                    stem=question.stem,
                    source_changed=question.source_changed,
                )
                for question in topic.questions
            ],
        )
