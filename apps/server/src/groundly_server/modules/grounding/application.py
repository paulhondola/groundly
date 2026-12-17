"""Put a topic map through the gate, read the stored one, and keep its evidence current."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from groundly_contracts.api import (
    NearestPassage,
    SubjectTree,
    TopicNode,
    TopicSource,
    TopicSummary,
    TreeRejection,
    TreeResult,
)
from groundly_contracts.rag import RagBatchSearchRequest, RagPageRequest
from mediary.cqrs import Command, Query, command, query

from groundly_server.infra.workers import RagFailed
from groundly_server.modules.grounding.domain import (
    POOL,
    REPRESENTATION,
    Confirmation,
    FileState,
    Passage,
    Rejection,
    Topic,
    TopicDraft,
    Unconfirmed,
    clean,
    plan,
    queries,
    structural_rejections,
)
from groundly_server.modules.grounding.ports import (
    Admissions,
    CourseFiles,
    MapStore,
    PassagePages,
    PassageSearch,
)
from groundly_server.modules.retrieval import citation_uri
from groundly_server.modules.subjects import SubjectName, SubjectNotFound

log = logging.getLogger(__name__)


def _known(files: CourseFiles, raw: str) -> str:
    subject = SubjectName.parse(raw)
    if not files.exists(subject):
        raise SubjectNotFound(subject)
    return subject


def _summary(topic: Topic) -> TopicSummary:
    return TopicSummary(
        id=topic.id,
        title=topic.title,
        summary=topic.summary,
        source_count=len(topic.sources),
        source_changed=topic.source_changed,
        subtopics=[_summary(t) for t in topic.subtopics],
    )


def _node(subject: str, present: dict[str, bool], topic: Topic) -> TopicNode:
    return TopicNode(
        id=topic.id,
        title=topic.title,
        summary=topic.summary,
        source_changed=topic.source_changed,
        sources=[
            TopicSource(
                uri=citation_uri(subject, s.source, s.relative_path, s.page),
                source=s.source,
                relative_path=s.relative_path,
                page=s.page,
                heading_path=s.heading_path,
                text=s.text,
                state=s.state,
                # "removed" is exactly a file the last scan did not find.
                available=s.state != "removed" and present.get(s.source, False),
            )
            for s in topic.sources
        ],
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


class SubmitTreeHandler:
    def __init__(
        self, files: CourseFiles, rag: PassageSearch, maps: MapStore, admissions: Admissions
    ) -> None:
        self._files = files
        self._rag = rag
        self._maps = maps
        self._admissions = admissions

    async def handle(self, cmd: SubmitTree) -> TreeResult:
        """The search holds no admission and no transaction. The map's ids and the files are read
        before it, and `replace` refuses to store if either has moved since."""
        subject = _known(self._files, cmd.subject)
        tree = clean(cmd.tree)
        known = await self._maps.topic_ids(subject)
        if rejections := structural_rejections(tree, known):
            return _rejected(subject, rejections)
        files = {
            (m.source, m.relative_path): FileState(m.sha256, m.available)
            for m in await self._files.materials(subject)
        }
        response = await self._rag.search_batch(
            RagBatchSearchRequest(
                subject=subject,
                representation=REPRESENTATION,
                queries=queries(tree),
                k=POOL,
                rerank=True,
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
                )
                for h in hits
            ]
            for hits in response.results
        ]
        topics, rejections = plan(tree, results, files)
        if rejections:
            return _rejected(subject, rejections)
        async with self._admissions.admission(subject):
            # A removal holds this admission too, so the subject cannot go from here on.
            if not self._files.exists(subject):
                raise SubjectNotFound(subject)
            await self._maps.replace(subject, topics, known)
            stored = await self._maps.read(subject)
        return TreeResult(accepted=True, rejections=[], topics=[_summary(t) for t in stored])


@query
@dataclass(frozen=True)
class GetTree(Query[SubjectTree]):
    subject: str


class GetTreeHandler:
    def __init__(self, files: CourseFiles, maps: MapStore) -> None:
        self._files = files
        self._maps = maps

    async def handle(self, q: GetTree) -> SubjectTree:
        subject = _known(self._files, q.subject)
        topics = await self._maps.read(subject)
        present = await self._files.source_availability(subject)
        return SubjectTree(subject=subject, topics=[_node(subject, present, t) for t in topics])


@query
@dataclass(frozen=True)
class GetTopics(Query[list[TopicSummary]]):
    """The map without its passages."""

    subject: str


class GetTopicsHandler:
    def __init__(self, files: CourseFiles, maps: MapStore) -> None:
        self._files = files
        self._maps = maps

    async def handle(self, q: GetTopics) -> list[TopicSummary]:
        return [_summary(t) for t in await self._maps.read(_known(self._files, q.subject))]


class Revalidator:
    """Confirms stored passages whose exact text survives in their file's new revision."""

    def __init__(self, store: MapStore, pages: PassagePages) -> None:
        self._store = store
        self._pages = pages

    async def revalidate(self, subject: str) -> None:
        by_file: dict[tuple[str, str], list[Unconfirmed]] = {}
        for waiting in await self._store.unconfirmed(subject):
            by_file.setdefault((waiting.source, waiting.relative_path), []).append(waiting)
        for (source, relative_path), snapshots in by_file.items():
            try:
                response = await self._pages.page(
                    RagPageRequest(
                        subject=subject,
                        representation=REPRESENTATION,
                        source=source,
                        relative_path=relative_path,
                    )
                )
            except RagFailed as exc:
                # The type only: the message can name the file.
                log.warning("could not recheck evidence in %s: %s", subject, type(exc).__name__)
                continue
            confirmations = []
            for s in snapshots:
                pages = [
                    c.page for c in response.chunks if (c.sha256, c.text) == (s.sha256, s.text)
                ]
                if pages:
                    page = s.page if s.page in pages else pages[0]
                    confirmations.append(Confirmation(s.handle, s.sha256, page))
            await self._store.confirm(subject, confirmations)
