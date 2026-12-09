"""Core's public HTTP DTOs: what the CLI, the page and the relay exchange with Core."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IndexBody(_Strict):
    path: str


class FileOutcome(_Strict):
    relative_path: str
    status: Literal["indexed", "failed", "skipped"]
    pages: int | None
    chunks: int
    error: str | None


class IndexResult(_Strict):
    subject: str
    files: list[FileOutcome]


class SearchHit(_Strict):
    uri: str
    relative_path: str
    page: int | None
    heading_path: str | None
    text: str
    score: float


class SearchResult(_Strict):
    subject: str
    query: str
    hits: list[SearchHit]


class Status(_Strict):
    version: str
    rag: Literal["ready", "down"]
