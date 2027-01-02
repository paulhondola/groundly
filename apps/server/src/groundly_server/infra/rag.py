"""The RAG service over HTTP. Core validates every reply against the contract models before
anything uses it."""

import asyncio
import logging
import re
import sys
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Protocol, TypeVar

import httpx
from groundly_contracts.api import (
    CacheClearResult,
    CacheListing,
    CacheUsage,
    CacheWarning,
    ModelList,
)
from groundly_contracts.rag import (
    RAG_INDEX_EVENT,
    RagBatchSearchRequest,
    RagBatchSearchResponse,
    RagCacheClearRequest,
    RagCacheClearResponse,
    RagCacheListRequest,
    RagCacheListResponse,
    RagCachePruneRequest,
    RagCachePruneResponse,
    RagCancelResponse,
    RagCitationPlace,
    RagCitationsRequest,
    RagCitationsResponse,
    RagDropResponse,
    RagFileOutcome,
    RagHeadingsRequest,
    RagHeadingsResponse,
    RagHit,
    RagIndexDone,
    RagIndexDropResponse,
    RagIndexedFile,
    RagIndexedRequest,
    RagIndexedResponse,
    RagIndexRequest,
    RagInstallRequest,
    RagPageRequest,
    RagPageResponse,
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
    RelativeFile,
    WorkerHealth,
)
from groundly_telemetry import inject_headers
from pydantic import BaseModel, ValidationError

from groundly_server.infra.supervisor import Supervisor, WorkerProtocol
from groundly_server.infra.workers import (
    IndexNotBuilt,
    IndexRefused,
    ModelRefused,
    RagCrashed,
    RagFailed,
    RagStartFailed,
    RagTimedOut,
    RagUnavailable,
    UnknownModel,
    UnknownProfile,
    WorkerBusy,
)
from groundly_server.modules.subjects import SubjectBeingIndexed, short_name
from groundly_server.modules.system import WorkerState
from groundly_server.settings import Settings

log = logging.getLogger(__name__)


_Reply = TypeVar("_Reply", bound=BaseModel)
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")

# First search may download, convert, and load bge-reranker-v2-m3 or bge-m3.
SEARCH_TIMEOUT = 600


RAG_PROTOCOL = WorkerProtocol[WorkerHealth](
    name="rag",
    token_env="GROUNDLY_RAG_TOKEN",
    parse_health=WorkerHealth.model_validate_json,
    unavailable=RagUnavailable,
    crashed=RagCrashed,
    start_failed=RagStartFailed,
    busy=WorkerBusy,
)


def rag_supervisor(settings: Settings) -> Supervisor[WorkerHealth]:
    """Supervisor configured to run the RAG child process for `settings`."""
    return Supervisor(
        protocol=RAG_PROTOCOL,
        argv=[sys.executable, "-P", "-m", "groundly_rag"],
        env={
            "GROUNDLY_HOME": str(settings.home),
            "GROUNDLY_RAG_EMBEDDER_IDLE": str(settings.embedder_idle_seconds),
            "GROUNDLY_RAG_RERANKER_IDLE": str(settings.reranker_idle_seconds),
            "HF_HUB_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
        },
        log_path=settings.home / "logs" / "rag.log",
        idle_seconds=settings.rag_idle_seconds,
    )


class RagWorker(Protocol):
    """Supervisor-compatible worker handle used by HttpRag."""

    def use(self, work: str) -> AbstractAsyncContextManager[httpx.AsyncClient]: ...

    async def health(self) -> WorkerHealth | None: ...

    @property
    def state(self) -> WorkerState: ...

    async def stop_now(self) -> bool: ...


class ManagedWorker(RagWorker, Protocol):
    """Full worker handle wired by Core's composition root."""

    on_idle: Callable[[], Awaitable[None]] | None

    async def stop_if_idle(self) -> bool: ...

    async def unload(self) -> bool: ...


def _reply(model: type[_Reply], response: httpx.Response) -> _Reply:
    """A validation error can include the worker's entire input, including course text."""
    try:
        return model.model_validate_json(response.content)
    except ValidationError:
        raise RagFailed(f"the RAG service failed {model.__name__} validation") from None


class HttpRag:
    def __init__(self, worker: RagWorker) -> None:
        self._worker = worker

    async def _request(
        self,
        work: str,
        method: str,
        path: str,
        body: BaseModel | None,
        timeout: float | None,
    ) -> httpx.Response:
        try:
            async with self._worker.use(work) as client:
                if method == "GET":
                    return await client.get(path, headers=inject_headers({}), timeout=timeout)
                return await client.post(
                    path,
                    content=body.model_dump_json() if body is not None else "{}",
                    headers=inject_headers({"Content-Type": "application/json"}),
                    timeout=timeout,
                )
        except httpx.TimeoutException as exc:
            limit = f" within {timeout:g} s" if timeout is not None else ""
            raise RagTimedOut(f"the RAG service did not answer{limit}") from exc

    async def _post(
        self, work: str, path: str, body: BaseModel | None, timeout: float | None
    ) -> httpx.Response:
        return await self._request(work, "POST", path, body, timeout)

    @staticmethod
    def _detail(response: httpx.Response) -> str | None:
        """The cause a refusal names in words."""
        try:
            detail = response.json()["detail"]
        except (ValueError, KeyError, TypeError):
            return None
        return detail if isinstance(detail, str) else None

    @classmethod
    def _fail(cls, response: httpx.Response) -> RagFailed:
        detail = cls._detail(response)
        if detail is not None:
            return RagFailed(detail)
        return RagFailed(f"the RAG service failed with HTTP {response.status_code}")

    async def index(
        self, request: RagIndexRequest, accepted: asyncio.Event | None = None
    ) -> AsyncGenerator[RagFileOutcome | RagIndexDone, None]:
        """Each line validated as it arrives. Closing this iterator early closes the connection,
        which stops the run after its current file. The done line is yielded only once the stream
        has ended, when the service has released the subject. `accepted` is set when the 200
        headers arrive: the service registers the operation before it sends them."""
        done: RagIndexDone | None = None
        try:
            async with (
                self._worker.use(f"indexing {request.subject}") as client,
                client.stream(
                    "POST",
                    "/index",
                    content=request.model_dump_json(),
                    headers=inject_headers({"Content-Type": "application/json"}),
                    timeout=None,
                ) as response,
            ):
                if response.status_code != 200:
                    await response.aread()
                    raise self._fail(response)
                if accepted is not None:
                    accepted.set()
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    if done is not None:
                        raise RagFailed("the RAG service sent more after the end of the run")
                    event = RAG_INDEX_EVENT.validate_json(line)
                    if isinstance(event, RagIndexDone):
                        done = event
                    else:
                        yield event
        except ValidationError:
            raise RagFailed("the RAG service failed index event validation") from None
        if done is None:
            raise RagFailed("the RAG service stopped before finishing the run")
        yield done

    async def cancel(self, operation: str) -> None:
        response = await self._post(
            "stopping an index run", f"/index/{operation}/cancel", None, timeout=60
        )
        if response.status_code != 200:
            raise self._fail(response)
        if not _reply(RagCancelResponse, response).found:
            # The run already ended, or never started: nothing was stopped.
            log.warning("the RAG service had no running operation %s to stop", operation)

    async def _post_search(
        self, path: str, request: RagSearchRequest | RagBatchSearchRequest
    ) -> httpx.Response:
        try:
            response = await self._post("a search", path, request, timeout=SEARCH_TIMEOUT)
        except RagFailed as exc:
            if isinstance(exc.__cause__, httpx.TimeoutException):
                raise RagFailed(
                    f"{exc} — a model may still be downloading, see `groundly models`"
                ) from exc.__cause__
            raise
        if response.status_code == 404:
            # Core has already found the subject: only its index can be missing or outdated.
            raise IndexNotBuilt(request.subject)
        # A request that names a profile is refused in words for that name. A list instead is a
        # request the service could not read.
        if (
            response.status_code == 422
            and isinstance(request, RagSearchRequest)
            and request.profile is not None
            and (detail := self._detail(response)) is not None
        ):
            raise UnknownProfile(detail)
        if response.status_code != 200:
            raise self._fail(response)
        return response

    @staticmethod
    def _check_hits(answers: list[list[RagHit]], k: int) -> None:
        """No answer exceeds `k`, and all answers together cite one revision of each file."""
        revisions: dict[tuple[str, str], str] = {}
        for hits in answers:
            if len(hits) > k:
                raise RagFailed("the RAG service returned more hits than requested")
            for hit in hits:
                key = (hit.source, hit.relative_path)
                if revisions.setdefault(key, hit.sha256) != hit.sha256:
                    raise RagFailed("the RAG service mixed revisions of a search result")

    async def search_batch(self, request: RagBatchSearchRequest) -> RagBatchSearchResponse:
        response = await self._post_search("/search/batch", request)
        result = _reply(RagBatchSearchResponse, response)
        if len(result.results) != len(request.queries):
            raise RagFailed("the RAG service did not return one result per query")
        self._check_hits(result.results, request.k)
        return result

    async def search(self, request: RagSearchRequest) -> RagSearchResponse:
        response = await self._post_search("/search", request)
        result = _reply(RagSearchResponse, response)
        if request.profile is not None and result.settings.profile != request.profile:
            raise RagFailed("the RAG service used another profile than requested")
        self._check_hits([result.hits], request.k)
        for hit in result.hits:
            if request.explain:
                details = hit.explain
                if details is None:
                    raise RagFailed("the RAG service omitted explain details")
                if request.rerank != (details.rerank_score is not None):
                    raise RagFailed("the RAG service returned inconsistent reranking details")
                score = details.rerank_score if request.rerank else details.fused_score
                if hit.score != score:
                    raise RagFailed("the RAG service returned an inconsistent search score")
        return result

    async def page(self, request: RagPageRequest) -> RagPageResponse:
        response = await self._post("reading a page", "/page", request, timeout=60)
        if response.status_code == 404:
            # Core has already found the subject: only its index can be missing or outdated.
            raise IndexNotBuilt(request.subject)
        if response.status_code != 200:
            raise self._fail(response)
        result = _reply(RagPageResponse, response)
        previous = 0
        for chunk in result.chunks:
            if request.page is not None and chunk.page != request.page:
                raise RagFailed("the RAG service returned a different page than requested")
            if chunk.sha256 != result.chunks[0].sha256:
                raise RagFailed("the RAG service mixed revisions of a material")
            if (chunk.page or 0) < previous:
                raise RagFailed("the RAG service returned pages out of order")
            previous = chunk.page or 0
        return result

    async def headings(self, request: RagHeadingsRequest) -> RagHeadingsResponse:
        response = await self._post("reading headings", "/headings", request, timeout=60)
        if response.status_code == 404:
            # Core has already found the subject: only its index can be missing or outdated.
            raise IndexNotBuilt(request.subject)
        if response.status_code != 200:
            raise self._fail(response)
        result = _reply(RagHeadingsResponse, response)
        paths = [file.relative_path for file in result.files]
        if len(set(paths)) != len(paths):
            raise RagFailed("the RAG service returned duplicate files in its headings")
        prefix = request.prefix
        if prefix is not None and any(
            path != prefix and not path.startswith(f"{prefix}/") for path in paths
        ):
            raise RagFailed("the RAG service returned headings from outside the requested path")
        return result

    @staticmethod
    def _asked_passages(response: httpx.Response, handles: list[str]) -> RagPassagesResponse:
        result = _reply(RagPassagesResponse, response)
        asked = set(handles)
        seen: set[str] = set()
        revisions: dict[tuple[str, str], str] = {}
        for passage in result.passages:
            if passage.handle not in asked:
                raise RagFailed("the RAG service returned a passage that was not asked for")
            if passage.handle in seen:
                raise RagFailed("the RAG service returned the same passage twice")
            seen.add(passage.handle)
            key = (passage.source, passage.relative_path)
            if revisions.setdefault(key, passage.sha256) != passage.sha256:
                raise RagFailed("the RAG service mixed revisions of a material")
        return result

    async def passages(self, request: RagPassagesRequest) -> RagPassagesResponse:
        response = await self._post("reading passages", "/passages", request, timeout=60)
        if response.status_code == 404:
            # Core has already found the subject: only its index can be missing or outdated.
            raise IndexNotBuilt(request.subject)
        if response.status_code != 200:
            raise self._fail(response)
        return self._asked_passages(response, request.handles)

    async def find_citations(self, request: RagCitationsRequest) -> list[RagCitationPlace | None]:
        response = await self._post("finding citations", "/citations", request, timeout=60)
        if response.status_code == 404:
            # Core has already found the subject: only its index can be missing or outdated.
            raise IndexNotBuilt(request.subject)
        if response.status_code == 409:
            raise IndexRefused(str(self._fail(response)))
        if response.status_code != 200:
            raise self._fail(response)
        places = _reply(RagCitationsResponse, response).places
        if len(places) != len(request.citations):
            raise RagFailed("the RAG service did not return one answer per citation")
        file = request.file
        for citation, place in zip(request.citations, places, strict=True):
            if place is None:
                continue
            if citation.current and place.page != citation.page:
                raise RagFailed("the RAG service moved a current citation")
            passage = place.passage
            if passage is None:
                continue
            if (passage.source, passage.relative_path, passage.sha256) != (
                file.source,
                file.relative_path,
                file.sha256,
            ):
                raise RagFailed("the RAG service returned a passage of another file or revision")
            if passage.page != place.page:
                raise RagFailed("the RAG service returned a passage of another page")
            if citation.text not in passage.text:
                raise RagFailed("the RAG service returned a passage without the cited text")
        return places

    async def export_passages(self, request: RagTransferExportRequest) -> RagTransferExport:
        response = await self._post(
            f"exporting {request.subject}", "/transfer/export", request, timeout=None
        )
        if response.status_code == 404:
            # Core has already found the subject: only its index can be missing or outdated.
            raise IndexNotBuilt(request.subject)
        if response.status_code != 200:
            raise self._fail(response)
        result = _reply(RagTransferExport, response)
        asked = {(f.source, f.relative_path, f.sha256) for f in request.files}
        if result.representation != request.representation:
            raise RagFailed("the RAG service exported a different representation")
        if not {(f.source, f.relative_path, f.sha256) for f in result.stale} <= asked:
            raise RagFailed("the RAG service reported a file that was not asked for")
        if result.stale and result.passages:
            raise RagFailed("the RAG service exported passages of a stale index")
        return result

    async def build_index(self, request: RagTransferBuildRequest) -> RagTransferBuild:
        """Stopped through `cancel(request.operation)`."""
        response = await self._post(
            f"importing {request.subject}", "/transfer/build", request, timeout=None
        )
        if response.status_code != 200:
            cause = str(self._fail(response))  # may name the subject, as a bundle spelled it
            raise RagFailed(cause.replace(request.subject, short_name(request.subject)))
        result = _reply(RagTransferBuild, response)
        built = [(f.source, f.relative_path) for f in result.files]
        if not result.cancelled and built != [(f.source, f.relative_path) for f in request.files]:
            raise RagFailed("the RAG service did not report one result per file")
        return result

    async def presets(self) -> list[RagPreset]:
        response = await self._request("listing the presets", "GET", "/presets", None, timeout=60)
        if response.status_code != 200:
            raise self._fail(response)
        return _reply(RagPresetList, response).items

    async def indexed(self, subject: str, index: str) -> RagIndexedResponse:
        response = await self._post(
            "planning an index run",
            "/indexed",
            RagIndexedRequest(subject=subject, representation=index),
            timeout=60,
        )
        if response.status_code != 200:
            raise self._fail(response)
        result = _reply(RagIndexedResponse, response)
        if len({(f.source, f.relative_path) for f in result.files}) != len(result.files):
            raise RagFailed("the RAG service returned duplicate files during index inspection")
        return result

    async def prune_cache(
        self, subject: str, current: list[RagIndexedFile], removed: list[RelativeFile]
    ) -> list[CacheWarning]:
        response = await self._post(
            "pruning the extraction cache",
            "/cache/prune",
            RagCachePruneRequest(subject=subject, current=current, removed=removed),
            timeout=None,  # deleting hundreds of files' passages takes as long as it takes
        )
        if response.status_code != 200:
            raise self._fail(response)
        return _reply(RagCachePruneResponse, response).warnings

    async def list_cache(self, subjects: list[str]) -> CacheListing:
        response = await self._post(
            "listing extraction caches",
            "/cache/list",
            RagCacheListRequest(subjects=subjects),
            timeout=60,
        )
        if response.status_code != 200:
            raise self._fail(response)
        result = _reply(RagCacheListResponse, response)
        expected = set(subjects)
        seen: set[str] = set()
        for item in result.items:
            if item.subject not in expected or item.subject in seen:
                raise RagFailed(
                    "the RAG service returned an unexpected subject during cache listing"
                )
            seen.add(item.subject)
        if seen != expected:
            raise RagFailed("the RAG service omitted a subject during cache listing")
        return CacheListing(
            items=[
                CacheUsage(subject=item.subject, entries=item.entries, bytes=item.bytes)
                for item in result.items
            ]
        )

    async def clear_cache(self, subjects: list[str]) -> CacheClearResult:
        response = await self._post(
            "clearing extraction caches",
            "/cache/clear",
            RagCacheClearRequest(subjects=subjects),
            timeout=60,
        )
        if response.status_code != 200:
            error = self._fail(response)
            if response.status_code == 409:
                for subject in subjects:
                    if str(error) == str(SubjectBeingIndexed(subject)):
                        raise SubjectBeingIndexed(subject)
            raise error
        result = _reply(RagCacheClearResponse, response)
        expected = set(subjects)
        seen_cleared: set[str] = set()
        for item in result.cleared:
            if item.subject not in expected or item.subject in seen_cleared:
                raise RagFailed("the RAG service returned an unexpected subject during cache clear")
            seen_cleared.add(item.subject)
        if not set(result.failures).issubset(expected):
            raise RagFailed("the RAG service returned an unexpected failure during cache clear")
        if seen_cleared.union(result.failures) != expected:
            raise RagFailed("the RAG service omitted a subject during cache clear")
        return CacheClearResult(
            cleared=[
                CacheUsage(subject=item.subject, entries=item.entries, bytes=item.bytes)
                for item in result.cleared
            ],
            failures=dict(result.failures),
        )

    async def drop(self, subject: str) -> None:
        response = await self._post(
            "removing a subject", f"/subjects/{subject}/drop", None, timeout=60
        )
        if response.status_code != 200:
            error = self._fail(response)
            if response.status_code == 409 and str(error) == str(SubjectBeingIndexed(subject)):
                raise SubjectBeingIndexed(subject)
            raise error  # a refusal or failure that names its own cause
        if _reply(RagDropResponse, response).subject != subject:
            raise RagFailed("the RAG service confirmed removal of a different subject")

    async def drop_index(self, subject: str, index: str) -> None:
        for name in (subject, index):
            if not _NAME.fullmatch(name):
                raise RagFailed(f"invalid name {name!r}")
        response = await self._post(
            "removing an index",
            f"/subjects/{subject}/representations/{index}/drop",
            None,
            timeout=60,
        )
        if response.status_code != 200:
            error = self._fail(response)
            if response.status_code == 409 and str(error) == str(SubjectBeingIndexed(subject)):
                raise SubjectBeingIndexed(subject)
            raise error
        reply = _reply(RagIndexDropResponse, response)
        if (reply.subject, reply.representation) != (subject, index):
            raise RagFailed("the RAG service confirmed removal of a different index")

    async def prepare(self) -> None:
        response = await self._post(
            "installing models",
            "/models/install",
            RagInstallRequest(purpose="index"),
            timeout=None,
        )
        if response.status_code != 200:
            raise self._fail(response)
        _reply(ModelList, response)

    async def models(self) -> ModelList:
        response = await self._request("listing models", "GET", "/models", None, timeout=60)
        if response.status_code != 200:
            raise self._fail(response)
        return _reply(ModelList, response)

    async def install(self, name: str | None = None) -> ModelList:
        response = await self._post(
            "installing models",
            "/models/install",
            RagInstallRequest(purpose="all")
            if name is None
            else RagInstallRequest(purpose="model", model=name),
            timeout=None,
        )
        if response.status_code != 200:
            # A refusal of the name is in words; anything else is a failure of the service.
            detail = self._detail(response) if name is not None else None
            if detail is not None and response.status_code == 422:
                raise UnknownModel(detail)
            if detail is not None and response.status_code == 409:
                raise ModelRefused(detail)
            raise self._fail(response)
        return _reply(ModelList, response)

    async def uninstall(self) -> int:
        response = await self._post("uninstalling models", "/models/uninstall", None, timeout=60)
        if response.status_code != 200:
            raise self._fail(response)
        result = _reply(RagUninstallResponse, response)
        if result.working:
            raise WorkerBusy(result.working)
        return result.freed

    async def health(self) -> bool:
        return await self._worker.health() is not None

    async def silent(self) -> bool:
        """Whether RAG is running and leaves its health route unanswered. Starts nothing, and
        doesn't keep RAG awake."""
        return self._worker.state.state == "running" and await self._worker.health() is None

    async def stop_now(self) -> bool:
        return await self._worker.stop_now()
