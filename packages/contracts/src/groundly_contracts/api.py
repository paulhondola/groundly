"""Core's public HTTP DTOs: what the CLI, the page and the relay exchange with Core."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints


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


class SourceInfo(_Strict):
    name: str
    available: bool


class SubjectInfo(_Strict):
    name: str
    title: str | None
    materials: int
    sources: list[SourceInfo]


class BrokenSubject(_Strict):
    """A subject whose manifest.json or sources.toml cannot be read; `error` names the fault."""

    name: str
    error: str


class SubjectList(_Strict):
    subjects: list[SubjectInfo]
    broken: list[BrokenSubject]


class TitleBody(_Strict):
    """A subject's title is a label shown beside its name, never accepted in its place."""

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Empty(_Strict):
    """The JSON body of a write route that takes no parameters."""


class Removed(_Strict):
    subject: str


class OutlineNode(_Strict):
    name: str
    kind: Literal["source", "folder", "file"]
    available: bool
    pages: int | None = None
    status: str | None = None
    children: list["OutlineNode"] = []


class SubjectOutline(_Strict):
    subject: str
    title: str | None
    sources: list[OutlineNode]
