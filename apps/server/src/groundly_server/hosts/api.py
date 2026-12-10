"""Core's HTTP API. Every route dispatches one message through the mediator."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, FastAPI, Query, Request
from fastapi.responses import JSONResponse
from groundly_contracts.api import (
    Empty,
    IndexBody,
    IndexResult,
    Removed,
    SearchResult,
    Status,
    SubjectInfo,
    SubjectList,
    SubjectOutline,
    TitleBody,
)
from mediary import Mediator

from groundly_server.modules.indexing import IndexSources, UnknownSource
from groundly_server.modules.retrieval import GetStatus, RagFailed, RagUnavailable, Search
from groundly_server.modules.subjects import (
    InvalidSourceName,
    InvalidSubjectName,
    LeftoverSubjectData,
    LinkSource,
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
    SubjectNotFound,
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


@router.post("/subjects/{subject}/index")
async def index(subject: str, body: IndexBody, mediator: FromDishka[Mediator]) -> IndexResult:
    """With a path: link the folder if it is new, then index that source only. Without: re-index
    every source of the subject."""
    if body.path is None:
        return await mediator.send(IndexSources(subject))
    link = await mediator.send(LinkSource(subject, body.path, body.name))
    result = await mediator.send(IndexSources(subject, (link.source,)))
    return result.model_copy(update={"linked": link.source if link.created else None})


@router.get("/subjects/{subject}/search")
async def search(
    subject: str,
    q: str,
    mediator: FromDishka[Mediator],
    k: Annotated[int, Query(ge=1, le=50)] = 8,
) -> SearchResult:
    return await mediator.send(Search(subject, q, k))


@router.get("/status")
async def status(mediator: FromDishka[Mediator]) -> Status:
    return await mediator.send(GetStatus())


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
    SourceNameTaken: 422,
    SourceNested: 422,
    NotAFolder: 422,
    LeftoverSubjectData: 409,
    SubjectBeingIndexed: 409,
    SourcesFileInvalid: 409,
    SubjectNotFound: 404,
    UnknownSource: 404,
    FileNotFoundError: 404,
    RagUnavailable: 503,
    RagFailed: 502,
    StoreTooNew: 409,
}


def add_error_handlers(app: FastAPI) -> None:
    async def handler(_request: Request, exc: Exception) -> JSONResponse:
        status = next(code for t, code in _STATUS.items() if isinstance(exc, t))
        return JSONResponse({"detail": str(exc)}, status_code=status)

    for exc_type in _STATUS:
        app.add_exception_handler(exc_type, handler)
