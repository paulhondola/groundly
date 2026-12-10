"""Core ↔ RAG service DTOs. Core validates every reply against these before using it."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RagFile(_Strict):
    source: str
    path: str
    relative_path: str


class RagIndexRequest(_Strict):
    subject: str
    representation: str = "default"
    files: list[RagFile]


class RagFileOutcome(_Strict):
    source: str
    relative_path: str
    status: Literal["indexed", "failed", "skipped"]
    pages: int | None
    chunks: int
    error: str | None


class RagIndexResponse(_Strict):
    files: list[RagFileOutcome]


class RagSearchRequest(_Strict):
    subject: str
    representation: str = "default"
    query: str
    k: int = Field(8, ge=1, le=50)


class RagHit(_Strict):
    source: str
    relative_path: str
    page: int | None
    heading_path: str | None
    text: str
    score: float


class RagSearchResponse(_Strict):
    hits: list[RagHit]


class RagDropResponse(_Strict):
    subject: str
    removed: bool
