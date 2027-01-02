"""The RAG service's HTTP app: index files into a representation's index.db and search it.
Reached only by Core, over loopback, with the bearer token Core generated at spawn."""

import asyncio
import contextvars
import logging
import re
import shutil
import stat
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import TypeVar

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse
from groundly_contracts.api import CacheWarning, ModelList, SearchSettings
from groundly_contracts.paths import without_path
from groundly_contracts.rag import (
    RagBatchSearchRequest,
    RagBatchSearchResponse,
    RagCacheClearRequest,
    RagCacheClearResponse,
    RagCacheListRequest,
    RagCacheListResponse,
    RagCachePruneRequest,
    RagCachePruneResponse,
    RagCacheUsage,
    RagCancelResponse,
    RagCitationPlace,
    RagCitationsRequest,
    RagCitationsResponse,
    RagDropResponse,
    RagHeadingsRequest,
    RagHeadingsResponse,
    RagIndexDropResponse,
    RagIndexedRequest,
    RagIndexedResponse,
    RagIndexEvent,
    RagIndexRequest,
    RagInstallRequest,
    RagPageRequest,
    RagPageResponse,
    RagPassage,
    RagPassagesRequest,
    RagPassagesResponse,
    RagPreset,
    RagPresetList,
    RagSearchRequest,
    RagSearchResponse,
    RagTransferBuild,
    RagTransferBuildRequest,
    RagTransferExport,
    RagTransferExportRequest,
    RagUninstallResponse,
    WorkerHealth,
)
from groundly_telemetry import FASTAPI_TELEMETRY_OFF, TracingMiddleware
from groundly_telemetry.service import BearerToken

from groundly_rag import citations, profiles, retrieval
from groundly_rag.channels import CHANNELS
from groundly_rag.chunking import Chunker, load_tokenizer
from groundly_rag.embedder import BgeM3, Embedder
from groundly_rag.embedding.embeddings import ModelDownloadError, ModelOutputError
from groundly_rag.engines import ENGINES, CannotBuild, Engine
from groundly_rag.extraction.extract import SubprocessExtractor
from groundly_rag.extraction_cache import (
    CacheUnavailableError,
    CacheUnsafePathError,
    ExtractionCache,
    ExtractionCacheError,
)
from groundly_rag.fusion import METHODS
from groundly_rag.index_store import (
    IndexMissing,
    IndexOutdated,
    IndexStore,
    IndexTooNew,
    RepresentationMismatch,
)
from groundly_rag.models.paths import is_link
from groundly_rag.models.store import ModelFetchError, ModelMissing, ModelStore, default_store
from groundly_rag.pipeline import IndexPipeline, OfflineTokenizer
from groundly_rag.presets import PRESETS, NotOffered, Preset, find, same
from groundly_rag.reranker import BgeReranker, Reranker
from groundly_rag.transfer import (
    TransferRefused,
    build_index,
    export_passages,
    named_failures,
    transfer_folder,
)

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_Encoded = TypeVar("_Encoded")

_logger = logging.getLogger(__name__)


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
        if is_link(folder):
            raise HTTPException(409, "the representation path contains a symlink or junction")
    return folder / "index.db"


def _open(path: Path, *, read_only: bool = False, preset: Preset | None = None) -> IndexStore:
    """A writable open given `preset` rebuilds an index built with other settings."""
    try:
        return IndexStore(
            path, read_only=read_only, built_with=preset.built_with if preset else None
        )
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
    extra_presets: Sequence[Preset] = (),
    all_presets: bool = False,
    extra_engines: Sequence[Engine] = (),
) -> FastAPI:
    """An extra preset replaces a built-in one of the same name. `all_presets` also offers the
    ones that aren't offered to students."""
    every = {p.name: p for p in (*PRESETS, *extra_presets)}
    presets = {name: p for name, p in every.items() if p.offered or all_presets}
    engines = {**ENGINES, **{engine.name: engine for engine in extra_engines}}
    # The engines whose model a student may install by name, whatever `all_presets` says.
    installable = {
        engine.name: engine
        for preset in every.values()
        if preset.offered
        and (engine := engines.get(preset.built_with.engine)) is not None
        and engine.model is not None
    }

    def _engine(preset: Preset) -> Engine | None:
        """What reads this preset's PDFs and images in place of Docling."""
        named = preset.built_with.engine
        return None if named == "docling" else engines[named]

    def _refuse_unbuildable(engine: Engine) -> None:
        if cause := engine.cannot_run():
            raise CannotBuild(cause)
        if engine.model is not None:
            try:
                model_store.path(engine.model)
            except ModelMissing as exc:
                raise CannotBuild(_missing_cause(engine, exc)) from exc

    def _missing_cause(engine: Engine, exc: ModelMissing) -> str:
        """Why a job on this engine has no model, with the command where one would help."""
        unsafe = f"{engine.title}'s model couldn't be loaded"
        cause = without_path(str(exc), unsafe) or unsafe
        if exc.name == engine.model and exc.reason is None and engine.name in installable:
            cause += f" — run `groundly models install {engine.name}`"
        return cause

    model_store = models if models is not None else default_store(home)
    offered_models = {engine.model for engine in installable.values()}
    unlisted = {
        name
        for name, spec in model_store.specs.items()
        if spec.engine_title and name not in offered_models
    }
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
    maintenance: dict[str, str] = {}
    operations: dict[str, threading.Event] = {}
    active_searches = 0
    active_installs = 0
    # The stop flags of exports that give way, by course. A release of a course notifies.
    giving_way: dict[str, threading.Event] = {}
    in_flight_lock = threading.Condition()

    def _reject_maintenance(subject: str) -> None:
        if subject in maintenance:
            raise HTTPException(409, f"subject {subject} is busy ({maintenance[subject]})")

    def _clear_way_locked(subjects: list[str], wait: float) -> None:
        """Stop the exports of these courses that give way and wait, at most `wait` seconds,
        for their end. The lock is released only while waiting."""

        def clear() -> bool:
            held = [giving_way[s] for s in subjects if s in giving_way]
            for stop in held:
                stop.set()
            return not held

        in_flight_lock.wait_for(clear, wait)

    @contextmanager
    def _reserve_maintenance(
        subjects: list[str],
        action: str,
        *,
        wait: float = 5.0,
        gives_way: threading.Event | None = None,
    ) -> Iterator[None]:
        """`gives_way` is the stop flag of work that later work on the course sets."""
        with in_flight_lock:
            _clear_way_locked(subjects, wait)
            for subject in subjects:
                if subject in in_flight:
                    raise HTTPException(409, f"subject {subject} is being indexed")
                _reject_maintenance(subject)
            maintenance.update(dict.fromkeys(subjects, action))
            if gives_way is not None:
                giving_way.update(dict.fromkeys(subjects, gives_way))
        try:
            yield
        finally:
            with in_flight_lock:
                for subject in subjects:
                    del maintenance[subject]
                    giving_way.pop(subject, None)
                in_flight_lock.notify_all()

    def _working_locked() -> list[str]:
        work = [
            *(f"indexing {subject}" for subject, count in in_flight.items() for _ in range(count)),
            *(f"{maintenance[subject]} for {subject}" for subject in sorted(maintenance)),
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

    def _run(
        req: RagIndexRequest,
        store: IndexStore,
        stop: threading.Event,
        emit: Callable[[RagIndexEvent | None], None],
        pipeline: IndexPipeline,
    ) -> None:
        """Index the files in order, emitting each outcome after its commit, then the done line."""
        try:
            for event in pipeline.run(req, stop):
                emit(event)
        finally:
            # The store is closed before the subject is released, so a drop never deletes an
            # open index; release and end-of-stream happen even if closing fails.
            try:
                store.close()
            finally:
                _release(req)
                emit(None)

    @app.get("/presets")
    async def list_presets() -> RagPresetList:
        return RagPresetList(
            items=[RagPreset(name=p.name, title=p.title) for p in presets.values()]
        )

    @app.post("/index")
    async def index(req: RagIndexRequest) -> StreamingResponse:
        preset = find(presets, req.representation)
        engine = _engine(preset)
        path = _index_path(home, req.subject, req.representation)
        if is_link(home / "staging"):
            raise HTTPException(409, "the staging path contains a symlink or junction")
        stop = threading.Event()

        def _register() -> None:
            with in_flight_lock:
                _clear_way_locked([req.subject], 5.0)
                if stop.is_set():
                    return  # the request was cancelled while this waited
                if req.operation in operations:
                    raise HTTPException(409, f"operation {req.operation} is already running")
                _reject_maintenance(req.subject)
                operations[req.operation] = stop
                in_flight[req.subject] = in_flight.get(req.subject, 0) + 1

        # Registered before the store is opened (which creates index.db), so a drop that arrives
        # once the run is accepted is refused instead of deleting the folder under it.
        try:
            await run_in_threadpool(_register)
        except BaseException:
            # A cancel leaves the thread running: it registers nothing once `stop` is set, and
            # what it had registered is released here.
            with in_flight_lock:
                stop.set()
                if operations.get(req.operation) is stop:
                    _release(req)
            raise

        def _prepare() -> tuple[Path | None, Path | None, Chunker, IndexStore]:
            docling_path = model_store.path("docling") if own_extractor else None
            engine_model = None
            if engine is not None and engine.model is not None:
                engine_model = model_store.path(engine.model)
            tokenizer = load_tokenizer(docling_path) if docling_path else OfflineTokenizer()
            chunker = preset.build(tokenizer, emb)
            return docling_path, engine_model, chunker, _open(path, preset=preset)

        try:
            docling, engine_model, active_chunker, store = await run_in_threadpool(_prepare)
        except ModelMissing as exc:
            _release(req)
            detail = str(exc) if engine is None else _missing_cause(engine, exc)
            raise HTTPException(502, detail) from exc
        except BaseException:
            _release(req)
            raise
        cache = ExtractionCache(home / "subjects" / req.subject / "extraction-cache")
        pipeline = IndexPipeline(
            staging_root=home / "staging",
            store=store,
            embedder=emb,
            chunker=active_chunker,
            extractor_argv=extractor_argv,
            docling=docling,
            extractor_factory=lambda: SubprocessExtractor(
                argv=extractor_argv, docling=docling, engine=engine, engine_model=engine_model
            ),
            cache=cache if cache.available else None,
            models=model_store,
            engine=engine,
        )
        loop = asyncio.get_running_loop()
        lines: asyncio.Queue[str | None] = asyncio.Queue()

        def emit(event: RagIndexEvent | None) -> None:
            line = None if event is None else event.model_dump_json() + "\n"
            loop.call_soon_threadsafe(lines.put_nowait, line)

        # Extraction stays off the event loop; the thread outlives a closed connection only
        # until its current file is committed.
        threading.Thread(
            target=contextvars.copy_context().run,
            args=(_run, req, store, stop, emit, pipeline),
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

    @contextmanager
    def _searching(
        req: RagSearchRequest | RagBatchSearchRequest, encode: Callable[[], _Encoded]
    ) -> Iterator[tuple[IndexStore, _Encoded]]:
        """An open index and the encoded query or queries, counted as a search while in use."""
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
            encoded = encode()
            store = _open_readonly(path, req.subject)
            yield store, encoded
        except (ModelFetchError, ModelMissing, ModelDownloadError, ModelOutputError) as exc:
            raise HTTPException(502, str(exc)) from exc
        finally:
            if store is not None:
                store.close()
            with in_flight_lock:
                active_searches -= 1

    def _search(req: RagSearchRequest) -> RagSearchResponse:
        # Before any model loads or downloads.
        try:
            profile = profiles.find(req.profile)
        except profiles.UnknownProfile as exc:
            raise HTTPException(422, str(exc)) from exc
        with _searching(req, lambda: retrieval.encode_query(emb, req.query)) as (store, encoded):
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
                    profile=profile,
                    leave_out=req.leave_out,
                ),
                settings=SearchSettings(
                    profile=profile.name,
                    channels=list(profile.channels),
                    depth=profile.depth,
                    fusion=profile.fusion,
                    rerank_pool=profile.rerank_pool(req.k, req.rerank),
                ),
            )

    def _search_batch(req: RagBatchSearchRequest) -> RagBatchSearchResponse:
        # Before any model loads: a gate is never searched with a setting it didn't name.
        if not set(req.channels) <= {channel.name for channel in CHANNELS}:
            raise HTTPException(422, "unknown channel")
        if req.fusion not in METHODS:
            raise HTTPException(422, "unknown fusion method")
        with _searching(req, lambda: retrieval.encode_queries(emb, req.queries)) as (
            store,
            encoded,
        ):
            return RagBatchSearchResponse(
                results=retrieval.search_many(
                    store,
                    emb,
                    rer,
                    req.queries,
                    req.k,
                    channels=req.channels,
                    depth=req.depth,
                    fusion=req.fusion,
                    rerank=req.rerank,
                    encoded=encoded,
                    leave_out=req.leave_out,
                )
            )

    def _page(req: RagPageRequest) -> RagPageResponse:
        path = _index_path(home, req.subject, req.representation)
        store = _open_readonly(path, req.subject)
        try:
            return RagPageResponse(
                chunks=store.page_chunks(req.source, req.relative_path, req.page)
            )
        finally:
            store.close()

    def _headings(req: RagHeadingsRequest) -> RagHeadingsResponse:
        path = _index_path(home, req.subject, req.representation)
        store = _open_readonly(path, req.subject)
        try:
            return RagHeadingsResponse(files=store.headings(req.source, req.prefix))
        finally:
            store.close()

    def _indexed(req: RagIndexedRequest) -> RagIndexedResponse:
        """A missing or outdated index, or one built with other settings, holds nothing usable:
        every file must be indexed."""
        preset = find(presets, req.representation)
        # Core asks this before a job changes anything, so the refusal belongs here.
        if (engine := _engine(preset)) is not None:
            _refuse_unbuildable(engine)
        path = _index_path(home, req.subject, req.representation)
        try:
            store = _open(path, read_only=True)
        except (IndexMissing, IndexOutdated):
            return RagIndexedResponse(title=preset.title, files=[])
        try:
            files = store.indexed() if same(store.built_with, preset.built_with) else []
            return RagIndexedResponse(title=preset.title, files=files)
        finally:
            store.close()

    @app.post("/indexed")
    async def indexed(req: RagIndexedRequest) -> RagIndexedResponse:
        return await run_in_threadpool(_indexed, req)

    @app.post("/search")
    async def search(req: RagSearchRequest) -> RagSearchResponse:
        return await run_in_threadpool(_search, req)

    @app.post("/search/batch")
    async def search_batch(req: RagBatchSearchRequest) -> RagBatchSearchResponse:
        return await run_in_threadpool(_search_batch, req)

    @app.post("/page")
    async def page(req: RagPageRequest) -> RagPageResponse:
        return await run_in_threadpool(_page, req)

    def _passages(req: RagPassagesRequest) -> RagPassagesResponse:
        path = _index_path(home, req.subject, req.representation)
        store = _open_readonly(path, req.subject)
        try:
            return RagPassagesResponse(passages=store.passages(req.handles))
        finally:
            store.close()

    @app.post("/passages")
    async def passages(req: RagPassagesRequest) -> RagPassagesResponse:
        return await run_in_threadpool(_passages, req)

    def _citations(req: RagCitationsRequest) -> RagCitationsResponse:
        staged = home if req.home is None else transfer_folder(home, req.home, direct=True)
        store = _open_readonly(_index_path(staged, req.subject, req.representation), req.subject)
        file = req.file
        try:
            passages = store.file_passages(file.source, file.relative_path, file.sha256)
        finally:
            store.close()

        def reply(place: citations.Place) -> RagCitationPlace:
            held = place.passage
            passage = None
            if held is not None:
                passage = RagPassage(
                    handle=held.handle,
                    source=file.source,
                    relative_path=file.relative_path,
                    sha256=file.sha256,
                    page=held.page,
                    heading_path=held.heading_path,
                    text=held.text,
                )
            return RagCitationPlace(page=place.page, passage=passage)

        found = citations.find(passages, req.citations)
        return RagCitationsResponse(places=[None if p is None else reply(p) for p in found])

    @app.post("/citations")
    async def find_citations(req: RagCitationsRequest) -> RagCitationsResponse:
        return await run_in_threadpool(_citations, req)

    @app.post("/headings")
    async def headings(req: RagHeadingsRequest) -> RagHeadingsResponse:
        return await run_in_threadpool(_headings, req)

    @contextmanager
    def _operation(operation: str) -> Iterator[threading.Event]:
        stop = threading.Event()
        with in_flight_lock:
            if operation in operations:
                raise HTTPException(409, f"operation {operation} is already running")
            operations[operation] = stop
        try:
            yield stop
        finally:
            with in_flight_lock:
                del operations[operation]

    # An export's and a build's reservations belong to the worker thread, so they are held,
    # and shown as work, until it ends, whatever happens to the request.
    def _export(req: RagTransferExportRequest) -> RagTransferExport:
        folder = transfer_folder(home, req.folder)
        path = _index_path(home, req.subject, req.representation)
        cancellable = _operation(req.operation) if req.operation else nullcontext()
        with (
            cancellable as stop,
            _reserve_maintenance([req.subject], "exporting", gives_way=stop),
            named_failures("export the index"),
        ):
            store = _open_readonly(path, req.subject)
            try:
                return export_passages(store, folder, req, stop)
            finally:
                store.close()

    def _build(req: RagTransferBuildRequest) -> RagTransferBuild:
        preset = find(presets, req.representation)
        staged = transfer_folder(home, req.home, direct=True)
        folder = transfer_folder(home, req.folder)
        path = _index_path(staged, req.subject, req.representation)
        with _reserve_maintenance([req.subject], "importing"), _operation(req.operation) as stop:
            return build_index(path, folder, home / "staging", req, stop, preset)

    @app.exception_handler(TransferRefused)
    async def refused(request: Request, exc: TransferRefused) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(NotOffered)
    async def not_offered(request: Request, exc: NotOffered) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(CannotBuild)
    async def cannot_build(request: Request, exc: CannotBuild) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.post("/transfer/export")
    async def transfer_export(req: RagTransferExportRequest) -> RagTransferExport:
        return await run_in_threadpool(_export, req)

    @app.post("/transfer/build")
    async def transfer_build(req: RagTransferBuildRequest) -> RagTransferBuild:
        return await run_in_threadpool(_build, req)

    def _remove_passages(req: RagCachePruneRequest) -> bool:
        """Forget the removed files in every index of the course, and delete an index nothing can
        search. No index is rebuilt. Returns False when one was left alone or failed."""
        # Refused before anything is listed: nothing behind a linked folder is opened or deleted.
        representations = home
        for part in ("subjects", req.subject, "representations"):
            representations /= part
            if is_link(representations):
                return False
        if not representations.exists():
            return True
        removed = [(f.source, f.relative_path) for f in req.removed]
        dealt_with = True
        for entry in sorted(representations.iterdir()):
            if not (is_link(entry) or entry.is_dir()):
                continue  # a stray file, such as .DS_Store
            try:
                path = _index_path(home, req.subject, entry.name)
                try:
                    # Decides what to do without changing anything.
                    IndexStore(path, read_only=True).close()
                except IndexOutdated:
                    shutil.rmtree(path.parent)
                except IndexMissing:
                    pass  # opening would create one
                else:
                    if removed:
                        store = IndexStore(path)
                        try:
                            store.remove_files(removed)
                            store.scrub()
                        finally:
                            store.close()
            except Exception as exc:  # noqa: BLE001 - the next index is still cleaned
                _logger.warning("deleting passages failed (%s)", type(exc).__name__)
                dealt_with = False
        return dealt_with

    def _prune_cache(req: RagCachePruneRequest) -> RagCachePruneResponse:
        if not _NAME.fullmatch(req.subject):
            raise HTTPException(422, f"invalid name {req.subject!r}")
        cache = ExtractionCache(home / "subjects" / req.subject / "extraction-cache")
        # This synchronous reservation belongs to the worker thread and survives HTTP cancellation.
        with _reserve_maintenance([req.subject], "pruning cache"):
            warnings: list[CacheWarning] = []
            try:
                if not _remove_passages(req):
                    warnings.append("prune_failed")
            except Exception as exc:  # noqa: BLE001 - a warning; the cache is still pruned
                _logger.warning("deleting passages failed (%s)", type(exc).__name__)
                warnings.append("prune_failed")
            if cache.available:
                pruned = cache.prune(req.current, req.removed)
                warnings += [w for w in pruned if w not in warnings]
            return RagCachePruneResponse(warnings=warnings)

    @app.post("/cache/prune")
    async def prune_cache(req: RagCachePruneRequest) -> RagCachePruneResponse:
        return await run_in_threadpool(_prune_cache, req)

    def _list_cache(req: RagCacheListRequest) -> RagCacheListResponse:
        if len(set(req.subjects)) != len(req.subjects):
            raise HTTPException(422, "duplicate subject in cache list request")
        items: list[RagCacheUsage] = []
        for subject in req.subjects:
            if not _NAME.fullmatch(subject):
                raise HTTPException(422, f"invalid name {subject!r}")
            cache = ExtractionCache(home / "subjects" / subject / "extraction-cache")
            try:
                entries, total_bytes = cache.usage()
            except CacheUnavailableError as exc:
                raise HTTPException(503, str(exc)) from exc
            except CacheUnsafePathError as exc:
                raise HTTPException(409, str(exc)) from exc
            except ExtractionCacheError as exc:
                raise HTTPException(500, str(exc)) from exc
            items.append(RagCacheUsage(subject=subject, entries=entries, bytes=total_bytes))
        return RagCacheListResponse(items=items)

    @app.post("/cache/list")
    async def list_cache(req: RagCacheListRequest) -> RagCacheListResponse:
        return await run_in_threadpool(_list_cache, req)

    def _clear_cache(req: RagCacheClearRequest) -> RagCacheClearResponse:
        if len(set(req.subjects)) != len(req.subjects):
            raise HTTPException(422, "duplicate subject in cache clear request")
        for subject in req.subjects:
            if not _NAME.fullmatch(subject):
                raise HTTPException(422, f"invalid name {subject!r}")
        with _reserve_maintenance(req.subjects, "clearing cache"):
            cleared: list[RagCacheUsage] = []
            failures: dict[str, str] = {}
            for subject in req.subjects:
                cache = ExtractionCache(home / "subjects" / subject / "extraction-cache")
                try:
                    entries, total_bytes, error = cache.clear()
                except CacheUnavailableError as exc:
                    failures[subject] = str(exc)
                    continue
                if entries > 0 or error is None:
                    cleared.append(
                        RagCacheUsage(subject=subject, entries=entries, bytes=total_bytes)
                    )
                if error is not None:
                    failures[subject] = error
            return RagCacheClearResponse(cleared=cleared, failures=failures)

    @app.post("/cache/clear")
    async def clear_cache(req: RagCacheClearRequest) -> RagCacheClearResponse:
        return await run_in_threadpool(_clear_cache, req)

    def _drop(subject: str) -> RagDropResponse:
        if not _NAME.fullmatch(subject):
            raise HTTPException(422, f"invalid name {subject!r}")
        with _reserve_maintenance([subject], "removing index and cache", wait=0.5):
            # A symlink anywhere on the way would point the delete outside the home folder.
            for part in (
                "subjects",
                f"subjects/{subject}",
                f"subjects/{subject}/representations",
                f"subjects/{subject}/extraction-cache",
            ):
                if is_link(home / part):
                    raise HTTPException(
                        409,
                        f"{part} is a symlink — Groundly deletes only its "
                        "own folders; remove the link by hand",
                    )
            removed = False
            for folder, label in (
                ("extraction-cache", "extraction cache"),
                ("representations", "representations"),
            ):
                target = home / "subjects" / subject / folder
                try:
                    mode = target.lstat().st_mode
                except FileNotFoundError:
                    continue
                except OSError as exc:
                    raise HTTPException(
                        500, f"could not inspect {label} for {subject} — {exc}"
                    ) from exc
                if not stat.S_ISDIR(mode):
                    raise HTTPException(409, f"the {label} path for {subject} is not a directory")
                try:
                    shutil.rmtree(target)
                except OSError as exc:
                    description = (
                        f"the index of {subject}"
                        if folder == "representations"
                        else f"extraction cache for {subject}"
                    )
                    raise HTTPException(500, f"could not delete {description} — {exc}") from exc
                removed = True
        return RagDropResponse(subject=subject, removed=removed)

    @app.post("/subjects/{subject}/drop")
    async def drop(subject: str) -> RagDropResponse:
        return await run_in_threadpool(_drop, subject)

    def _drop_index(subject: str, representation: str) -> RagIndexDropResponse:
        for name in (subject, representation):
            if not _NAME.fullmatch(name):
                raise HTTPException(422, f"invalid name {name!r}")
        with _reserve_maintenance([subject], "removing an index", wait=0.5):
            folder = _index_path(home, subject, representation).parent  # refuses names and links
            try:
                mode = folder.lstat().st_mode
            except FileNotFoundError:
                return RagIndexDropResponse(subject=subject, representation=representation)
            except OSError as exc:
                fallback = f"could not inspect an index of {subject}"
                raise HTTPException(500, without_path(f"{fallback} — {exc}", fallback)) from exc
            if not stat.S_ISDIR(mode):
                raise HTTPException(409, f"the index path for {subject} is not a directory")
            try:
                shutil.rmtree(folder)
            except FileNotFoundError:
                pass  # an earlier deletion got this far
            except OSError as exc:
                fallback = f"could not delete an index of {subject}"
                raise HTTPException(500, without_path(f"{fallback} — {exc}", fallback)) from exc
        return RagIndexDropResponse(subject=subject, representation=representation)

    @app.post("/subjects/{subject}/representations/{representation}/drop")
    async def drop_index(subject: str, representation: str) -> RagIndexDropResponse:
        return await run_in_threadpool(_drop_index, subject, representation)

    @app.get("/models")
    async def models_list() -> ModelList:
        return await run_in_threadpool(model_store.listing, unlisted)

    def _install(req: RagInstallRequest) -> ModelList:
        nonlocal active_installs
        if req.model is not None:
            engine = installable.get(req.model)
            if engine is None or engine.model is None:
                offered = ", ".join(installable)
                choice = f"use one of: {offered}" if offered else "this Groundly offers none"
                named = req.model if len(req.model) <= 100 else f"{req.model[:100]}…"
                raise HTTPException(422, f"there is no optional model `{named}` — {choice}")
            if cause := engine.cannot_run():
                raise HTTPException(409, cause)
            needed = [engine.model]
        elif req.purpose == "all":
            # An optional model is fetched only when it is asked for by name.
            needed = [name for name, spec in model_store.specs.items() if not spec.engine_title]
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
        return model_store.listing(unlisted)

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

    app.add_middleware(BearerToken, token=token, name="RAG")
    app.add_middleware(TracingMiddleware)
    return app
