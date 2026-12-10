"""Core ↔ RAG service DTOs. Core validates every reply against these before using it."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RagFile(_Strict):
    source: str
    path: str
    relative_path: str


class RagIndexRequest(_Strict):
    subject: str
    representation: str = "default"
    operation: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")
    files: list[RagFile]


class RagFileOutcome(_Strict):
    source: str
    relative_path: str
    status: Literal["indexed", "failed", "skipped"]
    pages: int | None
    chunks: int
    error: str | None


class RagIndexDone(_Strict):
    """The last line of an /index stream. `cancelled` is true only when files were left
    unprocessed; a stream without this line did not finish."""

    done: Literal[True]
    cancelled: bool


RagIndexEvent = RagFileOutcome | RagIndexDone
RAG_INDEX_EVENT: TypeAdapter[RagIndexEvent] = TypeAdapter(RagIndexEvent)


class RagCancelResponse(_Strict):
    found: bool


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
