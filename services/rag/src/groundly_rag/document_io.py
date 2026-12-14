"""Bounded, streaming Zstandard JSON-Lines codec for intermediate documents."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from typing import Any, BinaryIO, NoReturn

import zstandard as zstd

from groundly_rag.document import (
    DOCUMENT_SCHEMA_VERSION,
    Block,
    DocumentKey,
    InvalidDocument,
    Locator,
    Page,
    SplitBoundary,
    canonical_json_bytes,
    is_strict_int,
)

STREAM_VERSION = DOCUMENT_SCHEMA_VERSION
MAX_COMPRESSED_BYTES = 200 * 1024 * 1024
MAX_DECOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_RECORD_BYTES = 16 * 1024 * 1024
MAX_WINDOW_BYTES = 16 * 1024 * 1024
MAX_JSON_DEPTH = 32
MAX_STREAM_PAGES = 10_000

_WRITER_WINDOW_LOG = 22  # 4 MiB, safely within the 16 MiB decoder window limit
_IO_CHUNK_BYTES = 64 * 1024

_HEADER_KEYS = frozenset({"version", "type", "key", "key_digest"})
_PAGE_KEYS = frozenset({"type", "ordinal", "physical_page", "blocks"})
_FOOTER_KEYS = frozenset({"version", "type", "page_count", "payload_sha256"})
_KEY_FIELDS = frozenset(
    {
        "source",
        "relative_path",
        "source_sha256",
        "adapter",
        "adapter_version",
        "model_revisions",
        "format",
        "settings",
        "schema",
    }
)
_BLOCK_FIELDS = frozenset(
    {"kind", "text", "heading_path", "order", "locator", "split_boundaries"}
)
_LOCATOR_FIELDS = frozenset({"page", "char_start", "char_end"})
_SPLIT_BOUNDARY_FIELDS = frozenset({"kind", "start", "end"})


class _BoundedReader:
    """Wrap a BinaryIO stream to enforce a strict compressed-input byte limit."""

    def __init__(self, src: BinaryIO, max_bytes: int) -> None:
        self._src = src
        self._max_bytes = max_bytes
        self._read_bytes = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def read(self, size: int = -1) -> bytes:
        to_read = _IO_CHUNK_BYTES if size is None or size < 0 else min(size, _IO_CHUNK_BYTES)
        chunk = self._src.read(to_read)
        if not chunk:
            return b""
        self._read_bytes += len(chunk)
        if self._read_bytes > self._max_bytes:
            raise InvalidDocument(
                f"compressed document exceeds {self._max_bytes} byte limit"
            )
        return chunk


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise InvalidDocument(f"duplicate JSON field: {key!r}")
        obj[key] = value
    return obj


def _reject_nonfinite(token: str) -> NoReturn:
    raise InvalidDocument(f"non-finite JSON constant not allowed: {token!r}")


def _check_json_depth(text: str, max_depth: int) -> None:
    depth = 0
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{" or ch == "[":
            depth += 1
            if depth > max_depth:
                raise InvalidDocument(f"JSON nesting depth exceeds {max_depth}")
        elif ch == "}" or ch == "]":
            depth -= 1


def _parse_json_line(raw_line: bytes) -> dict[str, Any]:
    if not raw_line.endswith(b"\n"):
        raise InvalidDocument("document record missing newline terminator")
    try:
        text = raw_line[:-1].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InvalidDocument(f"document record is not valid UTF-8: {exc}") from exc
    _check_json_depth(text, MAX_JSON_DEPTH)
    try:
        parsed = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_nonfinite,
        )
    except InvalidDocument:
        raise
    except (json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise InvalidDocument(f"malformed JSON record: {exc}") from exc
    if not isinstance(parsed, dict):
        raise InvalidDocument("document record must be a JSON object")
    return parsed


def _serialize_page(page: Page) -> bytes:
    payload = {
        "type": "page",
        "ordinal": page.ordinal,
        "physical_page": page.physical_page,
        "blocks": [
            {
                "kind": block.kind,
                "text": block.text,
                "heading_path": list(block.heading_path),
                "order": block.order,
                "locator": {
                    "page": block.locator.page,
                    "char_start": block.locator.char_start,
                    "char_end": block.locator.char_end,
                },
                "split_boundaries": [
                    {"kind": sb.kind, "start": sb.start, "end": sb.end}
                    for sb in block.split_boundaries
                ],
            }
            for block in page.blocks
        ],
    }
    return canonical_json_bytes(payload) + b"\n"


def _parse_key(raw: object) -> DocumentKey:
    if not isinstance(raw, dict) or set(raw) != _KEY_FIELDS:
        raise InvalidDocument("header key has invalid fields")
    return DocumentKey(
        source=raw["source"],
        relative_path=raw["relative_path"],
        source_sha256=raw["source_sha256"],
        adapter=raw["adapter"],
        adapter_version=raw["adapter_version"],
        model_revisions=raw["model_revisions"],
        format=raw["format"],
        settings=raw["settings"],
        schema=raw["schema"],
    )


def _parse_locator(raw: object) -> Locator:
    if not isinstance(raw, dict) or set(raw) != _LOCATOR_FIELDS:
        raise InvalidDocument("block locator has invalid fields")
    return Locator(
        page=raw["page"],
        char_start=raw["char_start"],
        char_end=raw["char_end"],
    )


def _parse_split_boundary(raw: object) -> SplitBoundary:
    if not isinstance(raw, dict) or set(raw) != _SPLIT_BOUNDARY_FIELDS:
        raise InvalidDocument("split_boundary has invalid fields")
    return SplitBoundary(kind=raw["kind"], start=raw["start"], end=raw["end"])


def _parse_block(raw: object) -> Block:
    if not isinstance(raw, dict) or set(raw) != _BLOCK_FIELDS:
        raise InvalidDocument("block has invalid fields")
    raw_splits = raw["split_boundaries"]
    if not isinstance(raw_splits, list):
        raise InvalidDocument("block.split_boundaries must be a list")
    return Block(
        kind=raw["kind"],
        text=raw["text"],
        heading_path=raw["heading_path"],
        order=raw["order"],
        locator=_parse_locator(raw["locator"]),
        split_boundaries=tuple(_parse_split_boundary(item) for item in raw_splits),
    )


def _parse_page(raw: dict[str, Any]) -> Page:
    if set(raw) != _PAGE_KEYS or raw["type"] != "page":
        raise InvalidDocument("page record has invalid fields")
    raw_blocks = raw["blocks"]
    if not isinstance(raw_blocks, list):
        raise InvalidDocument("page.blocks must be a list")
    return Page(
        ordinal=raw["ordinal"],
        physical_page=raw["physical_page"],
        blocks=tuple(_parse_block(item) for item in raw_blocks),
    )


def write_document(out: BinaryIO, key: DocumentKey, pages: Iterable[Page]) -> None:
    """Write a versioned, Zstandard-compressed JSON-Lines document stream to out."""
    if key.schema != STREAM_VERSION:
        raise InvalidDocument(f"unsupported document schema version: {key.schema}")

    params = zstd.ZstdCompressionParameters.from_level(3, window_log=_WRITER_WINDOW_LOG)
    cctx = zstd.ZstdCompressor(compression_params=params)
    payload_hash = hashlib.sha256()
    total_uncompressed = 0
    page_count = 0
    prev_physical: int | None = None
    saw_paginated: bool | None = None

    def _emit(line: bytes, *, update_hash: bool = True) -> None:
        nonlocal total_uncompressed
        if len(line) > MAX_RECORD_BYTES:
            raise InvalidDocument(f"document record exceeds {MAX_RECORD_BYTES} byte limit")
        total_uncompressed += len(line)
        if total_uncompressed > MAX_DECOMPRESSED_BYTES:
            raise InvalidDocument(
                f"uncompressed document exceeds {MAX_DECOMPRESSED_BYTES} byte limit"
            )
        if update_hash:
            payload_hash.update(line)
        writer.write(line)

    with cctx.stream_writer(out, closefd=False) as writer:
        header_line = (
            canonical_json_bytes(
                {
                    "version": STREAM_VERSION,
                    "type": "header",
                    "key": key.to_dict(),
                    "key_digest": key.digest(),
                }
            )
            + b"\n"
        )
        _emit(header_line)

        for page in pages:
            if page.ordinal != page_count:
                raise InvalidDocument(
                    f"page ordinal {page.ordinal} out of order (expected {page_count})"
                )
            is_paginated = page.physical_page is not None
            if saw_paginated is None:
                saw_paginated = is_paginated
            elif saw_paginated != is_paginated:
                raise InvalidDocument("cannot mix paginated and unpaginated pages in one stream")
            if page.physical_page is not None:
                if prev_physical is not None and page.physical_page < prev_physical:
                    raise InvalidDocument("physical_page must be non-decreasing across pages")
                prev_physical = page.physical_page
            _emit(_serialize_page(page))
            page_count += 1

        footer_line = (
            canonical_json_bytes(
                {
                    "version": STREAM_VERSION,
                    "type": "footer",
                    "page_count": page_count,
                    "payload_sha256": payload_hash.hexdigest(),
                }
            )
            + b"\n"
        )
        _emit(footer_line, update_hash=False)


def _iter_decompressed_lines(reader: Any) -> Iterator[bytes]:
    """Yield newline-terminated uncompressed lines while bounding total and per-record size."""
    buf = bytearray()
    total_decompressed = 0

    while True:
        try:
            chunk = reader.read(_IO_CHUNK_BYTES)
        except zstd.ZstdError as exc:
            raise InvalidDocument(f"invalid compressed document stream: {exc}") from exc
        if not chunk:
            break
        total_decompressed += len(chunk)
        if total_decompressed > MAX_DECOMPRESSED_BYTES:
            raise InvalidDocument(
                f"decompressed document exceeds {MAX_DECOMPRESSED_BYTES} byte limit"
            )
        buf.extend(chunk)

        start = 0
        while True:
            nl = buf.find(b"\n", start)
            if nl == -1:
                if start > 0:
                    del buf[:start]
                if len(buf) > MAX_RECORD_BYTES:
                    raise InvalidDocument(
                        f"document record exceeds {MAX_RECORD_BYTES} byte limit"
                    )
                break
            line_len = nl - start + 1
            if line_len > MAX_RECORD_BYTES:
                raise InvalidDocument(
                    f"document record exceeds {MAX_RECORD_BYTES} byte limit"
                )
            yield bytes(buf[start : nl + 1])
            start = nl + 1

    if buf:
        raise InvalidDocument("truncated record at end of document stream")


def read_document_key(src: BinaryIO) -> DocumentKey:
    """Validate and return only the DocumentKey from the header of a compressed document stream."""
    bounded_src = _BoundedReader(src, MAX_COMPRESSED_BYTES)
    dctx = zstd.ZstdDecompressor(max_window_size=MAX_WINDOW_BYTES)
    try:
        with dctx.stream_reader(
            bounded_src,
            read_size=_IO_CHUNK_BYTES,
            read_across_frames=True,
            closefd=False,
        ) as reader:
            lines = _iter_decompressed_lines(reader)
            header_raw = next(lines, None)
            if header_raw is None:
                raise InvalidDocument("empty document stream: missing header")
            header = _parse_json_line(header_raw)
            if set(header) != _HEADER_KEYS or header["type"] != "header":
                raise InvalidDocument("invalid document header")
            if not is_strict_int(header["version"]) or header["version"] != STREAM_VERSION:
                raise InvalidDocument(f"unsupported stream version: {header['version']!r}")
            parsed_key = _parse_key(header["key"])
            if header["key_digest"] != parsed_key.digest():
                raise InvalidDocument("document header key_digest mismatch")
            return parsed_key
    except zstd.ZstdError as exc:
        raise InvalidDocument(f"corrupt zstd stream: {exc}") from exc


def read_document(
    src: BinaryIO,
    expected: DocumentKey,
    *,
    max_pages: int = MAX_STREAM_PAGES,
) -> Iterator[Page]:
    """Stream, validate and yield Pages from a compressed document stream."""
    if expected.schema != STREAM_VERSION:
        raise InvalidDocument(f"unsupported expected schema version: {expected.schema}")

    bounded_src = _BoundedReader(src, MAX_COMPRESSED_BYTES)
    dctx = zstd.ZstdDecompressor(max_window_size=MAX_WINDOW_BYTES)

    try:
        with dctx.stream_reader(
            bounded_src,
            read_size=_IO_CHUNK_BYTES,
            read_across_frames=True,
            closefd=False,
        ) as reader:
            lines = _iter_decompressed_lines(reader)

            header_raw = next(lines, None)
            if header_raw is None:
                raise InvalidDocument("empty document stream: missing header")
            header = _parse_json_line(header_raw)
            if set(header) != _HEADER_KEYS or header["type"] != "header":
                raise InvalidDocument("invalid document header")
            if not is_strict_int(header["version"]) or header["version"] != STREAM_VERSION:
                raise InvalidDocument(f"unsupported stream version: {header['version']!r}")
            parsed_key = _parse_key(header["key"])
            if parsed_key != expected or header["key_digest"] != expected.digest():
                raise InvalidDocument("document header key does not match expected identity")

            payload_hash = hashlib.sha256(header_raw)
            page_count = 0
            prev_physical: int | None = None
            saw_paginated: bool | None = None
            saw_footer = False

            for raw_line in lines:
                record = _parse_json_line(raw_line)
                rec_type = record.get("type")
                if rec_type == "footer":
                    if set(record) != _FOOTER_KEYS:
                        raise InvalidDocument("invalid document footer fields")
                    if (
                        not is_strict_int(record["version"])
                        or record["version"] != STREAM_VERSION
                    ):
                        raise InvalidDocument(
                            f"unsupported footer version: {record['version']!r}"
                        )
                    if not is_strict_int(record["page_count"]) or record["page_count"] != page_count:
                        raise InvalidDocument("document footer page_count mismatch")
                    if record["payload_sha256"] != payload_hash.hexdigest():
                        raise InvalidDocument("document footer payload_sha256 mismatch")
                    if next(lines, None) is not None:
                        raise InvalidDocument("trailing data after document footer")
                    saw_footer = True
                    break

                if rec_type == "page":
                    if page_count >= max_pages:
                        raise InvalidDocument(f"document exceeds max_pages limit ({max_pages})")
                    page = _parse_page(record)
                    if page.ordinal != page_count:
                        raise InvalidDocument(
                            f"page ordinal {page.ordinal} out of order (expected {page_count})"
                        )
                    is_paginated = page.physical_page is not None
                    if saw_paginated is None:
                        saw_paginated = is_paginated
                    elif saw_paginated != is_paginated:
                        raise InvalidDocument(
                            "cannot mix paginated and unpaginated pages in one stream"
                        )
                    if page.physical_page is not None:
                        if prev_physical is not None and page.physical_page < prev_physical:
                            raise InvalidDocument(
                                "physical_page must be non-decreasing across pages"
                            )
                        prev_physical = page.physical_page
                    payload_hash.update(raw_line)
                    page_count += 1
                    yield page
                else:
                    raise InvalidDocument(f"unexpected document record type: {rec_type!r}")

            if not saw_footer:
                raise InvalidDocument("document stream ended without footer")
    except zstd.ZstdError as exc:
        raise InvalidDocument(f"invalid compressed document stream: {exc}") from exc
