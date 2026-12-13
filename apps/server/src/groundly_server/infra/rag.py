"""The RAG service over HTTP. Core validates every reply against the contract models before
anything uses it."""

import asyncio
import logging
from collections.abc import AsyncGenerator

import httpx
from groundly_contracts.rag import (
    RAG_INDEX_EVENT,
    RagCancelResponse,
    RagDropResponse,
    RagFileOutcome,
    RagIndexDone,
    RagIndexedFile,
    RagIndexedRequest,
    RagIndexedResponse,
    RagIndexRequest,
    RagPageRequest,
    RagPageResponse,
    RagSearchRequest,
    RagSearchResponse,
)
from groundly_telemetry import inject_headers
from pydantic import BaseModel

from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagUnavailable
from groundly_server.modules.subjects import SubjectBeingIndexed

log = logging.getLogger(__name__)


class HttpRag:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def _post(
        self, path: str, body: BaseModel | None, timeout: float | None
    ) -> httpx.Response:
        try:
            return await self._client.post(
                path,
                content=body.model_dump_json() if body is not None else "{}",
                headers=inject_headers({"Content-Type": "application/json"}),
                timeout=timeout,
            )
        except httpx.TransportError as exc:
            raise RagUnavailable() from exc

    @staticmethod
    def _fail(response: httpx.Response) -> RagFailed:
        try:
            detail = response.json()["detail"]
        except (ValueError, KeyError, TypeError):
            detail = None
        if isinstance(detail, str):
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
            async with self._client.stream(
                "POST",
                "/index",
                content=request.model_dump_json(),
                headers=inject_headers({"Content-Type": "application/json"}),
                timeout=None,
            ) as response:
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
        except httpx.TransportError as exc:
            raise RagUnavailable() from exc
        if done is None:
            raise RagFailed("the RAG service stopped before finishing the run")
        yield done

    async def cancel(self, operation: str) -> None:
        response = await self._post(f"/index/{operation}/cancel", None, timeout=60)
        if response.status_code != 200:
            raise self._fail(response)
        if not RagCancelResponse.model_validate_json(response.content).found:
            # The run already ended, or never started: nothing was stopped.
            log.warning("the RAG service had no running operation %s to stop", operation)

    async def search(self, request: RagSearchRequest) -> RagSearchResponse:
        response = await self._post("/search", request, timeout=60)
        if response.status_code == 404:
            # Core has already found the subject: only its index can be missing or outdated.
            raise IndexNotBuilt(request.subject)
        if response.status_code != 200:
            raise self._fail(response)
        result = RagSearchResponse.model_validate_json(response.content)
        if request.explain and any(h.explain is None for h in result.hits):
            raise RagFailed("the RAG service omitted explain details")
        return result

    async def page(self, request: RagPageRequest) -> RagPageResponse:
        response = await self._post("/page", request, timeout=60)
        if response.status_code == 404:
            # Core has already found the subject: only its index can be missing or outdated.
            raise IndexNotBuilt(request.subject)
        if response.status_code != 200:
            raise self._fail(response)
        return RagPageResponse.model_validate_json(response.content)

    async def indexed(self, subject: str) -> list[RagIndexedFile]:
        response = await self._post("/indexed", RagIndexedRequest(subject=subject), timeout=60)
        if response.status_code != 200:
            raise self._fail(response)
        return RagIndexedResponse.model_validate_json(response.content).files

    async def drop(self, subject: str) -> None:
        response = await self._post(f"/subjects/{subject}/drop", None, timeout=60)
        if response.status_code != 200:
            error = self._fail(response)
            if response.status_code == 409 and str(error) == str(SubjectBeingIndexed(subject)):
                raise SubjectBeingIndexed(subject)
            raise error  # a refusal or failure that names its own cause
        RagDropResponse.model_validate_json(response.content)

    async def health(self) -> bool:
        try:
            response = await self._client.get("/health", headers=inject_headers({}), timeout=0.5)
        except httpx.HTTPError:
            return False
        return response.status_code == 200
