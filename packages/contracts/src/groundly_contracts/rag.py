"""Core ↔ RAG service DTOs. Core validates every reply against these before using it."""

from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    model_validator,
)

from groundly_contracts.api import CacheStats, CacheWarning, FusedPlace, SearchSettings

# A content revision: the sha256 of the file's bytes, lowercase hex.
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
# Names one indexed passage of one revision; public as the id a question cites.
HANDLE_PATTERN: str = r"^[0-9a-f]{16}$"
Handle = Annotated[str, Field(pattern=HANDLE_PATTERN)]
# The longest heading path a bundle carries, in characters.
MAX_HEADING_PATH = 1000


def _relative(value: str) -> str:
    if "\x00" in value or any(part in ("", ".", "..") for part in value.split("/")):
        raise ValueError(f"not a relative path inside its source: {value!r}")
    return value


RelativePath = Annotated[str, AfterValidator(_relative)]
SourceName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")]
SubjectName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")]


# The index a new course gets; the only name Core knows.
DEFAULT_INDEX = "default"
# A preset's name, which is its index's folder.
IndexName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$", max_length=64)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RagFile(_Strict):
    """`sha256` is the revision Core scanned; the service indexes the file only while its bytes
    still have that digest."""

    source: SourceName
    path: str
    relative_path: RelativePath
    sha256: Sha256


class RagIndexRequest(_Strict):
    subject: str
    representation: IndexName
    operation: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")
    files: list[RagFile]


class RagFileOutcome(_Strict):
    """`sha256` is the revision the index now holds chunks of for an indexed file: the one sent.
    None for a file that was not indexed."""

    source: SourceName
    relative_path: RelativePath
    status: Literal["indexed", "failed", "skipped"]
    pages: int | None = Field(ge=1)
    chunks: int = Field(ge=0)
    error: str | None
    sha256: Sha256 | None = None
    cache: CacheStats = Field(default_factory=CacheStats)
    cache_warnings: list[CacheWarning] = Field(default_factory=list)


class RagIndexDone(_Strict):
    """The last line of an /index stream. `cancelled` is true only when files were left
    unprocessed; a stream without this line did not finish."""

    done: Literal[True]
    cancelled: bool


RagIndexEvent = RagFileOutcome | RagIndexDone
RAG_INDEX_EVENT: TypeAdapter[RagIndexEvent] = TypeAdapter(RagIndexEvent)


class RagCancelResponse(_Strict):
    found: bool


class RelativeFile(_Strict):
    source: SourceName
    relative_path: RelativePath


class RagSearchRequest(_Strict):
    subject: str
    representation: IndexName
    query: str
    k: int = Field(8, ge=1, le=50)
    explain: bool = False
    rerank: bool = True
    profile: str | None = None  # without a name the service uses its default
    leave_out: list[RelativeFile] = Field(default_factory=list)


class RagHitExplain(_Strict):
    """Per-hit ranking breakdown from the RAG service."""

    channels: dict[str, Annotated[int, Field(ge=1)] | None] = Field(min_length=1)
    fused_score: float = Field(allow_inf_nan=False)
    fused_rank: int = Field(ge=1)
    other_methods: dict[str, FusedPlace]
    rerank_score: float | None = Field(default=None, allow_inf_nan=False)


class RagHit(_Strict):
    """A passage and the revision of the file it was extracted from."""

    source: SourceName
    relative_path: RelativePath
    sha256: Sha256
    page: int | None = Field(ge=1)
    heading_path: str | None
    text: str = Field(min_length=1)
    handle: Handle
    score: float = Field(allow_inf_nan=False)
    explain: RagHitExplain | None = None


class RagSearchResponse(_Strict):
    hits: list[RagHit]
    settings: SearchSettings


class RagBatchSearchRequest(_Strict):
    subject: str
    representation: IndexName
    queries: list[Annotated[str, Field(min_length=1)]] = Field(min_length=1, max_length=150)
    k: int = Field(ge=1, le=50)
    # The caller's search settings: none has a default, so RAG never chooses one for a gate.
    channels: list[str] = Field(min_length=1)
    depth: int = Field(ge=1)
    fusion: str
    rerank: bool
    leave_out: list[RelativeFile] = Field(default_factory=list)


class RagBatchSearchResponse(_Strict):
    """One list of hits per query, in the order of the queries."""

    results: list[list[RagHit]]


class RagPageRequest(_Strict):
    subject: str
    representation: IndexName
    source: SourceName
    relative_path: RelativePath
    page: int | None = Field(None, ge=1)


class RagChunk(_Strict):
    """A chunk of indexed text and the revision of the file it was extracted from."""

    page: int | None = Field(ge=1)
    heading_path: str | None
    text: str = Field(min_length=1)
    sha256: Sha256
    handle: Handle


class RagPageResponse(_Strict):
    chunks: list[RagChunk]


class RagHeadingsRequest(_Strict):
    """`prefix` names a folder or file in the source; None means all of the source."""

    subject: str
    representation: IndexName
    source: SourceName
    prefix: RelativePath | None = None


class RagHeading(_Strict):
    page: int | None = Field(ge=1)
    heading_path: str


class RagFileHeadings(_Strict):
    """One file's distinct page headings in order, and the revision they come from."""

    relative_path: RelativePath
    sha256: Sha256
    headings: list[RagHeading]


class RagHeadingsResponse(_Strict):
    files: list[RagFileHeadings]


class RagPassagesRequest(_Strict):
    subject: str
    representation: IndexName
    handles: list[Handle] = Field(min_length=1, max_length=250)


class RagPassage(_Strict):
    """A passage named by its handle, with the revision of the file it comes from."""

    handle: Handle
    source: SourceName
    relative_path: RelativePath
    sha256: Sha256
    page: int | None = Field(ge=1)
    heading_path: str | None
    text: str = Field(min_length=1)


class RagPassagesResponse(_Strict):
    """Only the passages the index holds; a handle it does not know is left out."""

    passages: list[RagPassage]


class RagIndexedRequest(_Strict):
    subject: str
    representation: IndexName


class RagIndexedFile(_Strict):
    source: SourceName
    relative_path: RelativePath
    sha256: Sha256


class RagCitation(_Strict):
    """`current` is whether only `page` may hold the text: the citation is current there, or was
    taken from the revision asked about."""

    text: str = Field(min_length=1)
    page: int | None = Field(ge=1)
    current: bool


class RagCitationsRequest(_Strict):
    """`home` is a staged home, directly under `transfers/`; None is the course's own."""

    home: str | None = None
    subject: str
    representation: IndexName
    file: RagIndexedFile
    citations: list[RagCitation] = Field(max_length=500)


class RagCitationPlace(_Strict):
    """`passage` is None when no single passage holds the text where it was found."""

    page: int | None = Field(ge=1)
    passage: RagPassage | None


class RagCitationsResponse(_Strict):
    """In the request's order; None where the text isn't in that revision."""

    places: list[RagCitationPlace | None]


class RagTransferExportRequest(_Strict):
    """`folder` is under the home's `transfers/`. Only the passages of `files` are written.

    With an `operation` the export can be cancelled by it, and gives way: other work on the
    course stops it instead of being refused."""

    subject: str
    representation: IndexName
    folder: str
    files: list[RagIndexedFile]
    operation: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{8,64}$")


class RagTransferExport(_Strict):
    """`stale` lists the files the index doesn't hold at that revision; with any, nothing was
    written. A cancelled export gives no passages."""

    passages: int = Field(ge=0)
    cancelled: bool = False
    stale: list[RagIndexedFile]
    model: str
    revision: str
    dimensions: int
    representation: str
    kind: str


class RagBuiltFile(_Strict):
    source: SourceName
    relative_path: RelativePath
    chunks: int = Field(ge=0)


class RagTransferBuildRequest(_Strict):
    """`home` is a staged home, directly under `transfers/`; `folder` holds the data files;
    `files` is the bundle's file list; the rest is the pin its vectors were built with."""

    operation: str = Field(pattern=r"^[A-Za-z0-9-]{8,64}$")
    home: str
    subject: str
    representation: IndexName
    folder: str
    files: list[RagIndexedFile]
    model: str
    revision: str
    dimensions: int
    kind: str


class RagTransferBuild(_Strict):
    """`files` follows the request's order; a cancelled build has none. `title` is the
    preset's."""

    title: str
    cancelled: bool
    files: list[RagBuiltFile]


class RagCachePruneRequest(_Strict):
    subject: str
    current: list[RagIndexedFile]
    removed: list[RelativeFile]


class RagCachePruneResponse(_Strict):
    warnings: list[CacheWarning] = Field(default_factory=list)


class RagCacheUsage(_Strict):
    subject: SubjectName
    entries: int = Field(ge=0)
    bytes: int = Field(ge=0)


class RagCacheListRequest(_Strict):
    subjects: list[SubjectName]


class RagCacheListResponse(_Strict):
    items: list[RagCacheUsage]


class RagCacheClearRequest(_Strict):
    subjects: list[SubjectName]


class RagCacheClearResponse(_Strict):
    cleared: list[RagCacheUsage]
    failures: dict[SubjectName, str]


class RagIndexedResponse(_Strict):
    """Every file the representation holds, with the revision its chunks come from. Empty when
    the representation has no usable index: missing, or built by an incompatible schema or
    embedding model, or with other settings than its preset now has. `title` is the preset's."""

    title: str
    files: list[RagIndexedFile]


class RagPreset(_Strict):
    name: IndexName
    title: str


class RagPresetList(_Strict):
    """The presets this service offers."""

    items: list[RagPreset]


class RagDropResponse(_Strict):
    subject: str
    removed: bool


class RagIndexDropResponse(_Strict):
    subject: str
    representation: str


class WorkerHealth(_Strict):
    """Every worker's /health reply."""

    working: list[str]
    loaded: list[str]


class RagInstallRequest(_Strict):
    purpose: Literal["all", "index", "model"]
    # The optional model asked for by name: given for the purpose "model" and no other.
    model: str | None = Field(None, exclude_if=lambda name: name is None)

    @model_validator(mode="after")
    def _a_name_for_a_named_model(self) -> "RagInstallRequest":
        if (self.model is None) == (self.purpose == "model"):
            raise ValueError('`model` is given exactly when the purpose is "model"')
        return self


class RagUninstallResponse(_Strict):
    freed: int
    working: list[str]
