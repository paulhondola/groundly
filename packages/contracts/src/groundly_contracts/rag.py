"""Core ↔ RAG service DTOs. Core validates every reply against these before using it."""

from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter

# A content revision: the sha256 of the file's bytes, lowercase hex.
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


def _relative(value: str) -> str:
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts:
        raise ValueError(f"not a relative path inside its source: {value!r}")
    return value


RelativePath = Annotated[str, AfterValidator(_relative)]
SourceName = Annotated[str, Field(min_length=1)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RagFile(_Strict):
    """`sha256` is the revision Core scanned; the service indexes the file only while its bytes
    still have that digest."""

    source: str
    path: str
    relative_path: str
    sha256: Sha256


class RagIndexRequest(_Strict):
    subject: str
    representation: str = "default"
    operation: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")
    files: list[RagFile]


class RagFileOutcome(_Strict):
    """`sha256` is the revision the index now holds chunks of for an indexed file: the one sent.
    None for a file that was not indexed."""

    source: str
    relative_path: str
    status: Literal["indexed", "failed", "skipped"]
    pages: int | None
    chunks: int
    error: str | None
    sha256: Sha256 | None = None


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
    explain: bool = False
    rerank: bool = True


class RagHitExplain(_Strict):
    """Per-hit ranking breakdown from the RAG service."""

    channels: dict[str, int | None]
    fused_score: float = Field(allow_inf_nan=False)
    fused_rank: int = Field(ge=1)
    rerank_score: float | None = Field(default=None, allow_inf_nan=False)


class RagHit(_Strict):
    """A passage and the revision of the file it was extracted from."""

    source: SourceName
    relative_path: RelativePath
    sha256: Sha256
    page: int | None = Field(ge=1)
    heading_path: str | None
    text: str = Field(min_length=1)
    score: float = Field(allow_inf_nan=False)
    explain: RagHitExplain | None = None


class RagSearchResponse(_Strict):
    hits: list[RagHit]


class RagPageRequest(_Strict):
    subject: str
    representation: str = "default"
    source: SourceName
    relative_path: RelativePath
    page: int | None = Field(None, ge=1)


class RagChunk(_Strict):
    """A chunk of indexed text and the revision of the file it was extracted from."""

    page: int | None = Field(ge=1)
    heading_path: str | None
    text: str = Field(min_length=1)
    sha256: Sha256


class RagPageResponse(_Strict):
    chunks: list[RagChunk]


class RagIndexedRequest(_Strict):
    subject: str
    representation: str = "default"


class RagIndexedFile(_Strict):
    source: SourceName
    relative_path: RelativePath
    sha256: Sha256


class RagIndexedResponse(_Strict):
    """Every file the representation holds, with the revision its chunks come from. Empty when
    the representation has no usable index: missing, or built by an incompatible schema or
    embedding model."""

    files: list[RagIndexedFile]


class RagDropResponse(_Strict):
    subject: str
    removed: bool
