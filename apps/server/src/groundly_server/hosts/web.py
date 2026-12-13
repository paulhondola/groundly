"""The page: the committed SvelteKit build with SPA fallback, plus inline material serving."""

from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, FastAPI
from fastapi.responses import PlainTextResponse, Response, StreamingResponse
from mediary import Mediator
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles

from groundly_server.modules.subjects import MaterialUnreadable, OpenMaterial, SubjectNotFound

STATIC = Path(__file__).parent.parent / "static"

router = APIRouter(route_class=DishkaRoute)


def _is_material_path(path: str, scope_path: str) -> bool:
    for candidate in (path.split("/"), scope_path.lstrip("/").split("/")):
        if len(candidate) >= 3 and candidate[0] == "s" and "materials" in candidate[2:]:
            return True
    return False


@router.get("/s/{subject}/materials/{source}/{relative_path:path}", include_in_schema=False)
async def material(
    subject: str,
    source: str,
    relative_path: str,
    mediator: FromDishka[Mediator],
) -> Response:
    try:
        fh, size = await mediator.send(OpenMaterial(subject, source, relative_path))
    except (MaterialUnreadable, SubjectNotFound):
        return PlainTextResponse("unknown material", status_code=404)

    def _stream(handle: BinaryIO) -> Iterator[bytes]:
        try:
            while chunk := handle.read(65536):
                yield chunk
        finally:
            handle.close()

    return StreamingResponse(
        _stream(fh),
        media_type="application/pdf",
        headers={
            "Content-Length": str(size),
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
        },
        background=BackgroundTask(fh.close),
    )


class _Spa(StaticFiles):
    async def get_response(self, path: str, scope):
        try:
            return await super().get_response(path, scope)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            if _is_material_path(path, scope.get("path", "")):
                return PlainTextResponse("unknown material", status_code=404)
            if path.split("/")[0] in ("api", "mcp"):
                raise
            return await super().get_response("index.html", scope)


def mount(app: FastAPI) -> None:
    app.mount("/", _Spa(directory=STATIC, html=True), name="page")
