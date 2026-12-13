"""Composition root, part 1: the Dishka providers. Implementations are chosen only here."""

import asyncio

from dishka import AnyOf, AsyncContainer, Provider, Scope, provide
from mediary import Mediator
from mediary.ext.dishka import MediaryProvider

from groundly_server.infra.mediation import build_mediator
from groundly_server.infra.rag import HttpRag
from groundly_server.modules.indexing.application import (
    IndexRun,
    OnOutcome,
    RunIndexJob,
    RunIndexJobHandler,
    SourceIndexer,
)
from groundly_server.modules.indexing.ports import RagIndexer, SourceCatalog
from groundly_server.modules.jobs import CancelJob, EnqueueIndex, GetJob, ListJobs, RetryJob
from groundly_server.modules.jobs.adapters import SqlJobStore
from groundly_server.modules.jobs.application import (
    CancelJobHandler,
    EnqueueIndexHandler,
    GetJobHandler,
    JobRunner,
    ListJobsHandler,
    RetryJobHandler,
)
from groundly_server.modules.jobs.ports import IndexExecutor, JobStore, SubjectGate
from groundly_server.modules.retrieval import GetPage, GetStatus, Search
from groundly_server.modules.retrieval.application import (
    GetPageHandler,
    GetStatusHandler,
    SearchHandler,
)
from groundly_server.modules.retrieval.ports import MaterialCatalog, RagSearcher
from groundly_server.modules.subjects import (
    ListSubjects,
    OpenMaterial,
    Outline,
    RemoveSubject,
    SetTitle,
)
from groundly_server.modules.subjects.adapters import (
    FileRegistry,
    LocalMaterialFiles,
    SqlSubjectStore,
)
from groundly_server.modules.subjects.application import (
    ListSubjectsHandler,
    OpenMaterialHandler,
    OutlineHandler,
    RemoveSubjectHandler,
    SetTitleHandler,
    SubjectCatalog,
)
from groundly_server.modules.subjects.ports import (
    ActiveJobs,
    MaterialFiles,
    RagAdmin,
    SubjectRegistry,
    SubjectStore,
)
from groundly_server.settings import Settings


class DispatchingExecutor:
    """Runs indexing jobs inside a request-scoped Mediary dispatch."""

    def __init__(self, container: AsyncContainer) -> None:
        self._container = container

    async def run(
        self,
        subject: str,
        sources: list[str] | None,
        on_outcome: OnOutcome | None = None,
        cancel: asyncio.Event | None = None,
    ) -> IndexRun:
        async with self._container() as scope:
            mediator = await scope.get(Mediator)
            return await mediator.send(
                RunIndexJob(
                    subject,
                    None if sources is None else tuple(sources),
                    on_outcome,
                    cancel,
                )
            )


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

    material_files = provide(LocalMaterialFiles, provides=MaterialFiles)

    subject_catalog = provide(
        SubjectCatalog, provides=AnyOf[MaterialCatalog, SourceCatalog, SubjectGate]
    )

    # APP scope: its dependencies are file and HTTP adapters holding no live connection.
    source_indexer = provide(SourceIndexer)
    index_executor = provide(DispatchingExecutor, provides=IndexExecutor)

    @provide
    def job_store(self) -> JobStore:
        return SqlJobStore(self._settings.home / "jobs.db")

    @provide(provides=AnyOf[JobRunner, ActiveJobs])
    def job_runner(self, store: JobStore, executor: IndexExecutor) -> JobRunner:
        return JobRunner(store, executor)

    @provide(provides=AnyOf[HttpRag, RagIndexer, RagSearcher, RagAdmin])
    def rag(self) -> HttpRag:
        return self._rag


def _register(m: Mediator) -> None:
    m.register(ListSubjects, ListSubjectsHandler)
    m.register(SetTitle, SetTitleHandler)
    m.register(RemoveSubject, RemoveSubjectHandler)
    m.register(Outline, OutlineHandler)
    m.register(OpenMaterial, OpenMaterialHandler)
    m.register(EnqueueIndex, EnqueueIndexHandler)
    m.register(RunIndexJob, RunIndexJobHandler)
    m.register(CancelJob, CancelJobHandler)
    m.register(RetryJob, RetryJobHandler)
    m.register(ListJobs, ListJobsHandler)
    m.register(GetJob, GetJobHandler)
    m.register(Search, SearchHandler)
    m.register(GetPage, GetPageHandler)
    m.register(GetStatus, GetStatusHandler)


def providers(settings: Settings, rag: HttpRag) -> list[Provider]:
    return [CoreProvider(settings, rag), MediaryProvider(build_mediator(_register))]
