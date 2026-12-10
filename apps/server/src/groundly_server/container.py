"""Composition root, part 1: the Dishka providers. Implementations are chosen only here."""

from dishka import AnyOf, Provider, Scope, provide
from mediary import Mediator
from mediary.ext.dishka import MediaryProvider

from groundly_server.infra.mediation import build_mediator
from groundly_server.infra.rag import HttpRag
from groundly_server.modules.indexing import (
    IndexSources,
    IndexSourcesHandler,
    RagIndexer,
    SourceIndexer,
)
from groundly_server.modules.retrieval import (
    GetStatus,
    GetStatusHandler,
    RagSearcher,
    Search,
    SearchHandler,
)
from groundly_server.modules.subjects import (
    LinkSource,
    LinkSourceHandler,
    ListSubjects,
    ListSubjectsHandler,
    Outline,
    OutlineHandler,
    RagAdmin,
    RemoveSubject,
    RemoveSubjectHandler,
    SetTitle,
    SetTitleHandler,
    SubjectRegistry,
    SubjectStore,
)
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from groundly_server.settings import Settings


class CoreProvider(Provider):
    def __init__(self, settings: Settings, rag: HttpRag) -> None:
        super().__init__(scope=Scope.APP)
        self._settings = settings
        self._rag = rag

    @provide
    def settings(self) -> Settings:
        return self._settings

    @provide
    def subject_store(self) -> SubjectStore:
        return SqlSubjectStore(self._settings.home)

    @provide
    def subject_registry(self) -> SubjectRegistry:
        return FileRegistry(self._settings.home)

    source_indexer = provide(SourceIndexer)

    @provide(provides=AnyOf[HttpRag, RagIndexer, RagSearcher, RagAdmin])
    def rag(self) -> HttpRag:
        return self._rag


def _register(m: Mediator) -> None:
    m.register(LinkSource, LinkSourceHandler)
    m.register(ListSubjects, ListSubjectsHandler)
    m.register(SetTitle, SetTitleHandler)
    m.register(RemoveSubject, RemoveSubjectHandler)
    m.register(Outline, OutlineHandler)
    m.register(IndexSources, IndexSourcesHandler)
    m.register(Search, SearchHandler)
    m.register(GetStatus, GetStatusHandler)


def providers(settings: Settings, rag: HttpRag) -> list[Provider]:
    return [CoreProvider(settings, rag), MediaryProvider(build_mediator(_register))]
