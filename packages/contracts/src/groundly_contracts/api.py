"""Core's public HTTP DTOs: what the CLI, the page and the relay exchange with Core."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IndexBody(_Strict):
    """With a path, link that folder (if new) and index it; without, re-index every source."""

    path: str | None = None
    name: str | None = None


class FileOutcome(_Strict):
    source: str
    relative_path: str
    status: Literal["indexed", "failed", "skipped", "unchanged", "missing", "returned"]
    pages: int | None
    chunks: int
    error: str | None


class IndexResult(_Strict):
    subject: str
    linked: str | None
    files: list[FileOutcome]
    unavailable_sources: list[str]


class SearchHit(_Strict):
    uri: str
    source: str
    relative_path: str
    page: int | None
    heading_path: str | None
    text: str
    score: float
    available: bool


class SearchResult(_Strict):
    subject: str
    query: str
    hits: list[SearchHit]


class Status(_Strict):
    version: str
    rag: Literal["ready", "down"]
