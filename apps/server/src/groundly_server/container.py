"""Composition root, part 1: the Dishka providers. Implementations are chosen only here."""

import asyncio
import errno
import logging
import sqlite3
from collections.abc import Mapping

from dishka import AnyOf, AsyncContainer, Provider, Scope, provide
from mediary import Mediator
from mediary.ext.dishka import MediaryProvider

from groundly_server.infra.mediation import build_mediator
from groundly_server.infra.memory import SystemProcessMemory
from groundly_server.infra.progress_db import ProgressDatabase
from groundly_server.infra.rag import HttpRag, ManagedWorker
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import RagFailed, RagUnavailable
from groundly_server.modules.grounding import (
    GetTopic,
    GetTopics,
    GetTree,
    InvalidMapData,
    RemoveQuestions,
    SubmitQuestions,
    SubmitTree,
)
from groundly_server.modules.grounding.adapters import (
    SqlBankStore,
    SqlMapStore,
    SqlQuestionStore,
    SqlTransferStore,
)
from groundly_server.modules.grounding.application import (
    BankReader,
    BankTransfer,
    GetTopicHandler,
    GetTopicsHandler,
    GetTreeHandler,
    RemoveQuestionsHandler,
    Revalidator,
    SubmitQuestionsHandler,
    SubmitTreeHandler,
)
from groundly_server.modules.grounding.ports import (
    Admissions,
    BankFiles,
    BankStore,
    CourseFiles,
    HeldFiles,
    MapStore,
    PassageLookup,
    PassagePages,
    PassageSearch,
    QuestionStore,
)
from groundly_server.modules.indexing.application import (
    IndexRun,
    OnOutcome,
    RunIndexJob,
    RunIndexJobHandler,
    SourceIndexer,
)
from groundly_server.modules.indexing.ports import (
    EvidenceRevalidator,
    RagIndexer,
    SourceCatalog,
)
from groundly_server.modules.jobs import (
    CancelJob,
    EnqueueIndex,
    GetJob,
    JobFailed,
    ListJobs,
    RetryJob,
)
from groundly_server.modules.jobs.adapters import SqlJobStore
from groundly_server.modules.jobs.application import (
    CancelJobHandler,
    EnqueueIndexHandler,
    GetJobHandler,
    JobRunner,
    ListJobsHandler,
    RetryJobHandler,
)
from groundly_server.modules.jobs.ports import (
    ImportExecutor,
    IndexExecutor,
    JobStore,
    SubjectGate,
)
from groundly_server.modules.practice import (
    CheckAnswer,
    DrawTest,
    GetAnswersToReview,
    GetAttempt,
    GetProgress,
    ListAttempts,
    ReviewAnswers,
    SubmitAttempt,
)
from groundly_server.modules.practice import ports as practice
from groundly_server.modules.practice.adapters import SqlAttemptStore
from groundly_server.modules.practice.application import (
    CheckAnswerHandler,
    DrawTestHandler,
    GetAnswersToReviewHandler,
    GetAttemptHandler,
    GetProgressHandler,
    ListAttemptsHandler,
    ReviewAnswersHandler,
    SubmitAttemptHandler,
)
from groundly_server.modules.retrieval import GetHeadings, GetPage, Search
from groundly_server.modules.retrieval.application import (
    GetHeadingsHandler,
    GetPageHandler,
    SearchHandler,
)
from groundly_server.modules.retrieval.ports import MaterialCatalog, RagSearcher
from groundly_server.modules.sharing import (
    BundleNotFound,
    EnqueueImport,
    ExportBundle,
    GetExportInfo,
    GetImportInfo,
    InvalidBundle,
)
from groundly_server.modules.sharing import ports as sharing
from groundly_server.modules.sharing.adapters import ZipBundles
from groundly_server.modules.sharing.application import (
    EnqueueImportHandler,
    ExportBundleHandler,
    GetExportInfoHandler,
    GetImportInfoHandler,
    RunImportJob,
    RunImportJobHandler,
)
from groundly_server.modules.subjects import (
    LeftoverSubjectData,
    ListSubjects,
    OpenMaterial,
    Outline,
    RemoveSubject,
    ReplacedSubjectSetAside,
    SetTitle,
    SourcesFileInvalid,
    SubjectBusy,
    SubjectExists,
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
from groundly_server.modules.system import (
    ClearCache,
    GetStatus,
    InstallModels,
    ListCache,
    ListModels,
    UninstallModels,
    UnloadModels,
)
from groundly_server.modules.system.application import (
    ClearCacheHandler,
    GetStatusHandler,
    InstallModelsHandler,
    ListCacheHandler,
    ListModelsHandler,
    StopIdleWorker,
    StopIdleWorkerHandler,
    UninstallModelsHandler,
    UnloadModelsHandler,
)
from groundly_server.modules.system.ports import (
    CacheAdmin,
    CacheSubjects,
    JobActivity,
    ModelAdmin,
    ProcessMemory,
    SubjectJobs,
    WorkerControl,
)
from groundly_server.settings import Settings

logger = logging.getLogger(__name__)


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
        mirror: Mapping[str, str] | None = None,
    ) -> IndexRun:
        async with self._container() as scope:
            mediator = await scope.get(Mediator)
            return await mediator.send(
                RunIndexJob(
                    subject,
                    None if sources is None else tuple(sources),
                    on_outcome,
                    cancel,
                    mirror,
                )
            )


# Failures of an import whose sentence already names the cause.
_IMPORT_CAUSES = (
    InvalidBundle,
    InvalidMapData,
    BundleNotFound,
    SubjectExists,
    LeftoverSubjectData,
    ReplacedSubjectSetAside,
    SourcesFileInvalid,
    SubjectBusy,
    RagFailed,
    RagUnavailable,
    JobFailed,
)


def _import_fault(error: Exception) -> str:
    """By its kind alone: an exception's own text can quote the bundle or name its files, as a
    database error does with the statement's parameters."""
    cause = getattr(error, "orig", error)  # what SQLAlchemy wraps
    full = isinstance(cause, sqlite3.Error) and "database or disk is full" in str(cause)
    if full or (isinstance(error, OSError) and error.errno == errno.ENOSPC):
        return "the disk is full"
    if isinstance(error, OSError) and error.errno in errno.errorcode:
        return f"the import failed: {errno.errorcode[error.errno]}"
    return f"the import failed ({type(error).__name__})"


class DispatchingImporter:
    """Runs import jobs inside a request-scoped Mediary dispatch."""

    def __init__(self, container: AsyncContainer) -> None:
        self._container = container

    async def run(
        self,
        subject: str,
        path: str,
        replace: bool,
        on_outcome: OnOutcome | None,
        cancel: asyncio.Event,
    ) -> bool:
        try:
            async with self._container() as scope:
                mediator = await scope.get(Mediator)
                return await mediator.send(RunImportJob(subject, path, replace, on_outcome, cancel))
        except _IMPORT_CAUSES as error:
            raise JobFailed(str(error)) from None
        except Exception as error:  # noqa: BLE001 - its text must reach no log or job
            logger.warning("an import failed: %s", type(error).__name__)
            raise JobFailed(_import_fault(error)) from None


class CoreProvider(Provider):
    def __init__(self, settings: Settings, worker: ManagedWorker) -> None:
        super().__init__(scope=Scope.APP)
        self._settings = settings
        self._worker = worker
        self._rag = HttpRag(worker)

    @provide
    def settings(self) -> Settings:
        return self._settings

    @provide
    def subject_database(self) -> SubjectDatabase:
        return SubjectDatabase(self._settings.home)

    @provide
    def subject_store(self, database: SubjectDatabase) -> SubjectStore:
        return SqlSubjectStore(database)

    @provide
    def subject_registry(self) -> SubjectRegistry:
        return FileRegistry(self._settings.home)

    @provide
    def map_store(self, database: SubjectDatabase) -> MapStore:
        return SqlMapStore(database)

    @provide
    def question_store(self, database: SubjectDatabase) -> QuestionStore:
        return SqlQuestionStore(database)

    @provide
    def bank_store(self, database: SubjectDatabase) -> BankStore:
        return SqlBankStore(database)

    question_bank = provide(BankReader, provides=practice.QuestionBank)
    bundles = provide(ZipBundles, provides=sharing.Bundles)

    @provide
    def map_data(self, database: SubjectDatabase, bank: BankStore) -> sharing.MapData:
        return BankTransfer(SqlTransferStore(database), bank)

    @provide
    def progress_database(self) -> ProgressDatabase:
        return ProgressDatabase(self._settings.home)

    @provide
    def attempt_store(self, database: ProgressDatabase) -> practice.AttemptStore:
        return SqlAttemptStore(database)

    material_files = provide(LocalMaterialFiles, provides=MaterialFiles)

    subject_catalog = provide(
        SubjectCatalog,
        provides=AnyOf[
            MaterialCatalog,
            SourceCatalog,
            SubjectGate,
            CacheSubjects,
            CourseFiles,
            BankFiles,
            practice.Subjects,
            sharing.SubjectFiles,
        ],
    )

    # APP scope: its dependencies are file and HTTP adapters holding no live connection.
    revalidator = provide(Revalidator, provides=EvidenceRevalidator)
    source_indexer = provide(SourceIndexer)
    index_executor = provide(DispatchingExecutor, provides=IndexExecutor)
    import_executor = provide(DispatchingImporter, provides=ImportExecutor)

    @provide
    def job_store(self) -> JobStore:
        return SqlJobStore(self._settings.home / "jobs.db")

    @provide(
        provides=AnyOf[
            JobRunner,
            ActiveJobs,
            JobActivity,
            SubjectJobs,
            Admissions,
            practice.Admissions,
            sharing.Admissions,
        ]
    )
    def job_runner(
        self, store: JobStore, executor: IndexExecutor, importer: ImportExecutor
    ) -> JobRunner:
        return JobRunner(store, executor, importer)

    @provide(provides=WorkerControl)
    def worker(self) -> ManagedWorker:
        return self._worker

    @provide(
        provides=AnyOf[
            HttpRag,
            RagIndexer,
            RagSearcher,
            PassageSearch,
            PassageLookup,
            HeldFiles,
            PassagePages,
            RagAdmin,
            ModelAdmin,
            CacheAdmin,
            sharing.Passages,
        ]
    )
    def rag(self) -> HttpRag:
        return self._rag

    process_memory = provide(SystemProcessMemory, provides=ProcessMemory)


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
    m.register(GetHeadings, GetHeadingsHandler)
    m.register(SubmitTree, SubmitTreeHandler)
    m.register(GetTree, GetTreeHandler)
    m.register(GetTopics, GetTopicsHandler)
    m.register(GetTopic, GetTopicHandler)
    m.register(SubmitQuestions, SubmitQuestionsHandler)
    m.register(RemoveQuestions, RemoveQuestionsHandler)
    m.register(DrawTest, DrawTestHandler)
    m.register(CheckAnswer, CheckAnswerHandler)
    m.register(SubmitAttempt, SubmitAttemptHandler)
    m.register(GetProgress, GetProgressHandler)
    m.register(ListAttempts, ListAttemptsHandler)
    m.register(GetAttempt, GetAttemptHandler)
    m.register(GetAnswersToReview, GetAnswersToReviewHandler)
    m.register(ReviewAnswers, ReviewAnswersHandler)
    m.register(GetStatus, GetStatusHandler)
    m.register(ListModels, ListModelsHandler)
    m.register(InstallModels, InstallModelsHandler)
    m.register(UninstallModels, UninstallModelsHandler)
    m.register(UnloadModels, UnloadModelsHandler)
    m.register(StopIdleWorker, StopIdleWorkerHandler)
    m.register(ListCache, ListCacheHandler)
    m.register(ClearCache, ClearCacheHandler)
    m.register(GetExportInfo, GetExportInfoHandler)
    m.register(ExportBundle, ExportBundleHandler)
    m.register(GetImportInfo, GetImportInfoHandler)
    m.register(EnqueueImport, EnqueueImportHandler)
    m.register(RunImportJob, RunImportJobHandler)


def providers(settings: Settings, worker: ManagedWorker) -> list[Provider]:
    return [CoreProvider(settings, worker), MediaryProvider(build_mediator(_register))]
