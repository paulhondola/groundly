"""A representation's passages as data files, `index/passages.jsonl` and `index/vectors.f32`:
written from an index.db and built back into one. The files come from a stranger, so a build
checks every line, and a refusal never quotes the data or names a file."""

import contextlib
import errno
import json
import shutil
import sqlite3
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from groundly_contracts.rag import (
    MAX_HEADING_PATH,
    RagBuiltFile,
    RagFile,
    RagIndexedFile,
    RagTransferBuild,
    RagTransferBuildRequest,
    RagTransferExport,
    RagTransferExportRequest,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from groundly_rag.chunking import SourceSpan
from groundly_rag.document import InvalidDocument, Locator
from groundly_rag.index_store import IndexStore
from groundly_rag.models.paths import is_link
from groundly_rag.pins import EMBEDDING_DIM, EMBEDDING_MODEL, HF_REVISION
from groundly_rag.presets import Preset
from groundly_rag.spool import DENSE_BLOB_BYTES, deserialize_dense_blob, stage_rows
from groundly_rag.staging import workspace

MAX_PASSAGES = 200_000
MAX_TEXT_CHARS = 100_000
MAX_LINE_BYTES = 4 * 1024 * 1024
_KIND = "classic-rag"
# SQLite's largest INTEGER: anything above it cannot be stored.
_Count = Annotated[int, Field(ge=0, le=2**63 - 1)]
_Page = Annotated[int, Field(ge=1, le=2**63 - 1)]


class TransferRefused(Exception):
    """A folder or data this service will not work with; the message names the cause."""


class _Stopped(Exception):
    """An export was told to stop between two passages."""


_UNKNOWN = "<unknown>"  # stands in for a line's unknown fields


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @model_validator(mode="before")
    @classmethod
    def _known_fields(cls, data: Any) -> Any:
        """All unknown fields become one: pydantic keeps an error for each in memory, and
        reports the known fields' faults first."""
        if isinstance(data, dict) and not data.keys() <= cls.model_fields.keys():
            return {k: v for k, v in data.items() if k in cls.model_fields} | {_UNKNOWN: None}
        return data


class _Locator(_Strict):
    page: _Page | None
    char_start: _Count | None
    char_end: _Count | None


class _Span(_Strict):
    block_order: _Count
    start: _Count
    end: _Count
    locator: _Locator


class _Line(_Strict):
    """One passage. `position` is its 0-based order within its file."""

    source: str
    relative_path: str
    sha256: str
    position: _Count
    page: _Page | None
    heading_path: Annotated[str, Field(max_length=MAX_HEADING_PATH)] | None
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    ranking_text: str
    # Without `fail_fast` each wrong item of a list becomes an error kept in memory.
    source_spans: list[_Span] = Field(fail_fast=True)
    token_count: _Count
    # After `_known_fields` pydantic checks Python values, and a strict tuple refuses a list.
    sparse: list[
        Annotated[
            tuple[_Count, Annotated[float, Field(ge=0, allow_inf_nan=False)]],
            Field(strict=False),
        ]
    ] = Field(fail_fast=True)


@dataclass
class _Group:
    """Where one file's passages are: the byte offset of its first line and that line's index,
    which is also its vector's."""

    offset: int
    first: int
    count: int = 0


def _key(file: RagIndexedFile | _Line) -> tuple[str, str]:
    return file.source, file.relative_path


def transfer_folder(home: Path, raw: str, *, direct: bool = False) -> Path:
    """`raw` as an existing folder under the home's `transfers/`, reached without a link.
    `direct` asks for a folder directly under it, which a staged home is."""
    root = home / "transfers"
    path = Path(raw)
    refused = TransferRefused("not a folder under Groundly's transfers folder")
    if ".." in path.parts or path == root or not path.is_relative_to(root):
        raise refused
    if direct and path.parent != root:
        raise refused
    current = root
    for part in ("", *path.relative_to(root).parts):
        current = current / part
        if is_link(current) or not current.is_dir():
            raise refused
    return path


@contextlib.contextmanager
def named_failures(doing: str) -> Iterator[None]:
    """A file-system or database failure by its kind alone: its own text can hold a path or
    the data."""
    try:
        yield
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise TransferRefused("the disk is full") from None
        kind = errno.errorcode.get(exc.errno or 0, "an I/O error")
        raise TransferRefused(f"could not {doing}: {kind}") from None
    except sqlite3.Error as exc:
        if "database or disk is full" in str(exc):
            raise TransferRefused("the disk is full") from None
        raise TransferRefused(f"could not {doing}: {type(exc).__name__}") from None


def export_passages(
    store: IndexStore,
    folder: Path,
    req: RagTransferExportRequest,
    stop: threading.Event | None = None,
) -> RagTransferExport:
    """Write the listed files' passages under `folder`, from one read of the index. A listed
    file the index holds at another revision, or not at all, is stale: nothing is written.
    Setting `stop` ends it between two passages or inside a query."""
    stop = stop or threading.Event()
    conn = store.conn
    conn.execute("BEGIN")  # sqlite3 opens no transaction for a SELECT by itself
    conn.set_progress_handler(stop.is_set, 1000)  # a true return interrupts the query
    stale: list[RagIndexedFile] = []
    passages, cancelled = 0, False
    try:
        held = {
            (source, path): sha
            for source, path, sha in conn.execute("SELECT source, relative_path, sha256 FROM files")
        }
        stale = [file for file in req.files if held.get(_key(file)) != file.sha256]
        passages = 0 if stale else _write(conn, folder / "index", req.files, stop)
    except (_Stopped, sqlite3.OperationalError):
        if not stop.is_set():
            raise
        stale, cancelled = [], True
    finally:
        conn.set_progress_handler(None, 0)  # before the rollback, which it would interrupt
        conn.rollback()
    return RagTransferExport(
        passages=passages,
        cancelled=cancelled,
        stale=stale,
        model=EMBEDDING_MODEL,
        revision=HF_REVISION,
        dimensions=EMBEDDING_DIM,
        representation=req.representation,
        kind=_KIND,
    )


def _write(
    conn: sqlite3.Connection, index: Path, files: list[RagIndexedFile], stop: threading.Event
) -> int:
    if is_link(index):
        raise TransferRefused("the folder under transfers holds a link")
    index.mkdir(mode=0o700, exist_ok=True)
    total = 0
    # "x" creates the file and follows no link.
    with (
        (index / "passages.jsonl").open("xb") as lines,
        (index / "vectors.f32").open("xb") as blobs,
    ):
        for key, file in {_key(file): file for file in files}.items():
            rows = conn.execute(
                "SELECT id, page, heading_path, text, ranking_text, source_spans, token_count "
                "FROM chunks WHERE source = ? AND relative_path = ? ORDER BY id",
                key,
            )
            for position, (chunk, page, heading, text, ranking, spans, tokens) in enumerate(rows):
                if stop.is_set():
                    raise _Stopped
                (blob,) = conn.execute(
                    "SELECT embedding FROM vectors WHERE chunk_id = ?", (chunk,)
                ).fetchone()
                sparse = conn.execute(
                    "SELECT token_id, weight FROM sparse_terms WHERE chunk_id = ? "
                    "ORDER BY token_id",
                    (chunk,),
                ).fetchall()
                line = {
                    "source": file.source,
                    "relative_path": file.relative_path,
                    "sha256": file.sha256,
                    "position": position,
                    "page": page,
                    "heading_path": heading,
                    "text": text,
                    "ranking_text": ranking,
                    "source_spans": json.loads(spans),
                    "token_count": tokens,
                    "sparse": sparse,
                }
                # A build refuses these, so a bundle must not be written with them.
                if total == MAX_PASSAGES:
                    raise TransferRefused(
                        f"the index holds more than {MAX_PASSAGES} passages, the most a bundle "
                        "carries"
                    )
                if heading is not None and len(heading) > MAX_HEADING_PATH:
                    raise TransferRefused("the index holds a heading too long for a bundle")
                encoded = json.dumps(
                    line,
                    sort_keys=True,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                )
                data = encoded.encode()
                if len(text) > MAX_TEXT_CHARS or len(data) > MAX_LINE_BYTES:
                    raise TransferRefused("the index holds a passage too long for a bundle")
                lines.write(data + b"\n")
                blobs.write(blob)
                total += 1
    return total


def _data(folder: Path, name: str) -> Path:
    path = folder / "index" / name
    if is_link(path.parent) or is_link(path) or not path.is_file():
        raise TransferRefused(f"the bundle has no readable index/{name}")
    return path


def _spans(line: _Line) -> tuple[SourceSpan, ...]:
    spans = []
    for span in line.source_spans:
        if span.end < span.start:
            raise InvalidDocument("source_spans: a span ends before it starts")
        locator = Locator(**span.locator.model_dump())
        spans.append(SourceSpan(span.block_order, span.start, span.end, locator))
    return tuple(spans)


def _parse(raw: bytes, number: int) -> tuple[_Line, tuple[SourceSpan, ...], dict[int, float]]:
    def refuse(cause: str) -> TransferRefused:
        return TransferRefused(f"passage {number} of the bundle {cause}")

    try:
        line = _Line.model_validate_json(raw)
        spans = _spans(line)
    except ValidationError as exc:
        error = exc.errors(include_url=False, include_input=False, include_context=False)[0]
        # A location can be a key of the data's own; only this model's names are repeated.
        field = next((f for f in error["loc"][:1] if f in _Line.model_fields), None)
        cause = f"{field}: {error['msg']}" if field else error["msg"]
        raise refuse(f"is not a valid passage ({cause})") from None
    except InvalidDocument as exc:
        raise refuse(f"is not a valid passage ({exc})") from None
    sparse = dict(line.sparse)
    if len(sparse) != len(line.sparse):
        raise refuse("gives one sparse token twice")
    return line, spans, sparse


def validate(folder: Path, files: list[RagIndexedFile]) -> dict[tuple[str, str], _Group]:
    """Check every passage and vector, holding one of each at a time, and return where each
    file's passages are."""
    listed = {_key(file): file.sha256 for file in files}
    passages, vectors = _data(folder, "passages.jsonl"), _data(folder, "vectors.f32")
    count, rest = divmod(vectors.stat().st_size, DENSE_BLOB_BYTES)
    if count > MAX_PASSAGES:
        raise TransferRefused(f"the bundle holds more than {MAX_PASSAGES} passages")
    if rest:
        raise TransferRefused(f"index/vectors.f32 doesn't hold whole {EMBEDDING_DIM}-value vectors")
    groups: dict[tuple[str, str], _Group] = {}
    current: tuple[str, str] | None = None
    offset = number = 0
    with passages.open("rb") as lines, vectors.open("rb") as blobs:
        while raw := lines.readline(MAX_LINE_BYTES + 2):
            number += 1
            where = f"passage {number} of the bundle"
            if len(raw.removesuffix(b"\n")) > MAX_LINE_BYTES:
                raise TransferRefused(f"{where} is longer than 4 MiB")
            line = _parse(raw, number)[0]
            key = _key(line)
            if key not in listed:
                raise TransferRefused(f"{where} is for a file that isn't in the bundle's file list")
            if line.sha256 != listed[key]:
                raise TransferRefused(f"{where} is from another revision than the file list gives")
            if key != current:
                if key in groups:
                    raise TransferRefused(f"{where} isn't together with the others of its file")
                groups[key] = _Group(offset, number - 1)
                current = key
            if line.position != groups[key].count:
                raise TransferRefused(f"{where} is out of order within its file")
            groups[key].count += 1
            blob = blobs.read(DENSE_BLOB_BYTES)
            if len(blob) < DENSE_BLOB_BYTES:
                raise TransferRefused("index/vectors.f32 has fewer vectors than the passages need")
            try:
                deserialize_dense_blob(blob)
            except ValueError:
                raise TransferRefused(f"{where} has a non-finite vector value") from None
            offset += len(raw)
        if blobs.read(1):
            raise TransferRefused("index/vectors.f32 has more vectors than there are passages")
    return groups


def _rows(folder: Path, group: _Group | None) -> Iterator[tuple]:
    """One file's validated passages, as `stage_rows` takes them."""
    if group is None:
        return
    with (
        _data(folder, "passages.jsonl").open("rb") as lines,
        _data(folder, "vectors.f32").open("rb") as blobs,
    ):
        lines.seek(group.offset)
        blobs.seek(group.first * DENSE_BLOB_BYTES)
        for number in range(group.first + 1, group.first + group.count + 1):
            line, spans, sparse = _parse(lines.readline(MAX_LINE_BYTES + 2), number)
            yield (
                line.page,
                line.heading_path,
                line.text,
                line.ranking_text,
                spans,
                line.token_count,
                blobs.read(DENSE_BLOB_BYTES),
                sparse,
            )


def _check_pin(req: RagTransferBuildRequest) -> None:
    if req.kind != _KIND:
        raise TransferRefused(f"built as a {req.kind} index; this Groundly builds only {_KIND}")
    if req.model != EMBEDDING_MODEL:
        raise TransferRefused(f"built with {req.model}; this Groundly uses {EMBEDDING_MODEL}")
    if req.revision != HF_REVISION:
        name = req.model.rsplit("/", 1)[-1]
        raise TransferRefused(
            f"built with {name} at revision {req.revision}; this Groundly uses revision "
            f"{HF_REVISION}"
        )
    if req.dimensions != EMBEDDING_DIM:
        raise TransferRefused(
            f"built with {req.dimensions}-value vectors; this Groundly uses {EMBEDDING_DIM}"
        )


def _create_folder(index: Path) -> Path:
    """The representation's folder, new, one level at a time below the staged home: a home
    that has been removed is never brought back."""
    folder = index.parent
    try:
        for parent in reversed(folder.parents[:3]):
            parent.mkdir(exist_ok=True)
        folder.mkdir()
    except FileExistsError:
        raise TransferRefused("the staged subject already has an index") from None
    return folder


def build_index(
    index: Path,
    folder: Path,
    staging: Path,
    req: RagTransferBuildRequest,
    stop: threading.Event,
    preset: Preset,
) -> RagTransferBuild:
    """Build `index` from the data under `folder`, one file at a time through the writer
    indexing uses, so every handle is computed here. A cancel or a failure leaves no index."""
    _check_pin(req)
    built = False
    with named_failures("build the index"):
        representation = _create_folder(index)
        try:
            groups = validate(folder, req.files)
            with (
                contextlib.closing(IndexStore(index, built_with=preset.built_with)) as store,
                workspace(staging) as work,
            ):
                spool = work / "passages.db"
                for file in req.files:
                    if stop.is_set():
                        return RagTransferBuild(title=preset.title, cancelled=True, files=[])
                    stage_rows(_rows(folder, groups.get(_key(file))), spool)
                    store.replace_staged(
                        RagFile(
                            source=file.source,
                            path=str(folder / "index" / "passages.jsonl"),
                            relative_path=file.relative_path,
                            sha256=file.sha256,
                        ),
                        spool,
                    )
                    spool.unlink()
            built = True
        finally:
            if not built:
                shutil.rmtree(representation, ignore_errors=True)
    return RagTransferBuild(
        title=preset.title,
        cancelled=False,
        files=[
            RagBuiltFile(
                source=file.source,
                relative_path=file.relative_path,
                chunks=groups[_key(file)].count if _key(file) in groups else 0,
            )
            for file in req.files
        ],
    )
