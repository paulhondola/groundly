"""Tests for the versioned, compressed intermediate document stream."""

from __future__ import annotations

import hashlib
import io
import json
from typing import Any

import pytest
from groundly_rag.document import (
    DOCUMENT_SCHEMA_VERSION,
    Block,
    DocumentKey,
    InvalidDocument,
    Locator,
    Page,
    SplitBoundary,
)
from groundly_rag.document_io import (
    MAX_COMPRESSED_BYTES,
    MAX_DECOMPRESSED_BYTES,
    MAX_JSON_DEPTH,
    MAX_RECORD_BYTES,
    MAX_WINDOW_BYTES,
    _check_json_depth,
    read_document,
    write_document,
)


class _NonSeekableReader:
    """Wrap bytes as a non-seekable BinaryIO with bounded read()."""

    def __init__(self, data: bytes, *, chunk_limit: int = 4096) -> None:
        self._buf = io.BytesIO(data)
        self._chunk_limit = chunk_limit

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def seek(self, offset: int, whence: int = 0) -> int:
        raise OSError("stream is not seekable")

    def tell(self) -> int:
        raise OSError("stream is not seekable")

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            size = self._chunk_limit
        else:
            size = min(size, self._chunk_limit)
        return self._buf.read(size)


def _sample_key(**overrides: Any) -> DocumentKey:
    defaults: dict[str, Any] = {
        "source": "lectures",
        "relative_path": "week1/intro.pdf",
        "source_sha256": "a" * 64,
        "adapter": "docling",
        "adapter_version": "2.115.0",
        "model_revisions": {
            "docling-layout": "8f39ad3c",
            "docling-models": "fc0f2d45",
        },
        "format": "pdf",
        "settings": {
            "ocr_lang": "eng",
            "max_pages": 2000,
            "max_image_pixels": 100_000_000,
        },
        "schema": DOCUMENT_SCHEMA_VERSION,
    }
    defaults.update(overrides)
    return DocumentKey(**defaults)


def _encode_raw_lines(lines: list[bytes], *, window_log: int = 22) -> bytes:
    import zstandard as zstd

    params = zstd.ZstdCompressionParameters.from_level(3, window_log=window_log)
    cctx = zstd.ZstdCompressor(compression_params=params)
    return cctx.compress(b"".join(lines))


def _canonical_line(obj: dict[str, Any]) -> bytes:
    return (
        json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=False)
        + "\n"
    ).encode("utf-8")


def _build_valid_lines(key: DocumentKey, pages: list[Page]) -> list[bytes]:
    lines: list[bytes] = [
        _canonical_line(
            {
                "version": 1,
                "type": "header",
                "key": key.to_dict(),
                "key_digest": key.digest(),
            }
        )
    ]
    for page in pages:
        lines.append(
            _canonical_line(
                {
                    "type": "page",
                    "ordinal": page.ordinal,
                    "physical_page": page.physical_page,
                    "blocks": [
                        {
                            "kind": b.kind,
                            "text": b.text,
                            "heading_path": list(b.heading_path),
                            "order": b.order,
                            "locator": {
                                "page": b.locator.page,
                                "char_start": b.locator.char_start,
                                "char_end": b.locator.char_end,
                            },
                            "split_boundaries": [
                                {"kind": sb.kind, "start": sb.start, "end": sb.end}
                                for sb in b.split_boundaries
                            ],
                        }
                        for b in page.blocks
                    ],
                }
            )
        )
    payload_sha = hashlib.sha256(b"".join(lines)).hexdigest()
    lines.append(
        _canonical_line(
            {
                "version": 1,
                "type": "footer",
                "page_count": len(pages),
                "payload_sha256": payload_sha,
            }
        )
    )
    return lines


def test_stream_round_trip_and_identity() -> None:
    key = _sample_key()
    pages = [
        Page(
            ordinal=0,
            physical_page=1,
            blocks=(
                Block(
                    kind="heading",
                    text="1. Introduction",
                    heading_path=("1. Introduction",),
                    order=0,
                    locator=Locator(page=1),
                ),
                Block(
                    kind="paragraph",
                    text="First sentence. Second sentence.",
                    heading_path=("1. Introduction",),
                    order=1,
                    locator=Locator(page=1),
                    split_boundaries=(
                        SplitBoundary(kind="sentence", start=0, end=15),
                        SplitBoundary(kind="sentence", start=16, end=32),
                    ),
                ),
            ),
        ),
        # Empty page position must be preserved
        Page(ordinal=1, physical_page=2, blocks=()),
        Page(
            ordinal=2,
            physical_page=3,
            blocks=(
                Block(
                    kind="table",
                    text="A | B\n1 | 2",
                    heading_path=("1. Introduction", "Data"),
                    order=0,
                    locator=Locator(page=3),
                    split_boundaries=(
                        SplitBoundary(kind="table_header", start=0, end=5),
                        SplitBoundary(kind="table_row", start=6, end=11),
                    ),
                ),
            ),
        ),
    ]

    buf = io.BytesIO()
    write_document(buf, key, pages)
    raw = buf.getvalue()

    # Verify reader works with a non-seekable bounded stream
    stream = _NonSeekableReader(raw, chunk_limit=256)
    assert list(read_document(stream, key)) == pages

    # Canonical setting order produces identical digest and equality
    reordered_key = _sample_key(
        settings={
            "max_image_pixels": 100_000_000,
            "max_pages": 2000,
            "ocr_lang": "eng",
        },
        model_revisions={
            "docling-models": "fc0f2d45",
            "docling-layout": "8f39ad3c",
        },
    )
    assert reordered_key == key
    assert reordered_key.digest() == key.digest()

    # Changed model, format, or revision changes digest
    assert _sample_key(format="markdown").digest() != key.digest()
    assert _sample_key(source_sha256="b" * 64).digest() != key.digest()
    assert (
        _sample_key(
            model_revisions={"docling-layout": "other", "docling-models": "fc0f2d45"}
        ).digest()
        != key.digest()
    )
    assert _sample_key(adapter_version="2.116.0").digest() != key.digest()

    # Unpaginated material uses explicit char offsets and no physical page numbers
    unpaginated_key = _sample_key(format="markdown", relative_path="notes.md")
    unpaginated_pages = [
        Page(
            ordinal=0,
            physical_page=None,
            blocks=(
                Block(
                    kind="heading",
                    text="# Notes",
                    heading_path=("# Notes",),
                    order=0,
                    locator=Locator(page=None, char_start=0, char_end=7),
                ),
                Block(
                    kind="paragraph",
                    text="Body text.",
                    heading_path=("# Notes",),
                    order=1,
                    locator=Locator(page=None, char_start=9, char_end=19),
                ),
            ),
        )
    ]
    unpaginated_buf = io.BytesIO()
    write_document(unpaginated_buf, unpaginated_key, unpaginated_pages)
    assert list(read_document(_NonSeekableReader(unpaginated_buf.getvalue()), unpaginated_key)) == (
        unpaginated_pages
    )


def test_bad_frame_never_validates(monkeypatch: pytest.MonkeyPatch) -> None:
    key = _sample_key()
    pages = [
        Page(
            ordinal=0,
            physical_page=1,
            blocks=(
                Block(
                    kind="paragraph",
                    text="Hello world.",
                    heading_path=(),
                    order=0,
                    locator=Locator(page=1),
                ),
            ),
        ),
        Page(
            ordinal=1,
            physical_page=2,
            blocks=(
                Block(
                    kind="paragraph",
                    text="Second page.",
                    heading_path=(),
                    order=0,
                    locator=Locator(page=2),
                ),
            ),
        ),
    ]
    valid_lines = _build_valid_lines(key, pages)

    # 1. Lost footer
    no_footer = _encode_raw_lines(valid_lines[:-1])
    with pytest.raises(InvalidDocument):
        list(read_document(_NonSeekableReader(no_footer), key))

    # 2. Wrong key
    wrong_key = _sample_key(source_sha256="c" * 64)
    full_valid = _encode_raw_lines(valid_lines)
    with pytest.raises(InvalidDocument):
        list(read_document(_NonSeekableReader(full_valid), wrong_key))

    # 3. Reversed pages
    reversed_lines = [valid_lines[0], valid_lines[2], valid_lines[1]]
    reversed_sha = hashlib.sha256(b"".join(reversed_lines)).hexdigest()
    reversed_lines.append(
        _canonical_line(
            {
                "version": 1,
                "type": "footer",
                "page_count": 2,
                "payload_sha256": reversed_sha,
            }
        )
    )
    with pytest.raises(InvalidDocument):
        list(read_document(_NonSeekableReader(_encode_raw_lines(reversed_lines)), key))

    # 4. Duplicate JSON fields
    dup_line = valid_lines[0].replace(b'"version":1', b'"version":1,"version":1')
    dup_lines = [dup_line, *valid_lines[1:-1]]
    dup_sha = hashlib.sha256(b"".join(dup_lines)).hexdigest()
    dup_lines.append(
        _canonical_line(
            {
                "version": 1,
                "type": "footer",
                "page_count": 2,
                "payload_sha256": dup_sha,
            }
        )
    )
    with pytest.raises(InvalidDocument):
        list(read_document(_NonSeekableReader(_encode_raw_lines(dup_lines)), key))

    # 5. Invalid locators:
    # 5a. Paginated block with mismatched locator.page
    bad_loc_page = _canonical_line(
        {
            "type": "page",
            "ordinal": 0,
            "physical_page": 1,
            "blocks": [
                {
                    "kind": "paragraph",
                    "text": "Oops",
                    "heading_path": [],
                    "order": 0,
                    "locator": {"page": 2, "char_start": None, "char_end": None},
                    "split_boundaries": [],
                }
            ],
        }
    )
    bad_loc_lines = [valid_lines[0], bad_loc_page]
    bad_loc_lines.append(
        _canonical_line(
            {
                "version": 1,
                "type": "footer",
                "page_count": 1,
                "payload_sha256": hashlib.sha256(b"".join(bad_loc_lines)).hexdigest(),
            }
        )
    )
    with pytest.raises(InvalidDocument):
        list(read_document(_NonSeekableReader(_encode_raw_lines(bad_loc_lines)), key))

    # 5b. Unpaginated block with physical page or missing offsets
    unpag_key = _sample_key(format="markdown")
    unpag_hdr = _canonical_line(
        {
            "version": 1,
            "type": "header",
            "key": unpag_key.to_dict(),
            "key_digest": unpag_key.digest(),
        }
    )
    bad_unpag_page = _canonical_line(
        {
            "type": "page",
            "ordinal": 0,
            "physical_page": None,
            "blocks": [
                {
                    "kind": "paragraph",
                    "text": "No offsets",
                    "heading_path": [],
                    "order": 0,
                    "locator": {"page": None, "char_start": None, "char_end": None},
                    "split_boundaries": [],
                }
            ],
        }
    )
    bad_unpag_lines = [unpag_hdr, bad_unpag_page]
    bad_unpag_lines.append(
        _canonical_line(
            {
                "version": 1,
                "type": "footer",
                "page_count": 1,
                "payload_sha256": hashlib.sha256(b"".join(bad_unpag_lines)).hexdigest(),
            }
        )
    )
    with pytest.raises(InvalidDocument):
        list(read_document(_NonSeekableReader(_encode_raw_lines(bad_unpag_lines)), unpag_key))

    # 6. Trailing uncompressed data after footer
    trailing_uncompressed = _encode_raw_lines([*valid_lines, b'{"extra":true}\n'])
    with pytest.raises(InvalidDocument):
        list(read_document(_NonSeekableReader(trailing_uncompressed), key))

    # 7. Trailing bytes after compressed frame
    trailing_bytes = full_valid + b"trailing-garbage"
    with pytest.raises(InvalidDocument):
        list(read_document(_NonSeekableReader(trailing_bytes), key))

    # 8. Frame header declaring window > 16 MiB rejected before decoding payload
    import zstandard as zstd

    # 32 MiB window (window_log=25 > 24 = 16 MiB)
    # Write a streaming frame (unknown content size) with window_log=25 and corrupt/arbitrary body
    oversize_window_params = zstd.ZstdCompressionParameters.from_level(3, window_log=25)
    cctx_big = zstd.ZstdCompressor(compression_params=oversize_window_params)
    big_window_buf = io.BytesIO()
    with cctx_big.stream_writer(big_window_buf, closefd=False) as writer:
        writer.write(b"".join(valid_lines))
    big_window_bytes = big_window_buf.getvalue()
    with pytest.raises(InvalidDocument):
        list(read_document(_NonSeekableReader(big_window_bytes), key))

    # 9. Excessive decompression (exceeding decompressed bound)
    import groundly_rag.document_io as doc_io

    monkeypatch.setattr(doc_io, "MAX_DECOMPRESSED_BYTES", 256)
    with pytest.raises(InvalidDocument):
        list(read_document(_NonSeekableReader(full_valid), key))
    monkeypatch.undo()

    # 10. Oversize record rejected explicitly
    monkeypatch.setattr(doc_io, "MAX_RECORD_BYTES", 128)
    with pytest.raises(InvalidDocument, match="record"):
        list(read_document(_NonSeekableReader(full_valid), key))
    monkeypatch.undo()

    # 11. Excessive compressed input rejected
    monkeypatch.setattr(doc_io, "MAX_COMPRESSED_BYTES", 32)
    with pytest.raises(InvalidDocument):
        list(read_document(_NonSeekableReader(full_valid), key))
    monkeypatch.undo()

    # 12. Excessive JSON nesting depth (> 32) rejected before materialization
    deep_value: Any = "leaf"
    for _ in range(MAX_JSON_DEPTH + 2):
        deep_value = [deep_value]
    deep_line = (json.dumps({"nested": deep_value}) + "\n").encode("utf-8")
    deep_bytes = _encode_raw_lines([valid_lines[0], deep_line])
    with pytest.raises(InvalidDocument, match="depth"):
        list(read_document(_NonSeekableReader(deep_bytes), key))

    # 13. Non-finite JSON values rejected
    nan_line = b'{"blocks":[],"ordinal":0,"physical_page":NaN,"type":"page"}\n'
    nan_bytes = _encode_raw_lines([valid_lines[0], nan_line])
    with pytest.raises(InvalidDocument):
        list(read_document(_NonSeekableReader(nan_bytes), key))

    # Sanity check exported constants
    assert MAX_COMPRESSED_BYTES == 200 * 1024 * 1024
    assert MAX_DECOMPRESSED_BYTES == 200 * 1024 * 1024
    assert MAX_RECORD_BYTES == 16 * 1024 * 1024
    assert MAX_WINDOW_BYTES == 16 * 1024 * 1024
    assert MAX_JSON_DEPTH == 32


def test_check_json_depth_handles_strings_escapes_and_nesting() -> None:
    # Brackets inside strings do not count toward depth.
    _check_json_depth('{"s":"{[[[[[[[[["}', max_depth=1)

    # Escaped quotes keep the string open so enclosed brackets are ignored.
    _check_json_depth(r'{"s":"\"[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[["}', max_depth=1)

    # An escaped backslash before a quote closes the string, so subsequent brackets count.
    _check_json_depth(r'{"s":"trail\\","arr":[[[]]]}', max_depth=4)
    with pytest.raises(InvalidDocument, match="depth"):
        _check_json_depth(r'{"s":"trail\\","arr":[[[]]]}', max_depth=3)

    # Escaped backslash followed by escaped quote stays inside the string.
    _check_json_depth(r'{"s":"trail\\\"[[[["}', max_depth=1)

    # Adjacent strings and sibling containers track depth accurately.
    _check_json_depth('{"a":"","b":"\\"","c":"\\\\","d":[1]}', max_depth=2)
    with pytest.raises(InvalidDocument, match="depth"):
        _check_json_depth('{"a":"","b":"\\"","c":"\\\\","d":[1]}', max_depth=1)

    # Nesting deeper than MAX_JSON_DEPTH (32) raises InvalidDocument.
    at_limit = ("[" * MAX_JSON_DEPTH) + "1" + ("]" * MAX_JSON_DEPTH)
    _check_json_depth(at_limit, max_depth=MAX_JSON_DEPTH)
    with pytest.raises(InvalidDocument, match="depth"):
        _check_json_depth("[" + at_limit + "]", max_depth=MAX_JSON_DEPTH)
