"""Core's HTTP API. Every route dispatches one message through the mediator."""

from typing import Annotated

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, FastAPI, Query, Request
from fastapi.responses import JSONResponse
from groundly_contracts.api import IndexBody, IndexResult, SearchResult, Status
from mediary import Mediator

from groundly_server.modules.indexing import IndexMaterials
from groundly_server.modules.retrieval import GetStatus, RagFailed, RagUnavailable, Search
from groundly_server.modules.subjects import InvalidSubjectName, StoreTooNew, SubjectNotFound

router = APIRouter(prefix="/api", route_class=DishkaRoute)


@router.post("/subjects/{subject}/index")
async def index(subject: str, body: IndexBody, mediator: FromDishka[Mediator]) -> IndexResult:
    return await mediator.send(IndexMaterials(subject, body.path))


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
    SubjectNotFound: 404,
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
