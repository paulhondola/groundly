"""The RAG service's HTTP app: index files into a representation's index.db and search it.
Reached only by Core, over loopback, with the bearer token Core generated at spawn."""

import asyncio
import contextlib
import contextvars
import hashlib
import hmac
import os
import re
import shutil
import threading
from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse
from groundly_contracts.api import ModelList
from groundly_contracts.rag import (
    RagCancelResponse,
    RagDropResponse,
    RagFile,
    RagFileOutcome,
    RagIndexDone,
    RagIndexedRequest,
    RagIndexedResponse,
    RagIndexRequest,
    RagInstallRequest,
    RagPageRequest,
    RagPageResponse,
    RagSearchRequest,
    RagSearchResponse,
    RagUninstallResponse,
    WorkerHealth,
)
from groundly_telemetry import FASTAPI_TELEMETRY_OFF, TracingMiddleware, traced

from groundly_rag import retrieval, staging
from groundly_rag.embedder import BgeM3, Embedder
from groundly_rag.embedding.embeddings import ModelDownloadError, ModelOutputError
from groundly_rag.extraction import formats
from groundly_rag.extraction.extract import ExtractionFailure, ModelUnavailable, SubprocessExtractor
from groundly_rag.index_store import (
    IndexMissing,
    IndexOutdated,
    IndexStore,
    IndexTooNew,
    RepresentationMismatch,
)
from groundly_rag.models.paths import is_link
from groundly_rag.models.store import ModelFetchError, ModelMissing, ModelStore, default_store
from groundly_rag.reranker import BgeReranker, Reranker
from groundly_rag.staging import SnapshotMismatch, StagingWriteError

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


class _EventStream(StreamingResponse):
    """An NDJSON stream that calls `on_close` once the response ends for any reason, a closed
    connection included, so the run behind it stops after its current file."""

    def __init__(self, content, on_close: Callable[[], None]) -> None:
        super().__init__(content, media_type="application/x-ndjson")
        self._on_close = on_close

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._on_close()


def _index_path(home: Path, subject: str, representation: str) -> Path:
    for name in (subject, representation):
        if not _NAME.fullmatch(name):
            raise HTTPException(422, f"invalid name {name!r}")
    folder = home
    for part in ("subjects", subject, "representations", representation):
        folder /= part
        if folder.is_symlink() or (hasattr(folder, "is_junction") and folder.is_junction()):
            raise HTTPException(409, "the representation path contains a symlink or junction")
    return folder / "index.db"


def _open(path: Path, *, read_only: bool = False) -> IndexStore:
    try:
        return IndexStore(path, read_only=read_only)
    except (IndexTooNew, RepresentationMismatch) as exc:
        raise HTTPException(409, str(exc)) from exc


def _open_readonly(path: Path, subject: str) -> IndexStore:
    if not path.is_file():
        raise HTTPException(404, f"subject {subject} has no index")
    try:
        return _open(path, read_only=True)
    except IndexMissing as exc:  # dropped since the check above
        raise HTTPException(404, f"subject {subject} has no index") from exc
    except IndexOutdated as exc:
        raise HTTPException(404, f"subject {subject}'s index is outdated: {exc}") from exc


def _sha256(path: Path) -> str:
    """The digest of the file's bytes; a symlink is refused, never followed."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def create_app(
    *,
    token: str,
    home: Path,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    extractor_argv: list[str] | None = None,
    embedder_idle: int = 600,
    reranker_idle: int = 300,
    models: ModelStore | None = None,
) -> FastAPI:
    model_store = models if models is not None else default_store(home)
    own_embedder = embedder is None
    own_reranker = reranker is None
    own_extractor = extractor_argv is None
    emb: Embedder = (
        embedder if embedder is not None else BgeM3(model_store, idle_seconds=embedder_idle)
    )
    rer: Reranker = (
        reranker if reranker is not None else BgeReranker(model_store, idle_seconds=reranker_idle)
    )
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, telemetry=FASTAPI_TELEMETRY_OFF)
    app.state.embedder = emb
    app.state.reranker = rer
    app.state.models = model_store

    # Subjects with an /index run in progress, which a drop must not delete files under, and each
    # running operation's stop flag. Both are held until the run's worker thread has finished.
    in_flight: dict[str, int] = {}
    operations: dict[str, threading.Event] = {}
    active_searches = 0
    active_installs = 0
    in_flight_lock = threading.Lock()

    def _working_locked() -> list[str]:
        work = [
            *(f"indexing {subject}" for subject, count in in_flight.items() for _ in range(count)),
            *(["a search"] * active_searches),
        ]
        downloading = [f"downloading {name}" for name in model_store.fetching()]
        if downloading:
            work.extend(downloading)
        elif active_installs:
            work.append("installing models")
        return work

    @app.get("/health")
    async def health() -> WorkerHealth:
        with in_flight_lock:
            working = _working_locked()
        loaded = [
            name
            for name, model in (("bge-m3", emb), ("bge-reranker-v2-m3", rer))
            if getattr(model, "loaded", False)
        ]
        return WorkerHealth(working=working, loaded=loaded)

    def _release(req: RagIndexRequest) -> None:
        with in_flight_lock:
            del operations[req.operation]
            in_flight[req.subject] -= 1
            if not in_flight[req.subject]:
                del in_flight[req.subject]

    def _outcome(
        store: IndexStore,
        f: RagFile,
        status: str,
        pages: int | None = None,
        chunks: int = 0,
        error: str | None = None,
    ) -> RagFileOutcome:
        if status != "indexed":
            # The file's earlier chunks no longer match it: they stop being citable.
            # best effort: the outcome still names the cause
            with contextlib.suppress(Exception):
                store.replace_file(f.source, f.relative_path, None, [], [])
        return RagFileOutcome(
            source=f.source,
            relative_path=f.relative_path,
            status=status,  # type: ignore[arg-type]
            pages=pages,
            chunks=chunks,
            error=error,
            sha256=f.sha256 if status == "indexed" else None,
        )

    def _run(
        req: RagIndexRequest,
        store: IndexStore,
        stop: threading.Event,
        emit: Callable[[RagFileOutcome | RagIndexDone | None], None],
        docling: Path | None,
    ) -> None:
        """Index the files in order, emitting each outcome after its commit, then the done line.
        `stop` is checked before each file, so a cancel never interrupts a file mid-commit."""
        try:
            cancelled = False
            with contextlib.ExitStack() as stack:
                try:
                    work = stack.enter_context(staging.workspace(home / "staging"))
                except OSError as exc:
                    for f in req.files:
                        if stop.is_set():
                            cancelled = True
                            break
                        reason = formats.skip_reason(Path(f.path))
                        if reason is not None:
                            emit(_outcome(store, f, "skipped", error=reason))
                        else:
                            emit(
                                _outcome(
                                    store,
                                    f,
                                    "failed",
                                    error=f"cannot stage the file — {exc.strerror}",
                                )
                            )
                else:
                    with SubprocessExtractor(argv=extractor_argv, docling=docling) as extractor:
                        for ordinal, f in enumerate(req.files, 1):
                            if stop.is_set():
                                cancelled = True
                                break
                            emit(_index_one(f, extractor, store, work, ordinal))
            emit(RagIndexDone(done=True, cancelled=cancelled))
        finally:
            # The store is closed before the subject is released, so a drop never deletes an
            # open index; release and end-of-stream happen even if closing fails.
            try:
                store.close()
            finally:
                _release(req)
                emit(None)

    def _index_one(
        f: RagFile,
        extractor: SubprocessExtractor,
        store: IndexStore,
        work: Path,
        ordinal: int = 1,
    ) -> RagFileOutcome:
        """Indexed only when the bytes read, before extraction and after it, are the revision
        Core scanned: the chunks stored are always those of `f.sha256`."""

        def outcome(status, pages=None, chunks=0, error=None) -> RagFileOutcome:
            return _outcome(store, f, status, pages=pages, chunks=chunks, error=error)

        def run_one() -> RagFileOutcome:
            path = Path(f.path)
            reason = formats.skip_reason(path)
            if reason is not None:
                return outcome("skipped", error=reason)
            changed = "the file changed after the scan — index the subject again"
            # Isolation is per file: any extraction, embedding, storage or file-system error fails
            # this file only, and the next one indexes.
            try:
                with staging.snapshot(f, work) as staged_path, traced("extract") as extract_span:
                    extraction = extractor.extract(staged_path)
                    if extraction.pages is not None:
                        extract_span.set_attribute("groundly.pages", extraction.pages)
                    extract_span.set_attribute("groundly.chunks", len(extraction.chunks))
                with traced("embed", chunks=len(extraction.chunks)):
                    encoded = emb.encode([c.text for c in extraction.chunks])
                if _sha256(path) != f.sha256:
                    return outcome("failed", error=changed)
                with traced("store", chunks=len(extraction.chunks)):
                    store.replace_file(
                        f.source, f.relative_path, f.sha256, extraction.chunks, encoded
                    )
            except SnapshotMismatch as exc:
                return outcome("failed", error=str(exc))
            except StagingWriteError as exc:
                return outcome("failed", error=f"cannot stage the file — {exc.strerror}")
            except (ModelUnavailable, ModelMissing) as exc:
                # The environment, not the file: its earlier chunks, with their own revision, stay
                # until a retry succeeds.
                return RagFileOutcome(
                    source=f.source,
                    relative_path=f.relative_path,
                    status="failed",
                    pages=None,
                    chunks=0,
                    error=str(exc),
                )
            except ExtractionFailure as exc:
                return outcome("failed", error=str(exc))
            except OSError as exc:
                return outcome("failed", error=f"cannot read the file — {exc.strerror}")
            except Exception as exc:  # noqa: BLE001
                return outcome("failed", error=f"indexing failed — {exc}")
            return outcome("indexed", pages=extraction.pages, chunks=len(extraction.chunks))

        with traced("file", file=ordinal) as span:
            res = run_one()
            span.set_attribute("groundly.outcome", res.status)
            if res.pages is not None:
                span.set_attribute("groundly.pages", res.pages)
            if res.status == "indexed":
                span.set_attribute("groundly.chunks", res.chunks)
            return res

    @app.post("/index")
    async def index(req: RagIndexRequest) -> StreamingResponse:
        path = _index_path(home, req.subject, req.representation)
        if is_link(home / "staging"):
            raise HTTPException(409, "the staging path contains a symlink or junction")
        stop = threading.Event()
        # Registered before the store is opened (which creates index.db), so a drop that arrives
        # once the run is accepted is refused instead of deleting the folder under it.
        with in_flight_lock:
            if req.operation in operations:
                raise HTTPException(409, f"operation {req.operation} is already running")
            operations[req.operation] = stop
            in_flight[req.subject] = in_flight.get(req.subject, 0) + 1
        docling: Path | None = None
        try:
            if own_extractor:
                docling = model_store.path("docling")
            store = await run_in_threadpool(_open, path)
        except ModelMissing as exc:
            _release(req)
            raise HTTPException(502, str(exc)) from exc
        except BaseException:
            _release(req)
            raise
        loop = asyncio.get_running_loop()
        lines: asyncio.Queue[str | None] = asyncio.Queue()

        def emit(event: RagFileOutcome | RagIndexDone | None) -> None:
            line = None if event is None else event.model_dump_json() + "\n"
            loop.call_soon_threadsafe(lines.put_nowait, line)

        # Extraction stays off the event loop; the thread outlives a closed connection only
        # until its current file is committed.
        threading.Thread(
            target=contextvars.copy_context().run,
            args=(_run, req, store, stop, emit, docling),
            name="rag-index",
        ).start()

        async def body():
            while (line := await lines.get()) is not None:
                yield line

        return _EventStream(body(), on_close=stop.set)

    @app.post("/index/{operation}/cancel")
    async def cancel(operation: str) -> RagCancelResponse:
        with in_flight_lock:
            stop = operations.get(operation)
        if stop is not None:
            stop.set()
        return RagCancelResponse(found=stop is not None)

    def _search(req: RagSearchRequest) -> RagSearchResponse:
        nonlocal active_searches
        with in_flight_lock:
            active_searches += 1
        store: IndexStore | None = None
        try:
            path = _index_path(home, req.subject, req.representation)
            # Skip query embedding when no index exists; _open_readonly below still guards the
            # drop-while-embedding race so a concurrent drop returns 404 without recreating index.db.
            if not path.is_file():
                raise HTTPException(404, f"subject {req.subject} has no index")
            needed: list[str] = []
            if own_embedder:
                needed.append("bge-m3")
            if req.rerank and own_reranker:
                needed.append("bge-reranker-v2-m3")
            if needed:
                model_store.ensure(needed)
            encoded = retrieval.encode_query(emb, req.query)
            store = _open_readonly(path, req.subject)
            return RagSearchResponse(
                hits=retrieval.search(
                    store,
                    emb,
                    rer,
                    req.query,
                    req.k,
                    explain=req.explain,
                    rerank=req.rerank,
                    encoded=encoded,
                )
            )
        except (ModelFetchError, ModelMissing, ModelDownloadError, ModelOutputError) as exc:
            raise HTTPException(502, str(exc)) from exc
        finally:
            if store is not None:
                store.close()
            with in_flight_lock:
                active_searches -= 1

    def _page(req: RagPageRequest) -> RagPageResponse:
        path = _index_path(home, req.subject, req.representation)
        store = _open_readonly(path, req.subject)
        try:
            return RagPageResponse(
                chunks=store.page_chunks(req.source, req.relative_path, req.page)
            )
        finally:
            store.close()

    def _indexed(req: RagIndexedRequest) -> RagIndexedResponse:
        """A missing or outdated index holds nothing usable: every file must be indexed."""
        path = _index_path(home, req.subject, req.representation)
        try:
            store = _open(path, read_only=True)
        except (IndexMissing, IndexOutdated):
            return RagIndexedResponse(files=[])
        try:
            return RagIndexedResponse(files=store.indexed())
        finally:
            store.close()

    @app.post("/indexed")
    async def indexed(req: RagIndexedRequest) -> RagIndexedResponse:
        return await run_in_threadpool(_indexed, req)

    @app.post("/search")
    async def search(req: RagSearchRequest) -> RagSearchResponse:
        return await run_in_threadpool(_search, req)

    @app.post("/page")
    async def page(req: RagPageRequest) -> RagPageResponse:
        return await run_in_threadpool(_page, req)

    def _drop(subject: str) -> RagDropResponse:
        if not _NAME.fullmatch(subject):
            raise HTTPException(422, f"invalid name {subject!r}")
        with in_flight_lock:
            if subject in in_flight:
                raise HTTPException(409, f"subject {subject} is being indexed")
            # A symlink anywhere on the way would point the delete outside the home folder.
            for part in ("subjects", f"subjects/{subject}", f"subjects/{subject}/representations"):
                if (home / part).is_symlink():
                    raise HTTPException(
                        409,
                        f"{part} is a symlink — Groundly deletes only its "
                        "own folders; remove the link by hand",
                    )
            target = home / "subjects" / subject / "representations"
            removed = target.is_dir()
            if removed:
                try:
                    shutil.rmtree(target)
                except OSError as exc:
                    raise HTTPException(
                        500,
                        f"could not delete the index of {subject} — {exc.strerror}: {exc.filename}",
                    ) from exc
        return RagDropResponse(subject=subject, removed=removed)

    @app.post("/subjects/{subject}/drop")
    async def drop(subject: str) -> RagDropResponse:
        return await run_in_threadpool(_drop, subject)

    @app.get("/models")
    async def models_list() -> ModelList:
        return await run_in_threadpool(model_store.listing)

    def _install(req: RagInstallRequest) -> ModelList:
        nonlocal active_installs
        if req.purpose == "all":
            needed = list(model_store.specs)
        else:
            needed = []
            if own_embedder:
                needed.append("bge-m3")
            if own_extractor:
                needed.append("docling")
        if needed:
            with in_flight_lock:
                active_installs += 1
            try:
                model_store.ensure(needed)
            except (ModelFetchError, ModelMissing) as exc:
                raise HTTPException(502, str(exc)) from exc
            finally:
                with in_flight_lock:
                    active_installs -= 1
        return model_store.listing()

    @app.post("/models/install")
    async def install_models(req: RagInstallRequest) -> ModelList:
        return await run_in_threadpool(_install, req)

    def _uninstall() -> RagUninstallResponse:
        with in_flight_lock:
            working = _working_locked()
            if working:
                return RagUninstallResponse(freed=0, working=working)
            for model in (emb, rer):
                if callable(unload := getattr(model, "unload", None)):
                    unload()
            try:
                freed = model_store.uninstall()
            except OSError as exc:
                raise HTTPException(409, str(exc)) from exc
            return RagUninstallResponse(freed=freed, working=[])

    @app.post("/models/uninstall")
    async def uninstall_models() -> RagUninstallResponse:
        return await run_in_threadpool(_uninstall)

    app.add_middleware(_BearerToken, token=token)
    app.add_middleware(TracingMiddleware)
    return app
