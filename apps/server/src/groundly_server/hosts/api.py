"""Core's HTTP API. Every route dispatches one message through the mediator."""

import logging
from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from groundly_contracts.acp import AgentOptions, AgentUsage
from groundly_contracts.api import (
    Activity,
    AgentInfo,
    AgentList,
    AttemptBody,
    AttemptCreated,
    AttemptList,
    AttemptResult,
    BackupBody,
    BackupCourse,
    BackupReply,
    CacheClearBody,
    CacheClearResult,
    CacheListing,
    CacheStats,
    CheckBody,
    CheckResult,
    CourseRestore,
    DrawnTest,
    Empty,
    ExportBody,
    ExportInfo,
    FileCounts,
    FileReason,
    ImportBody,
    ImportInfo,
    ImportInfoBody,
    IndexBody,
    IndexInfo,
    IndexList,
    InstallModelsBody,
    JobDetail,
    JobEvent,
    JobInfo,
    JobList,
    ModelList,
    OtherCopy,
    PageResult,
    PreparedExport,
    Removed,
    RestorableCourse,
    RestoreBody,
    RestoreInfo,
    RestoreInfoBody,
    RestoreReply,
    RunEvent,
    RunRequest,
    SearchResult,
    Standings,
    Status,
    SubjectInfo,
    SubjectList,
    SubjectOutline,
    SubjectProgress,
    SubjectTree,
    TimeTree,
    TitleBody,
    Uninstalled,
    Unloaded,
)
from mediary import Mediator
from sse_starlette import EventSourceResponse
from sse_starlette.sse import SendTimeoutError
from starlette.types import Receive, Scope, Send

from groundly_server.infra.workers import (
    BridgeUnavailable,
    IndexNotBuilt,
    ModelRefused,
    RagFailed,
    RagUnavailable,
    SandboxUnavailable,
    UnknownModel,
    UnknownProfile,
    WorkerBusy,
)
from groundly_server.modules.grounding import GetTree, MapChanged, MaterialChanged
from groundly_server.modules.indexing import CopyFailed, UnknownSource
from groundly_server.modules.jobs import (
    BackupNotRetryable,
    CancelJob,
    CoreStopping,
    DuplicateRun,
    EnqueueIndex,
    GetJob,
    Job,
    JobNotFound,
    ListJobs,
    NotRetryable,
    OtherIndexQueued,
    ReplaceRetryRefused,
    RestoreRetryRefused,
    RetryJob,
    RetryRefused,
    RunNotRetryable,
    RunQueueFull,
    StaleCopyRetry,
    UnknownPreset,
    index_of,
)
from groundly_server.modules.practice import (
    BankReplaced,
    CheckAnswer,
    DrawTest,
    GetAttempt,
    GetProgress,
    GetStandings,
    Given,
    InvalidTest,
    ListAttempts,
    NothingLeft,
    ProgressUnreadable,
    QuestionGone,
    SubmitAttempt,
    UnknownAttempt,
    UnknownScope,
)
from groundly_server.modules.retrieval import (
    GetPage,
    InvalidCitation,
    NotSearchable,
    Search,
    UnknownMaterial,
)
from groundly_server.modules.runs import (
    ChoiceNotOffered,
    GetAgentOptions,
    GetAgentUsage,
    GetRunLog,
    InvalidRunRequest,
    LimitReached,
    ListAgents,
    NoAgent,
    NotEligible,
    OptionsUnread,
    RequestRun,
    UnknownRunTopic,
)
from groundly_server.modules.sharing import (
    BackUp,
    BackupFolderFailed,
    BackupFolderRefused,
    BundleNotFound,
    Chosen,
    EnqueueImport,
    ExportBundle,
    Exported,
    ExportGone,
    GetExportInfo,
    GetImportInfo,
    GetRestoreInfo,
    InvalidBundle,
    InvalidParts,
    MaterialsUnavailable,
    NotABackup,
    NotExportable,
    PrepareExport,
    Restore,
    SubjectStale,
    TakeExport,
)
from groundly_server.modules.subjects import (
    AlreadyHere,
    CopyFromElsewhere,
    DeleteIndex,
    FolderNotAbsolute,
    FolderNotFound,
    FolderOverlapsHome,
    IndexChanged,
    IndexIsActive,
    IndexNotFound,
    IndexNotSearchable,
    InvalidSourceName,
    InvalidSubjectName,
    LeftoverSubjectData,
    ListIndexes,
    ListSubjects,
    NotAFolder,
    NothingSearchable,
    Outline,
    RemoveSubject,
    SetTitle,
    SourceIsCopied,
    SourceIsLinked,
    SourceNameTaken,
    SourceNested,
    SourcesFileInvalid,
    StoreTooNew,
    SubjectBeingIndexed,
    SubjectBusy,
    SubjectExists,
    SubjectNotFound,
    SwitchIndex,
)
from groundly_server.modules.system import (
    ClearCache,
    FollowEvents,
    GetActivity,
    GetCallTimes,
    GetJobTimes,
    GetStatus,
    InstallModels,
    InvalidCacheClearTarget,
    ListCache,
    ListModels,
    TracesUnreadable,
    UninstallModels,
    UnknownCall,
    UnloadModels,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", route_class=DishkaRoute)

# A comment line this often keeps a quiet event stream open.
PING_SECONDS = 15.0
# A listener that takes nothing for this long is disconnected.
SEND_SECONDS = 15.0


class _EventStream(EventSourceResponse):
    media_type = "text/event-stream"  # where OpenAPI files the events' schema

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """A listener given up on is left unfinished, which closes its connection: it is no
        error of Core's, so it gets no traceback."""
        try:
            await super().__call__(scope, receive, send)
        except SendTimeoutError:
            log.warning("an event listener stopped reading and was disconnected")


@router.get("/subjects")
async def subjects(mediator: FromDishka[Mediator]) -> SubjectList:
    return await mediator.send(ListSubjects())


@router.post("/subjects/{subject}/title")
async def title(subject: str, body: TitleBody, mediator: FromDishka[Mediator]) -> SubjectInfo:
    return await mediator.send(SetTitle(subject, body.title))


@router.post("/subjects/{subject}/remove")
async def remove(subject: str, _body: Empty, mediator: FromDishka[Mediator]) -> Removed:
    """Delete the subject's index and Groundly's data for it; linked folders are not touched."""
    return await mediator.send(RemoveSubject(subject))


@router.get("/subjects/{subject}/outline")
async def outline(subject: str, mediator: FromDishka[Mediator]) -> SubjectOutline:
    return await mediator.send(Outline(subject))


@router.get("/subjects/{subject}/indexes")
async def indexes(subject: str, mediator: FromDishka[Mediator]) -> IndexList:
    return await mediator.send(ListIndexes(subject))


@router.post("/subjects/{subject}/indexes/{index}/use")
async def use_index(
    subject: str, index: str, _body: Empty, mediator: FromDishka[Mediator]
) -> IndexInfo:
    return await mediator.send(SwitchIndex(subject, index))


@router.post("/subjects/{subject}/indexes/{index}/delete")
async def delete_index(
    subject: str, index: str, _body: Empty, mediator: FromDishka[Mediator]
) -> IndexList:
    return await mediator.send(DeleteIndex(subject, index))


@router.get("/subjects/{subject}/tree")
async def tree(subject: str, mediator: FromDishka[Mediator]) -> SubjectTree:
    """The topic map with the passages behind each topic; never starts the RAG service."""
    return await mediator.send(GetTree(subject))


async def _needs_origin(request: Request) -> None:
    """Routes only the page uses refuse a request with no Origin; the CLI sends none. Perimeter
    already refused a foreign one."""
    if "origin" not in request.headers:
        raise HTTPException(403, "this route is for the page")


@router.get("/progress")
async def standings(mediator: FromDishka[Mediator]) -> Standings:
    return await mediator.send(GetStandings())


@router.get("/subjects/{subject}/progress")
async def progress(subject: str, mediator: FromDishka[Mediator]) -> SubjectProgress:
    return (await mediator.send(GetProgress(subject))).progress


@router.get("/subjects/{subject}/test")
async def draw_test(
    subject: str, mediator: FromDishka[Mediator], topic: int | None = None, n: int = 10
) -> DrawnTest:
    return await mediator.send(DrawTest(subject, topic, n))


@router.post(
    "/subjects/{subject}/questions/{question_id}/check", dependencies=[Depends(_needs_origin)]
)
async def check_answer(
    subject: str, question_id: int, body: CheckBody, mediator: FromDishka[Mediator]
) -> CheckResult:
    return await mediator.send(CheckAnswer(subject, question_id, body.bank, tuple(body.selected)))


@router.post("/subjects/{subject}/attempts", dependencies=[Depends(_needs_origin)])
async def submit_attempt(
    subject: str, body: AttemptBody, mediator: FromDishka[Mediator]
) -> AttemptCreated:
    given = tuple(
        Given(a.question_id, None if a.selected is None else tuple(a.selected), a.text)
        for a in body.answers
    )
    return await mediator.send(SubmitAttempt(subject, body.token, body.bank, body.topic_id, given))


@router.get("/subjects/{subject}/attempts")
async def attempts(subject: str, mediator: FromDishka[Mediator]) -> AttemptList:
    return await mediator.send(ListAttempts(subject))


@router.get("/subjects/{subject}/attempts/{attempt_id}")
async def attempt(subject: str, attempt_id: int, mediator: FromDishka[Mediator]) -> AttemptResult:
    return await mediator.send(GetAttempt(subject, attempt_id))


@router.post("/subjects/{subject}/runs", status_code=202, dependencies=[Depends(_needs_origin)])
async def start_run(subject: str, body: RunRequest, mediator: FromDishka[Mediator]) -> JobInfo:
    """Queue an agent run; it starts when the subject is free."""
    run = RequestRun(subject, body.flow, body.topic_id, body.agent, body.model, body.effort)
    return _job_info(await mediator.send(run))


@router.get("/runs/agents")
async def agents(mediator: FromDishka[Mediator]) -> AgentList:
    """Which agents can run now. Starts the bridge and the sandbox when needed."""
    found = await mediator.send(ListAgents())
    return AgentList(agents=[AgentInfo(**p.model_dump(exclude={"install"})) for p in found])


@router.get("/runs/agents/{agent}/options")
async def agent_options(
    agent: str, mediator: FromDishka[Mediator], refresh: bool = False
) -> AgentOptions:
    """An agent's models and efforts, read if Core holds none; `refresh` reads them again."""
    return await mediator.send(GetAgentOptions(agent, refresh))


@router.get("/runs/agents/{agent}/usage")
async def agent_usage(agent: str, mediator: FromDishka[Mediator]) -> AgentUsage:
    """How much of the agent's limit is used; no pools if it can't be read."""
    return await mediator.send(GetAgentUsage(agent))


@router.get("/events", response_class=_EventStream, responses={200: {"model": JobEvent | RunEvent}})
async def events(mediator: FromDishka[Mediator]) -> _EventStream:
    """What changes from now on; read the state each time this opens. Nothing is replayed."""
    followed = mediator.stream(FollowEvents())
    # Listening before the headers go out, so a read made after them misses nothing.
    await anext(followed)

    async def body() -> AsyncIterator[dict[str, str]]:
        async with followed:
            async for change in followed:
                if change is not None:
                    yield {"event": change[0], "data": change[1]}

    return _EventStream(body(), ping=PING_SECONDS, send_timeout=SEND_SECONDS)


_RUN_FIELDS = (
    "flow",
    "topic_id",
    "agent",
    "model",
    "model_label",
    "effort",
    "gate_writes",
    "isolation",
)


def _job_data(job: Job, **detail: object) -> dict[str, object]:
    """A job's fields as its DTO takes them: a run's own are nested under `run`."""
    data: dict[str, object] = {**asdict(job)}
    data["index"] = index_of(job) if job.kind == "index" else None
    data.pop("params")  # holds folders and bundle paths; no reply carries them
    progress = job.progress
    data["progress"] = progress and {"done": progress[0], "total": progress[1]}
    run = {name: data.pop(name) for name in _RUN_FIELDS}
    data["run"] = {**run, **detail} if job.kind == "run" else None
    return data


def _files(counts: tuple[int, int] | None) -> FileCounts | None:
    return None if counts is None else FileCounts(read=counts[0], failed=counts[1])


def _job_info(job: Job, linked: str | None = None, files: tuple[int, int] | None = None) -> JobInfo:
    data = _job_data(job)
    data.pop("cache_warnings", None)
    return JobInfo.model_validate({**data, "linked": linked, "files": _files(files)})


@router.post("/subjects/{subject}/index", status_code=202)
async def index(subject: str, body: IndexBody, mediator: FromDishka[Mediator]) -> JobInfo:
    """Queue indexing; the work runs in the job, never in the request. With a path: link the
    folder if it is new, then index that source only. Without: re-index every source. With
    `copy`, the job copies the folder into the subject instead of linking it."""
    if body.path is None and body.name is not None:
        raise HTTPException(422, "a source name needs its folder — pass the folder to link")
    if body.path is None and body.as_copy:
        raise HTTPException(422, "a copy needs its folder — pass the folder to copy")
    queued = await mediator.send(
        EnqueueIndex(subject, folder=body.path, name=body.name, copy=body.as_copy, index=body.index)
    )
    return _job_info(queued.job, queued.linked)


@router.get("/jobs")
async def jobs(mediator: FromDishka[Mediator], backups: bool = False) -> JobList:
    """Backups, made every hour once scheduled, are listed only when asked for."""
    listed = await mediator.send(ListJobs(backups=backups))
    return JobList(jobs=[_job_info(j.job, files=j.files) for j in listed])


@router.get("/jobs/{job_id}")
async def job(job_id: int, mediator: FromDishka[Mediator]) -> JobDetail:
    listed, items = await mediator.send(GetJob(job_id))
    found = listed.job
    cache = CacheStats(
        hits=sum(i.cache.hits for i in items),
        misses=sum(i.cache.misses for i in items),
        corrupt=sum(i.cache.corrupt for i in items),
        write_failures=sum(i.cache.write_failures for i in items),
    )
    steps, summary = [], None
    if found.kind == "run" and (logged := await mediator.send(GetRunLog(job_id))):
        steps = [{"tool": tool, "state": state} for tool, state in logged[0]]
        summary = logged[1]
    return JobDetail.model_validate(
        {
            **_job_data(found, steps=steps, summary=summary),
            "files": _files(listed.files),
            "items": items,
            "cache": cache,
            "cache_warnings": found.cache_warnings or [],
        }
    )


@router.post("/jobs/{job_id}/cancel")
async def cancel(job_id: int, _body: Empty, mediator: FromDishka[Mediator]) -> JobInfo:
    """A queued job is cancelled at once; a running one stops after its current file."""
    return _job_info(await mediator.send(CancelJob(job_id)))


@router.post("/jobs/{job_id}/retry")
async def retry(job_id: int, _body: Empty, mediator: FromDishka[Mediator]) -> JobInfo:
    """A new job, linked to this failed, interrupted or cancelled one, that scans again."""
    return _job_info(await mediator.send(RetryJob(job_id)))


@router.get("/subjects/{subject}/search")
async def search(
    subject: str,
    q: str,
    mediator: FromDishka[Mediator],
    k: Annotated[int, Query(ge=1, le=50)] = 8,
    explain: bool = False,
    rerank: bool = True,
    profile: str | None = None,
) -> SearchResult:
    return await mediator.send(
        Search(subject, q, k, explain=explain, rerank=rerank, profile=profile)
    )


@router.get("/page")
async def page(uri: str, mediator: FromDishka[Mediator]) -> PageResult:
    return await mediator.send(GetPage(uri))


@router.get("/status")
async def status(mediator: FromDishka[Mediator]) -> Status:
    return await mediator.send(GetStatus())


@router.get("/activity")
async def activity(mediator: FromDishka[Mediator]) -> Activity:
    """Which agents called Groundly's tools and their newest calls, a page run's left out."""
    return await mediator.send(GetActivity())


@router.get("/activity/{call}/trace")
async def call_trace(call: str, mediator: FromDishka[Mediator]) -> TimeTree:
    return await mediator.send(GetCallTimes(call))


@router.get("/jobs/{job_id}/trace")
async def job_trace(job_id: int, mediator: FromDishka[Mediator]) -> TimeTree:
    await mediator.send(GetJob(job_id))  # a job that doesn't exist is a 404, not an empty tree
    return await mediator.send(GetJobTimes(job_id))


@router.get("/models")
async def models(mediator: FromDishka[Mediator]) -> ModelList:
    return await mediator.send(ListModels())


@router.post("/models/install")
async def install_models(body: InstallModelsBody, mediator: FromDishka[Mediator]) -> ModelList:
    return await mediator.send(InstallModels(body.name))


@router.post("/models/uninstall")
async def uninstall_models(_body: Empty, mediator: FromDishka[Mediator]) -> Uninstalled:
    return Uninstalled(freed=await mediator.send(UninstallModels()))


@router.post("/models/unload")
async def unload_models(_body: Empty, mediator: FromDishka[Mediator]) -> Unloaded:
    return Unloaded(stopped=await mediator.send(UnloadModels()))


@router.get("/cache")
async def cache(mediator: FromDishka[Mediator], subject: str | None = None) -> CacheListing:
    return await mediator.send(ListCache(subject))


@router.post("/cache/clear")
async def clear_cache(body: CacheClearBody, mediator: FromDishka[Mediator]) -> CacheClearResult:
    return await mediator.send(ClearCache(subject=body.subject, all_subjects=body.all_subjects))


@router.get("/subjects/{subject}/export/info")
async def export_info(
    subject: str, mediator: FromDishka[Mediator], parts: str | None = None
) -> ExportInfo:
    """What a bundle of these parts would hold: each part's count and the size of the course
    files. It prepares nothing."""
    found = await mediator.send(GetExportInfo(subject, parts))
    return ExportInfo.model_validate(asdict(found))


class _BundleResponse(FileResponse):
    """Removes the staged bundle once the reply is over, however it ended."""

    def __init__(self, exported: Exported) -> None:
        super().__init__(
            exported.path,
            media_type="application/zip",
            filename=exported.file_name,
            headers={
                "X-Groundly-Marked": str(exported.marked),
                "X-Groundly-Unread": str(exported.unread),
            },
        )
        self._release = exported.close

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._release()


@router.get(
    "/subjects/{subject}/export",
    response_class=FileResponse,
    responses={200: {"content": {"application/zip": {}}}},
)
async def export(
    subject: str, mediator: FromDishka[Mediator], parts: str | None = None
) -> FileResponse:
    """The subject as one bundle, complete on disk before the first byte is sent."""
    return _BundleResponse(await mediator.send(ExportBundle(subject, parts)))


@router.post("/subjects/{subject}/export", dependencies=[Depends(_needs_origin)])
async def prepare_export(
    subject: str, body: ExportBody, mediator: FromDishka[Mediator]
) -> PreparedExport:
    """Prepare a bundle for the page to download, once, within 10 minutes."""
    prepared = await mediator.send(PrepareExport(subject, body.parts))
    return PreparedExport.model_validate(asdict(prepared))


@router.get(
    "/exports/{export_id}",
    response_class=FileResponse,
    responses={200: {"content": {"application/zip": {}}}},
)
async def take_export(export_id: str, mediator: FromDishka[Mediator]) -> FileResponse:
    return _BundleResponse(await mediator.send(TakeExport(export_id)))


@router.post("/import/info")
async def import_info(body: ImportInfoBody, mediator: FromDishka[Mediator]) -> ImportInfo:
    """What a bundle on this computer holds and what importing it would replace."""
    found = await mediator.send(GetImportInfo(body.path, body.name))
    return ImportInfo.model_validate({**asdict(found), "parts": list(found.parts)})


@router.post("/import", status_code=202)
async def import_bundle(body: ImportBody, mediator: FromDishka[Mediator]) -> JobInfo:
    """Queue the import of a bundle on this computer; nothing is uploaded."""
    return _job_info(await mediator.send(EnqueueImport(body.path, body.name, body.replace)))


def _reasons(files: tuple[tuple[str, str | None], ...]) -> list[FileReason]:
    return [FileReason(file=file, reason=reason) for file, reason in files]


@router.post("/backup")
async def back_up(body: BackupBody, mediator: FromDishka[Mediator]) -> BackupReply:
    """Queue a backup of every course that changed since the folder was last written."""
    report = await mediator.send(BackUp(body.folder, body.confirmed))
    courses = [
        BackupCourse(
            subject=c.subject,
            state=c.state,
            job=None if c.job is None else _job_info(c.job),
            cause=c.cause,
            other=None if c.other is None else OtherCopy(**asdict(c.other)),
            missing=_reasons(c.missing),
            key_files=list(c.key_files),
            skipped=_reasons(c.skipped),
            unread=list(c.unread),
        )
        for c in report.courses
    ]
    return BackupReply(courses=courses, left=list(report.left))


@router.post("/restore/info")
async def restore_info(body: RestoreInfoBody, mediator: FromDishka[Mediator]) -> RestoreInfo:
    """What a backup folder holds; only its lists are read."""
    found = await mediator.send(GetRestoreInfo(body.folder))
    return RestoreInfo(
        courses=[
            RestorableCourse.model_validate({**asdict(c), "missing": _reasons(c.missing)})
            for c in found.courses
        ]
    )


@router.post("/restore", status_code=202)
async def restore(body: RestoreBody, mediator: FromDishka[Mediator]) -> RestoreReply:
    """Queue the restore of the chosen courses of a backup folder, one job each."""
    chosen = [Chosen(c.subject, c.digest, c.replace) for c in body.courses]
    report = await mediator.send(Restore(body.folder, chosen))
    return RestoreReply(
        courses=[
            CourseRestore(
                subject=c.subject,
                job=None if c.job is None else _job_info(c.job),
                cause=c.cause,
            )
            for c in report.courses
        ]
    )


@router.api_route(
    "/{rest:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
async def no_such_route(rest: str) -> JSONResponse:
    """Anything else under /api (a subject name with a slash in it included) is a named 404,
    never the page."""
    return JSONResponse({"detail": "no such API route"}, status_code=404)


_STATUS: dict[type[Exception], int] = {
    InvalidSubjectName: 422,
    InvalidSourceName: 422,
    InvalidCitation: 422,
    InvalidCacheClearTarget: 422,
    CopyFailed: 422,
    SourceNameTaken: 422,
    CopyFromElsewhere: 422,
    SourceIsCopied: 422,
    SourceIsLinked: 422,
    SourceNested: 422,
    NotAFolder: 422,
    FolderNotAbsolute: 422,
    FolderOverlapsHome: 422,
    LeftoverSubjectData: 409,
    SubjectBeingIndexed: 409,
    SubjectBusy: 409,
    SubjectExists: 409,
    IndexChanged: 409,
    IndexNotFound: 404,
    NothingSearchable: 409,
    IndexNotSearchable: 409,
    IndexIsActive: 409,
    IndexNotBuilt: 409,
    NotRetryable: 409,
    ReplaceRetryRefused: 409,
    OtherIndexQueued: 409,
    UnknownPreset: 422,
    RetryRefused: 409,
    RunNotRetryable: 409,
    DuplicateRun: 409,
    RunQueueFull: 409,
    NotEligible: 409,
    InvalidRunRequest: 422,
    UnknownProfile: 422,
    UnknownModel: 422,
    ModelRefused: 409,
    UnknownRunTopic: 404,
    NoAgent: 503,
    ChoiceNotOffered: 409,
    LimitReached: 409,
    OptionsUnread: 503,
    BridgeUnavailable: 503,
    SandboxUnavailable: 503,
    StaleCopyRetry: 409,
    MapChanged: 409,
    MaterialChanged: 409,
    NotSearchable: 409,
    SourcesFileInvalid: 409,
    SubjectNotFound: 404,
    UnknownSource: 404,
    UnknownMaterial: 404,
    JobNotFound: 404,
    FolderNotFound: 404,
    RagUnavailable: 503,
    CoreStopping: 503,
    RagFailed: 502,
    StoreTooNew: 409,
    WorkerBusy: 409,
    UnknownScope: 404,
    QuestionGone: 404,
    UnknownAttempt: 404,
    BankReplaced: 409,
    NothingLeft: 409,
    ProgressUnreadable: 409,
    InvalidTest: 422,
    InvalidParts: 422,
    SubjectStale: 409,
    MaterialsUnavailable: 409,
    NotExportable: 409,
    BundleNotFound: 404,
    ExportGone: 404,
    InvalidBundle: 422,
    UnknownCall: 404,
    TracesUnreadable: 409,
    BackupFolderRefused: 422,
    NotABackup: 422,
    BackupFolderFailed: 409,
    BackupNotRetryable: 409,
    RestoreRetryRefused: 409,
    AlreadyHere: 409,
}


def add_error_handlers(app: FastAPI) -> None:
    async def handler(_request: Request, exc: Exception) -> JSONResponse:
        status = next(code for t, code in _STATUS.items() if isinstance(exc, t))
        body = {"detail": str(exc)}
        if isinstance(exc, BankReplaced | NothingLeft | ChoiceNotOffered | LimitReached):
            body["code"] = exc.code
        if isinstance(exc, NoAgent) and exc.install_command:
            body["install_command"] = exc.install_command
        return JSONResponse(body, status_code=status)

    for exc_type in _STATUS:
        app.add_exception_handler(exc_type, handler)
