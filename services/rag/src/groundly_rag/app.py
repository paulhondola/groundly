"""The RAG service's HTTP app: index files into a representation's index.db and search it.
Reached only by Core, over loopback, with the bearer token Core generated at spawn."""

import contextlib
import hmac
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from groundly_contracts.rag import (
    RagFileOutcome,
    RagIndexRequest,
    RagIndexResponse,
    RagSearchRequest,
    RagSearchResponse,
)
from groundly_telemetry import FASTAPI_TELEMETRY_OFF, TracingMiddleware

from groundly_rag.embedder import BgeM3Dense, Embedder
from groundly_rag.extraction import formats
from groundly_rag.extraction.extract import ExtractionFailure, ModelUnavailable, SubprocessExtractor
from groundly_rag.index_store import IndexStore, IndexTooNew

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


class _BearerToken:
    """Every request, unknown paths included, carries Core's token or gets a 401."""

    def __init__(self, app, token: str) -> None:
        self.app = app
        self._expected = f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http":
            given = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(given, self._expected):
                response = JSONResponse({"detail": "missing or wrong RAG token"}, status_code=401)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def _index_path(home: Path, subject: str, representation: str) -> Path:
    for name in (subject, representation):
        if not _NAME.fullmatch(name):
            raise HTTPException(422, f"invalid name {name!r}")
    return home / "subjects" / subject / "representations" / representation / "index.db"


def _open(path: Path) -> IndexStore:
    try:
        return IndexStore(path)
    except IndexTooNew as exc:
        raise HTTPException(409, str(exc)) from exc


def create_app(
    *,
    token: str,
    home: Path,
    embedder: Embedder | None = None,
    extractor_argv: list[str] | None = None,
) -> FastAPI:
    emb: Embedder = embedder or BgeM3Dense()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, telemetry=FASTAPI_TELEMETRY_OFF)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    def _index(req: RagIndexRequest) -> RagIndexResponse:
        store = _open(_index_path(home, req.subject, req.representation))
        outcomes: list[RagFileOutcome] = []
        try:
            with SubprocessExtractor(argv=extractor_argv) as extractor:
                for f in req.files:
                    outcomes.append(_index_one(f.path, f.relative_path, extractor, store))
        finally:
            store.close()
        return RagIndexResponse(files=outcomes)

    def _index_one(
        path: str, relative_path: str, extractor: SubprocessExtractor, store: IndexStore
    ) -> RagFileOutcome:
        def outcome(status, pages=None, chunks=0, error=None) -> RagFileOutcome:
            if status != "indexed":
                # The file's earlier chunks no longer match it: they stop being citable.
                # best effort: the outcome still names the cause
                with contextlib.suppress(Exception):
                    store.replace_file(relative_path, [], [])
            return RagFileOutcome(
                relative_path=relative_path, status=status, pages=pages, chunks=chunks, error=error
            )

        reason = formats.skip_reason(Path(path))
        if reason is not None:
            return outcome("skipped", error=reason)
        # Isolation is per file: any extraction, embedding, storage or file-system error fails
        # this file only, and the next one indexes.
        try:
            extraction = extractor.extract(Path(path))
            vectors = emb.encode_dense([c.text for c in extraction.chunks])
            store.replace_file(relative_path, extraction.chunks, vectors)
        except ModelUnavailable as exc:
            # The environment, not the file: its earlier chunks stay until a retry succeeds.
            return RagFileOutcome(
                relative_path=relative_path, status="failed", pages=None, chunks=0, error=str(exc)
            )
        except ExtractionFailure as exc:
            return outcome("failed", error=str(exc))
        except Exception as exc:  # noqa: BLE001
            return outcome("failed", error=f"indexing failed — {exc}")
        return outcome("indexed", pages=extraction.pages, chunks=len(extraction.chunks))

    @app.post("/index")
    async def index(req: RagIndexRequest) -> RagIndexResponse:
        return await run_in_threadpool(_index, req)

    def _search(req: RagSearchRequest) -> RagSearchResponse:
        path = _index_path(home, req.subject, req.representation)
        if not path.is_file():
            raise HTTPException(404, f"subject {req.subject} has no index")
        vector = emb.encode_dense([req.query])[0]
        store = _open(path)
        try:
            return RagSearchResponse(hits=store.search(vector, req.k))
        finally:
            store.close()

    @app.post("/search")
    async def search(req: RagSearchRequest) -> RagSearchResponse:
        return await run_in_threadpool(_search, req)

    app.add_middleware(_BearerToken, token=token)
    app.add_middleware(TracingMiddleware)
    return app
