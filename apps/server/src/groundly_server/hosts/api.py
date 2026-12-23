"""Core's HTTP API. Every route dispatches one message through the mediator."""

from dataclasses import asdict
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from groundly_contracts.api import (
    AttemptBody,
    AttemptCreated,
    AttemptList,
    AttemptResult,
    CacheClearBody,
    CacheClearResult,
    CacheListing,
    CacheStats,
    CheckBody,
    CheckResult,
    DrawnTest,
    Empty,
    ExportInfo,
    ImportBody,
    ImportInfo,
    ImportInfoBody,
    IndexBody,
    JobDetail,
    JobInfo,
    JobList,
    ModelList,
    PageResult,
    Removed,
    SearchResult,
    Status,
    SubjectInfo,
    SubjectList,
    SubjectOutline,
    SubjectProgress,
    SubjectTree,
    TitleBody,
    Uninstalled,
    Unloaded,
)
from mediary import Mediator
from starlette.types import Receive, Scope, Send

from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagUnavailable, WorkerBusy
from groundly_server.modules.grounding import GetTree, MapChanged, MaterialChanged
from groundly_server.modules.indexing import UnknownSource
from groundly_server.modules.jobs import (
    CancelJob,
    CoreStopping,
    EnqueueIndex,
    GetJob,
    Job,
    JobNotFound,
    ListJobs,
    NotRetryable,
    ReplaceRetryRefused,
    RetryJob,
    RetryRefused,
    StaleCopyRetry,
)
from groundly_server.modules.practice import (
    BankReplaced,
    CheckAnswer,
    DrawTest,
    GetAttempt,
    GetProgress,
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
    Search,
    UnknownMaterial,
)
from groundly_server.modules.sharing import (
    BundleNotFound,
    EnqueueImport,
    ExportBundle,
    Exported,
    GetExportInfo,
    GetImportInfo,
    InvalidBundle,
    InvalidParts,
    MaterialsUnavailable,
    NotExportable,
    SubjectStale,
)
from groundly_server.modules.subjects import (
    CopyFromElsewhere,
    FolderNotAbsolute,
    FolderNotFound,
    FolderOverlapsHome,
    InvalidSourceName,
    InvalidSubjectName,
    LeftoverSubjectData,
    ListSubjects,
    NotAFolder,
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
)
from groundly_server.modules.system import (
    ClearCache,
    GetStatus,
    InstallModels,
    InvalidCacheClearTarget,
    ListCache,
    ListModels,
    UninstallModels,
    UnloadModels,
)

router = APIRouter(prefix="/api", route_class=DishkaRoute)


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


@router.get("/subjects/{subject}/tree")
async def tree(subject: str, mediator: FromDishka[Mediator]) -> SubjectTree:
    """The topic map with the passages behind each topic; never starts the RAG service."""
    return await mediator.send(GetTree(subject))


async def _needs_origin(request: Request) -> None:
    """Routes only the page uses refuse a request with no Origin; the CLI sends none. Perimeter
    already refused a foreign one."""
    if "origin" not in request.headers:
        raise HTTPException(403, "this route is for the page")


@router.get("/subjects/{subject}/progress")
async def progress(subject: str, mediator: FromDishka[Mediator]) -> SubjectProgress:
    return await mediator.send(GetProgress(subject))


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


def _job_info(job: Job, linked: str | None = None) -> JobInfo:
    data = asdict(job)
    data.pop("cache_warnings", None)
    data.pop("params")  # holds folders and bundle paths; no reply carries them
    return JobInfo.model_validate({**data, "linked": linked})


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
        EnqueueIndex(subject, folder=body.path, name=body.name, copy=body.as_copy)
    )
    return _job_info(queued.job, queued.linked)


@router.get("/jobs")
async def jobs(mediator: FromDishka[Mediator]) -> JobList:
    return JobList(jobs=[_job_info(j) for j in await mediator.send(ListJobs())])


@router.get("/jobs/{job_id}")
async def job(job_id: int, mediator: FromDishka[Mediator]) -> JobDetail:
    found, items = await mediator.send(GetJob(job_id))
    cache = CacheStats(
        hits=sum(i.cache.hits for i in items),
        misses=sum(i.cache.misses for i in items),
        corrupt=sum(i.cache.corrupt for i in items),
        write_failures=sum(i.cache.write_failures for i in items),
    )
    data = asdict(found)
    data.pop("params")
    return JobDetail.model_validate(
        {
            **data,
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
) -> SearchResult:
    return await mediator.send(Search(subject, q, k, explain=explain, rerank=rerank))


@router.get("/page")
async def page(uri: str, mediator: FromDishka[Mediator]) -> PageResult:
    return await mediator.send(GetPage(uri))


@router.get("/status")
async def status(mediator: FromDishka[Mediator]) -> Status:
    return await mediator.send(GetStatus())


@router.get("/models")
async def models(mediator: FromDishka[Mediator]) -> ModelList:
    return await mediator.send(ListModels())


@router.post("/models/install")
async def install_models(_body: Empty, mediator: FromDishka[Mediator]) -> ModelList:
    return await mediator.send(InstallModels())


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
    """What a bundle of these parts would hold, with each part's size and count."""
    found = await mediator.send(GetExportInfo(subject, parts))
    return ExportInfo.model_validate(asdict(found))


class _BundleResponse(FileResponse):
    """Removes the staged bundle once the reply is over, however it ended."""

    def __init__(self, exported: Exported) -> None:
        super().__init__(exported.path, media_type="application/zip", filename=exported.file_name)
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


@router.post("/import/info")
async def import_info(body: ImportInfoBody, mediator: FromDishka[Mediator]) -> ImportInfo:
    """What a bundle on this computer holds and what importing it would replace."""
    found = await mediator.send(GetImportInfo(body.path, body.name))
    return ImportInfo.model_validate({**asdict(found), "parts": list(found.parts)})


@router.post("/import", status_code=202)
async def import_bundle(body: ImportBody, mediator: FromDishka[Mediator]) -> JobInfo:
    """Queue the import of a bundle on this computer; nothing is uploaded."""
    return _job_info(await mediator.send(EnqueueImport(body.path, body.name, body.replace)))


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
    IndexNotBuilt: 409,
    NotRetryable: 409,
    ReplaceRetryRefused: 409,
    RetryRefused: 409,
    StaleCopyRetry: 409,
    MapChanged: 409,
    MaterialChanged: 409,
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
    InvalidBundle: 422,
}


def add_error_handlers(app: FastAPI) -> None:
    async def handler(_request: Request, exc: Exception) -> JSONResponse:
        status = next(code for t, code in _STATUS.items() if isinstance(exc, t))
        body = {"detail": str(exc)}
        if isinstance(exc, BankReplaced | NothingLeft):
            body["code"] = exc.code
        return JSONResponse(body, status_code=status)

    for exc_type in _STATUS:
        app.add_exception_handler(exc_type, handler)
