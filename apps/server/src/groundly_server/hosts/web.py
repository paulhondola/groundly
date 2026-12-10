"""The page: the committed SvelteKit build, with SPA fallback to index.html."""

from pathlib import Path

from fastapi import FastAPI
from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles

STATIC = Path(__file__).parent.parent / "static"


class _Spa(StaticFiles):
    async def get_response(self, path: str, scope):
        try:
            return await super().get_response(path, scope)
        except HTTPException as exc:
            if exc.status_code != 404 or path.split("/")[0] in ("api", "mcp"):
                raise
            return await super().get_response("index.html", scope)


def mount(app: FastAPI) -> None:
    app.mount("/", _Spa(directory=STATIC, html=True), name="page")
