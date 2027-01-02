"""Composition root, part 1: the Dishka providers. Implementations are chosen only here."""

import asyncio
import errno
import logging
import sqlite3
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import cast

from dishka import AnyOf, AsyncContainer, Provider, Scope, provide
from groundly_contracts.acp import Flow, Option, ToolState
from groundly_contracts.api import FileOutcome, JobEvent, RunEvent
from groundly_contracts.ids import CourseId
from groundly_telemetry import TraceReader
from mediary import Mediator
from mediary.ext.dishka import MediaryProvider

from groundly_server.infra.bridge import HttpBridge
from groundly_server.infra.events import EventHub
from groundly_server.infra.mediation import build_mediator
from groundly_server.infra.memory import SystemProcessMemory
from groundly_server.infra.progress_db import ProgressDatabase
from groundly_server.infra.rag import HttpRag, ManagedWorker
from groundly_server.infra.sandbox import HttpSandbox
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.supervisor import ManagedService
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
    SqlCitationStore,
    SqlMapStore,
    SqlQuestionStore,
    SqlTransferStore,
)
from groundly_server.modules.grounding.application import (
    BankReader,
    BankTransfer,
    CitationLookup,
    GetTopicHandler,
    GetTopicsHandler,
    GetTreeHandler,
    RemoveQuestionsHandler,
    SubmitQuestionsHandler,
    SubmitTreeHandler,
)
from groundly_server.modules.grounding.ports import (
    Admissions,
    BankFiles,
    BankStore,
    CitationSearch,
    CitationStore,
    CourseFiles,
    MapStore,
    PassageLookup,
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
    Job,
    JobChanged,
    JobFailed,
    ListJobs,
    RetryJob,
    RunOutcome,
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
    BackupExecutor,
    CopyCheck,
    ImportExecutor,
    IndexExecutor,
    JobEvents,
    JobStore,
    PresetList,
    RunExecutor,
    SubjectGate,
)
from groundly_server.modules.practice import (
    CheckAnswer,
    DrawTest,
    GetAnswersToReview,
    GetAttempt,
    GetProgress,
    GetStandings,
    InvalidHistory,
    ListAttempts,
    ReviewAnswers,
    SubmitAttempt,
)
from groundly_server.modules.practice import ports as practice
from groundly_server.modules.practice.adapters import SqlAttemptStore, SqlHistoryStore
from groundly_server.modules.practice.application import (
    CheckAnswerHandler,
    DrawTestHandler,
    GetAnswersToReviewHandler,
    GetAttemptHandler,
    GetProgressHandler,
    GetStandingsHandler,
    ListAttemptsHandler,
    ReviewAnswersHandler,
    SubmitAttemptHandler,
    awaiting_review,
)
from groundly_server.modules.practice.transfer import HistoryTransfer
from groundly_server.modules.retrieval import GetHeadings, GetPage, Search
from groundly_server.modules.retrieval.application import (
    GetHeadingsHandler,
    GetPageHandler,
    SearchHandler,
)
from groundly_server.modules.retrieval.ports import MaterialCatalog, RagSearcher
from groundly_server.modules.runs import (
    GetAgentOptions,
    GetAgentUsage,
    GetRunLog,
    GetRunScope,
    ListAgents,
    RequestRun,
    RunStepped,
    RunSummarized,
)
from groundly_server.modules.runs.application import (
    GetAgentOptionsHandler,
    GetAgentUsageHandler,
    GetRunLogHandler,
    GetRunScopeHandler,
    ListAgentsHandler,
    OptionLists,
    RequestRunHandler,
    RunLog,
    RunScopeBehavior,
    RunTokens,
    StartRun,
    StartRunHandler,
    UsageReadings,
)
from groundly_server.modules.runs.domain import RunTopic
from groundly_server.modules.runs.ports import (
    Agents,
    RunFeed,
    RunJobs,
    SandboxSupport,
    SubjectFacts,
)
from groundly_server.modules.sharing import (
    BackUp,
    BackupChanged,
    BackupFolderFailed,
    BundleNotFound,
    EnqueueImport,
    ExportBundle,
    GetExportInfo,
    GetImportInfo,
    InvalidBundle,
    PrepareExport,
    TakeExport,
)
from groundly_server.modules.sharing import ports as sharing
from groundly_server.modules.sharing.adapters import FolderBackups, FolderBundles, ZipBundles
from groundly_server.modules.sharing.application import (
    EnqueueImportHandler,
    ExportBundleHandler,
    GetExportInfoHandler,
    GetImportInfoHandler,
    PreparedExports,
    PrepareExportHandler,
    RunImportJob,
    RunImportJobHandler,
    TakeExportHandler,
)
from groundly_server.modules.sharing.backup import (
    BACKUP_CAUSES,
    BackUpHandler,
    GetRestoreInfo,
    GetRestoreInfoHandler,
    Restore,
    RestoreHandler,
    RunBackupJob,
    RunBackupJobHandler,
    backup_cause,
)
from groundly_server.modules.subjects import (
    AlreadyHere,
    DeleteIndex,
    LeftoverSubjectData,
    ListIndexes,
    ListSubjects,
    OpenMaterial,
    Outline,
    RemoveSubject,
    ReplacedSubjectSetAside,
    SetTitle,
    SourcesFileInvalid,
    SubjectBusy,
    SubjectExists,
    SwitchIndex,
)
from groundly_server.modules.subjects.adapters import (
    FileRegistry,
    LocalMaterialFiles,
    SqlSubjectStore,
)
from groundly_server.modules.subjects.application import (
    DeleteIndexHandler,
    ListIndexesHandler,
    ListSubjectsHandler,
    OpenMaterialHandler,
    OutlineHandler,
    RemoveSubjectHandler,
    SetTitleHandler,
    SubjectCatalog,
    SwitchIndexHandler,
)
from groundly_server.modules.subjects.ports import (
    ActiveJobs,
    MapPresence,
    MaterialFiles,
    RagAdmin,
    SubjectRegistry,
    SubjectStore,
    SwitchLookup,
)
from groundly_server.modules.system import (
    ClearCache,
    FollowEvents,
    GetActivity,
    GetCallTimes,
    GetJobTimes,
    GetStatus,
    InstallModels,
    ListCache,
    ListModels,
    UninstallModels,
    UnloadModels,
)
from groundly_server.modules.system.application import (
    ClearCacheHandler,
    FollowEventsHandler,
    GetActivityHandler,
    GetCallTimesHandler,
    GetJobTimesHandler,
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
    BridgeControl,
    CacheAdmin,
    CacheSubjects,
    CallRecord,
    EventFeed,
    JobActivity,
    ModelAdmin,
    ProcessMemory,
    SandboxControl,
    SubjectJobs,
    WorkerControl,
)
from groundly_server.settings import Settings

log = logging.getLogger(__name__)


class DispatchingExecutor:
    """Runs indexing jobs inside a request-scoped Mediary dispatch."""

    def __init__(self, container: AsyncContainer) -> None:
        self._container = container

    async def run(
        self,
        subject: str,
        index: str,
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
                    index,
                    None if sources is None else tuple(sources),
                    on_outcome,
                    cancel,
                    mirror,
                )
            )


class DispatchingRunExecutor:
    """Carries out agent runs inside a request-scoped Mediary dispatch."""

    def __init__(self, container: AsyncContainer, tokens: RunTokens) -> None:
        self._container = container
        self._tokens = tokens

    async def run(self, job: Job, cancel: asyncio.Event) -> RunOutcome:
        assert job.id is not None
        async with self._container() as scope:
            mediator = await scope.get(Mediator)
            return await mediator.send(
                StartRun(
                    job.id,
                    job.subject,
                    cast(Flow, job.flow),
                    job.topic_id,
                    cast(str, job.agent),  # a run's job names one
                    None
                    if job.model is None
                    else Option(id=job.model, label=job.model_label or job.model),
                    job.effort,
                    cancel,
                )
            )

    def so_far(self, job_id: int) -> tuple[dict[str, int], str] | None:
        return self._tokens.so_far(job_id)


class PublishedJobEvents:
    """Tells whoever listens that a job changed. It waits on no listener."""

    def __init__(self, container: AsyncContainer) -> None:
        self._container = container

    async def changed(self, job: Job) -> None:
        assert job.id is not None
        if job.kind == "backup":  # the page would take one for an import
            return
        async with self._container() as scope:
            mediator = await scope.get(Mediator)
            await mediator.publish(JobChanged(job.id, job.kind, job.subject, job.state))


class PublishedRunFeed:
    """A run's steps and summary: kept for the job's page first, then announced. A failure to
    announce never fails the run."""

    def __init__(self, runs: RunLog, container: AsyncContainer) -> None:
        self._runs = runs
        self._container = container

    async def step(self, job_id: int, tool: str, state: ToolState) -> None:
        await self._runs.step(job_id, tool, state)
        await self._publish(RunStepped(job_id, tool, state))

    async def summary(self, job_id: int, text: str) -> None:
        await self._runs.summary(job_id, text)
        await self._publish(RunSummarized(job_id, text))

    async def _publish(self, change: RunStepped | RunSummarized) -> None:
        try:
            async with self._container() as scope:
                mediator = await scope.get(Mediator)
                await mediator.publish(change)
        except Exception as exc:  # noqa: BLE001 - the message may quote the agent
            log.warning("run %s: not announced: %s", change.job_id, type(exc).__name__)


class ForwardJob:
    def __init__(self, hub: EventHub) -> None:
        self._hub = hub

    async def handle(self, change: JobChanged) -> None:
        self._hub.publish(
            "job",
            JobEvent(
                id=change.job_id, kind=change.kind, subject=change.subject, state=change.state
            ),
        )


class ForwardStep:
    def __init__(self, hub: EventHub) -> None:
        self._hub = hub

    async def handle(self, change: RunStepped) -> None:
        self._hub.publish("run", RunEvent(id=change.job_id, tool=change.tool, state=change.state))


class ForwardSummary:
    def __init__(self, hub: EventHub) -> None:
        self._hub = hub

    async def handle(self, change: RunSummarized) -> None:
        self._hub.publish("run", RunEvent(id=change.job_id, summary=change.summary))


class CoreSubjectFacts:
    """What a run and the subject list ask about a subject, read from the modules that know. It
    takes no admission: a run request may already hold the subject's."""

    def __init__(
        self,
        settings: Settings,
        catalog: SubjectCatalog,
        maps: MapStore,
        bank: practice.QuestionBank,
        attempts: practice.AttemptStore,
    ) -> None:
        self._home = settings.home
        self._catalog = catalog
        self._maps = maps
        self._bank = bank
        self._attempts = attempts

    def exists(self, subject: str) -> bool:
        return self._catalog.exists(subject)

    def created(self, subject: str) -> str | None:
        return self._catalog.created(subject)

    async def indexed(self, subject: str) -> bool:
        return any(m.searchable for m in (await self._catalog.course(subject)).materials)

    async def mapped(self, subject: str) -> bool:
        # ponytail: reads the whole map (150 topics at most); add a count if listing is slow
        return bool(await self._maps.read(subject))

    async def topic(self, subject: str, topic_id: int) -> RunTopic | None:
        overview = await self._bank.overview(subject)
        for big in overview.topics:
            for found in (big, *big.subtopics):
                if found.id == topic_id:
                    assert overview.marker is not None  # a stored topic is in a course
                    usable = tuple(
                        sum(not q.source_changed for q in leaf.questions)
                        for leaf in found.subtopics or (found,)
                    )
                    tagged = str(CourseId.of(topic_id, overview.marker))
                    return RunTopic(tagged, bool(found.subtopics), usable)
        return None

    async def awaiting_review(self, subject: str) -> int:
        return await awaiting_review(subject, self._bank, self._attempts)

    def closed_paths(self) -> list[str]:
        """Raises SourcesFileInvalid rather than leave a linked folder out."""
        linked = (s for name in self._catalog.names() for s in self._catalog.sources(name))
        return [str(self._home), *(str(source.path) for source in linked)]


# Failures of an import whose sentence already names the cause.
_IMPORT_CAUSES = (
    InvalidBundle,
    InvalidMapData,
    BundleNotFound,
    SubjectExists,
    AlreadyHere,
    BackupChanged,
    BackupFolderFailed,
    InvalidHistory,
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
        on_outcomes: Callable[[Sequence[FileOutcome]], Awaitable[None]] | None,
        cancel: asyncio.Event,
        on_progress: Callable[[int, int], None],
        digest: str | None = None,
    ) -> bool:
        try:
            async with self._container() as scope:
                mediator = await scope.get(Mediator)
                return await mediator.send(
                    RunImportJob(subject, path, replace, on_outcomes, cancel, on_progress, digest)
                )
        except _IMPORT_CAUSES as error:
            raise JobFailed(str(error)) from None
        except Exception as error:  # noqa: BLE001 - its text must reach no log or job
            log.warning("an import failed: %s", type(error).__name__)
            raise JobFailed(_import_fault(error)) from None


class DispatchingBackups:
    """Runs backup jobs inside a request-scoped Mediary dispatch."""

    def __init__(self, container: AsyncContainer) -> None:
        self._container = container

    async def run(
        self,
        job_id: int,
        subject: str,
        folder: str,
        created_at: str,
        confirmed: str | None,
        on_outcomes: Callable[[Sequence[FileOutcome]], Awaitable[None]],
        cancel: asyncio.Event,
        on_progress: Callable[[int, int], None],
    ) -> bool:
        try:
            async with self._container() as scope:
                mediator = await scope.get(Mediator)
                return await mediator.send(
                    RunBackupJob(
                        subject, folder, created_at, confirmed, on_outcomes, cancel, on_progress
                    )
                )
        except JobFailed:
            raise
        except Exception as error:  # noqa: BLE001 - its text must reach no log or job
            if not isinstance(error, BACKUP_CAUSES):
                log.warning("a backup failed: %s", type(error).__name__)
            raise JobFailed(backup_cause(error)) from None


class CoreProvider(Provider):
    def __init__(
        self,
        settings: Settings,
        worker: ManagedWorker,
        bridge: ManagedService,
        sandbox: ManagedService,
    ) -> None:
        super().__init__(scope=Scope.APP)
        self._settings = settings
        self._worker = worker
        self._bridge = bridge
        self._sandbox = sandbox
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

    @provide
    def citation_store(self, database: SubjectDatabase) -> CitationStore:
        return SqlCitationStore(database)

    question_bank = provide(BankReader, provides=practice.QuestionBank)
    bundles = provide(ZipBundles, provides=sharing.Bundles)
    restores = provide(FolderBundles, provides=sharing.RestoreReader)

    @provide
    def prepared_exports(self) -> PreparedExports:
        return PreparedExports()

    @provide
    def map_data(self, database: SubjectDatabase, bank: BankStore) -> sharing.MapData:
        return BankTransfer(SqlTransferStore(database), bank)

    @provide
    def progress_database(self) -> ProgressDatabase:
        return ProgressDatabase(self._settings.home)

    @provide
    def attempt_store(self, database: ProgressDatabase) -> practice.AttemptStore:
        return SqlAttemptStore(database)

    @provide
    def history_store(self, database: ProgressDatabase) -> practice.HistoryStore:
        return SqlHistoryStore(database)

    history_data = provide(HistoryTransfer, provides=sharing.HistoryData)

    material_files = provide(LocalMaterialFiles, provides=MaterialFiles)

    subject_catalog = provide(
        SubjectCatalog,
        provides=AnyOf[
            SubjectCatalog,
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
    citation_lookup = provide(
        CitationLookup,
        provides=AnyOf[
            EvidenceRevalidator, sharing.CitationCheck, sharing.CitationMarks, SwitchLookup
        ],
    )
    source_indexer = provide(SourceIndexer, provides=AnyOf[SourceIndexer, CopyCheck])
    index_executor = provide(DispatchingExecutor, provides=IndexExecutor)
    import_executor = provide(DispatchingImporter, provides=ImportExecutor)
    backup_executor = provide(DispatchingBackups, provides=BackupExecutor)
    backup_folders = provide(FolderBackups, provides=sharing.BackupFolders)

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
            RunJobs,
            sharing.Admissions,
        ]
    )
    def job_runner(
        self,
        store: JobStore,
        executor: IndexExecutor,
        importer: ImportExecutor,
        runs: RunExecutor,
        events: JobEvents,
        backups: BackupExecutor,
    ) -> JobRunner:
        return JobRunner(store, executor, importer, runs=runs, events=events, backups=backups)

    run_executor = provide(DispatchingRunExecutor, provides=RunExecutor)
    subject_facts = provide(CoreSubjectFacts, provides=AnyOf[SubjectFacts, MapPresence])
    run_log = provide(RunLog)
    run_feed = provide(PublishedRunFeed, provides=RunFeed)
    job_events = provide(PublishedJobEvents, provides=JobEvents)
    event_hub = provide(EventHub, provides=AnyOf[EventHub, EventFeed])

    @provide
    def agents(self, settings: Settings) -> Agents:
        return HttpBridge(self._bridge, self._sandbox, settings)

    @provide
    def sandbox_support(self) -> SandboxSupport:
        return HttpSandbox(self._sandbox)

    @provide
    def bridge_control(self) -> BridgeControl:
        return self._bridge

    @provide
    def sandbox_control(self) -> SandboxControl:
        return self._sandbox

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
            CitationSearch,
            RagAdmin,
            ModelAdmin,
            CacheAdmin,
            sharing.Passages,
            PresetList,
        ]
    )
    def rag(self) -> HttpRag:
        return self._rag

    @provide
    def call_record(self) -> CallRecord:
        return TraceReader(self._settings.home / "traces.db")

    process_memory = provide(SystemProcessMemory, provides=ProcessMemory)
    run_tokens = provide(RunTokens)
    option_lists = provide(OptionLists)
    usage_readings = provide(UsageReadings)


def _register(m: Mediator) -> None:
    m.use(RunScopeBehavior)
    m.register(GetRunScope, GetRunScopeHandler)
    m.register(RequestRun, RequestRunHandler)
    m.register(StartRun, StartRunHandler)
    m.register(ListAgents, ListAgentsHandler)
    m.register(GetAgentOptions, GetAgentOptionsHandler)
    m.register(GetAgentUsage, GetAgentUsageHandler)
    m.register(GetRunLog, GetRunLogHandler)
    m.register(ListSubjects, ListSubjectsHandler)
    m.register(ListIndexes, ListIndexesHandler)
    m.register(SwitchIndex, SwitchIndexHandler)
    m.register(DeleteIndex, DeleteIndexHandler)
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
    m.register(GetStandings, GetStandingsHandler)
    m.register(ListAttempts, ListAttemptsHandler)
    m.register(GetAttempt, GetAttemptHandler)
    m.register(GetAnswersToReview, GetAnswersToReviewHandler)
    m.register(ReviewAnswers, ReviewAnswersHandler)
    m.register(GetStatus, GetStatusHandler)
    m.register(GetActivity, GetActivityHandler)
    m.register(GetCallTimes, GetCallTimesHandler)
    m.register(GetJobTimes, GetJobTimesHandler)
    m.register(FollowEvents, FollowEventsHandler)
    m.register(JobChanged, ForwardJob)
    m.register(RunStepped, ForwardStep)
    m.register(RunSummarized, ForwardSummary)
    m.register(ListModels, ListModelsHandler)
    m.register(InstallModels, InstallModelsHandler)
    m.register(UninstallModels, UninstallModelsHandler)
    m.register(UnloadModels, UnloadModelsHandler)
    m.register(StopIdleWorker, StopIdleWorkerHandler)
    m.register(ListCache, ListCacheHandler)
    m.register(ClearCache, ClearCacheHandler)
    m.register(GetExportInfo, GetExportInfoHandler)
    m.register(ExportBundle, ExportBundleHandler)
    m.register(PrepareExport, PrepareExportHandler)
    m.register(TakeExport, TakeExportHandler)
    m.register(GetImportInfo, GetImportInfoHandler)
    m.register(EnqueueImport, EnqueueImportHandler)
    m.register(RunImportJob, RunImportJobHandler)
    m.register(BackUp, BackUpHandler)
    m.register(RunBackupJob, RunBackupJobHandler)
    m.register(GetRestoreInfo, GetRestoreInfoHandler)
    m.register(Restore, RestoreHandler)


def providers(
    settings: Settings,
    worker: ManagedWorker,
    bridge: ManagedService,
    sandbox: ManagedService,
) -> list[Provider]:
    core = CoreProvider(settings, worker, bridge, sandbox)
    return [core, MediaryProvider(build_mediator(_register))]
