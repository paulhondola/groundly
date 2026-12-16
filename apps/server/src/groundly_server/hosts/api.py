"""Core's HTTP API. Every route dispatches one message through the mediator."""

from dataclasses import asdict
from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from groundly_contracts.api import (
    CacheClearBody,
    CacheClearResult,
    CacheListing,
    CacheStats,
    Empty,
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
    SubjectTree,
    TitleBody,
    Uninstalled,
    Unloaded,
)
from mediary import Mediator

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
    RetryJob,
    RetryRefused,
)
from groundly_server.modules.retrieval import (
    GetPage,
    InvalidCitation,
    Search,
    UnknownMaterial,
)
from groundly_server.modules.subjects import (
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
    SourceNameTaken,
    SourceNested,
    SourcesFileInvalid,
    StoreTooNew,
    SubjectBeingIndexed,
    SubjectBusy,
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


def _job_info(job: Job, linked: str | None = None) -> JobInfo:
    data = asdict(job)
    data.pop("cache_warnings", None)
    return JobInfo.model_validate({**data, "linked": linked})


@router.post("/subjects/{subject}/index", status_code=202)
async def index(subject: str, body: IndexBody, mediator: FromDishka[Mediator]) -> JobInfo:
    """Queue indexing; the work runs in the job, never in the request. With a path: link the
    folder if it is new, then index that source only. Without: re-index every source."""
    if body.path is None and body.name is not None:
        raise HTTPException(422, "a source name needs its folder — pass the folder to link")
    queued = await mediator.send(EnqueueIndex(subject, folder=body.path, name=body.name))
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
    return JobDetail.model_validate(
        {
            **asdict(found),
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
    SourceNested: 422,
    NotAFolder: 422,
    FolderNotAbsolute: 422,
    FolderOverlapsHome: 422,
    LeftoverSubjectData: 409,
    SubjectBeingIndexed: 409,
    SubjectBusy: 409,
    IndexNotBuilt: 409,
    NotRetryable: 409,
    RetryRefused: 409,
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
}


def add_error_handlers(app: FastAPI) -> None:
    async def handler(_request: Request, exc: Exception) -> JSONResponse:
        status = next(code for t, code in _STATUS.items() if isinstance(exc, t))
        return JSONResponse({"detail": str(exc)}, status_code=status)

    for exc_type in _STATUS:
        app.add_exception_handler(exc_type, handler)
