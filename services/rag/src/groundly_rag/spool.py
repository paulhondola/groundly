"""Private, ordered SQLite spool for bounded chunking and embedding before atomic swap."""

from __future__ import annotations

import contextlib
import errno
import json
import os
import sqlite3
from collections.abc import Iterable, Iterator
from pathlib import Path

import numpy as np

from groundly_rag.chunking import Chunker, Passage, SourceSpan
from groundly_rag.document import InvalidDocument, Locator, Page, is_strict_int
from groundly_rag.embedder import Embedder
from groundly_rag.embedding.embeddings import (
    ModelOutputError,
    validate_dense_row,
    validate_real_float,
    validate_sparse_map,
)
from groundly_rag.models.paths import is_link
from groundly_rag.pins import EMBEDDING_DIM
from groundly_rag.staging import StagingWriteError

EMBED_BATCH_SIZE = 32
SPOOL_SCHEMA_VERSION = 1
DENSE_BLOB_BYTES = EMBEDDING_DIM * 4

_SPOOL_DDL = (
    """CREATE TABLE IF NOT EXISTS spool_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS staged_chunks (
        seq INTEGER PRIMARY KEY,
        page INTEGER,
        heading_path TEXT,
        text TEXT NOT NULL,
        ranking_text TEXT NOT NULL,
        source_spans TEXT NOT NULL,
        token_count INTEGER NOT NULL,
        dense_blob BLOB NOT NULL,
        sparse_json TEXT NOT NULL
    )""",
)


def serialize_source_spans(spans: tuple[SourceSpan, ...]) -> str:
    """Serialize `SourceSpan` coordinates as compact JSON (no object serialization)."""
    payload = [
        {
            "block_order": span.block_order,
            "start": span.start,
            "end": span.end,
            "locator": {
                "page": span.locator.page,
                "char_start": span.locator.char_start,
                "char_end": span.locator.char_end,
            },
        }
        for span in spans
    ]
    return json.dumps(payload, separators=(",", ":"), allow_nan=False, ensure_ascii=False)


def deserialize_source_spans(raw: str) -> tuple[SourceSpan, ...]:
    """The spans an index stores for a passage, or none when they can't be read: an index can
    hold anything there."""
    try:
        spans = tuple(
            SourceSpan(s["block_order"], s["start"], s["end"], Locator(**s["locator"]))
            for s in json.loads(raw)
        )
    except (ValueError, TypeError, KeyError, RecursionError, InvalidDocument):
        return ()
    numbers = (n for s in spans for n in (s.block_order, s.start, s.end))
    return spans if all(map(is_strict_int, numbers)) else ()


def serialize_sparse_weights(weights: object) -> str:
    """Validate and serialize sparse token weights as compact JSON pairs."""
    clean = validate_sparse_map(weights)
    pairs = [[tid, w] for tid, w in clean.items()]
    return json.dumps(pairs, separators=(",", ":"), allow_nan=False)


def deserialize_sparse_weights(raw: str) -> dict[int, float]:
    """Parse and validate serialized sparse token weights."""
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise ValueError("staged sparse weights are not valid JSON") from exc
    if not isinstance(parsed, list):
        raise TypeError("staged sparse weights must be a JSON list")
    weights: dict[int, float] = {}
    for item in parsed:
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError("staged sparse weight entry must be a [token_id, weight] pair")
        tid, weight = item
        if not is_strict_int(tid):
            raise ValueError("staged sparse token_id must be an integer")
        weights[tid] = validate_real_float(
            weight,
            type_msg="staged sparse weight must be numeric",
            nonfinite_msg="staged sparse weight must be finite",
        )
    return weights


def deserialize_dense_blob(blob: object) -> np.ndarray:
    """Validate and decode a bounded float32 dense vector blob."""
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        raise TypeError("staged dense vector must be bytes")
    raw = bytes(blob)
    if len(raw) != DENSE_BLOB_BYTES:
        raise ValueError(f"staged dense vector has {len(raw)} bytes, expected {DENSE_BLOB_BYTES}")
    vec = np.frombuffer(raw, dtype="<f4")
    if not np.isfinite(vec).all():
        raise ValueError("staged dense vector contains non-finite values")
    return vec


def _flush_batch(
    conn: sqlite3.Connection,
    batch: list[Passage],
    embedder: Embedder,
    start_seq: int,
) -> int:
    encoded = embedder.encode([p.ranking_text for p in batch])
    if len(encoded) != len(batch):
        raise ModelOutputError(f"embedder returned {len(encoded)} rows for {len(batch)} passages")
    rows: list[tuple[object, ...]] = []
    for offset, (passage, (dense, sparse)) in enumerate(zip(batch, encoded, strict=True)):
        dense_arr = validate_dense_row(dense, expected_dim=EMBEDDING_DIM, as_numpy=True)
        dense_blob = dense_arr.astype("<f4", copy=False).tobytes()
        if len(dense_blob) != DENSE_BLOB_BYTES:
            raise ModelOutputError(
                f"serialized dense vector has {len(dense_blob)} bytes, expected {DENSE_BLOB_BYTES}"
            )
        sparse_json = serialize_sparse_weights(sparse)
        heading_path = " > ".join(passage.heading_path) or None
        rows.append(
            (
                start_seq + offset,
                passage.page,
                heading_path,
                passage.text,
                passage.ranking_text,
                serialize_source_spans(passage.source_spans),
                passage.token_count,
                dense_blob,
                sparse_json,
            )
        )
    with conn:
        conn.executemany(
            """INSERT INTO staged_chunks (
                seq, page, heading_path, text, ranking_text, source_spans,
                token_count, dense_blob, sparse_json
            ) VALUES (?,?,?,?,?,?,?,?,?)""",
            rows,
        )
    return start_seq + len(batch)


@contextlib.contextmanager
def _new_spool(path: Path) -> Iterator[sqlite3.Connection]:
    """A new private spool at `path`, closed on exit and removed if writing it failed."""
    if is_link(path.parent) or is_link(path):
        raise StagingWriteError(
            errno.ELOOP, "a staging file is a link — spool refuses links", str(path)
        )
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if is_link(path.parent):
        raise StagingWriteError(errno.ELOOP, "a staging folder is a link", str(path.parent))

    flags = os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise StagingWriteError(exc.errno or errno.EIO, exc.strerror, str(path)) from exc
    os.close(fd)

    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(path, check_same_thread=False)
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA journal_mode=MEMORY")
        conn.execute("PRAGMA synchronous=OFF")
        with conn:
            for ddl in _SPOOL_DDL:
                conn.execute(ddl)
            conn.execute(
                "INSERT INTO spool_meta(key, value) VALUES (?, ?)",
                ("embedding_dim", str(EMBEDDING_DIM)),
            )
            conn.execute(f"PRAGMA user_version = {SPOOL_SCHEMA_VERSION}")
        yield conn
    except BaseException:
        if conn is not None:
            with contextlib.suppress(sqlite3.Error):
                conn.close()
            conn = None
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)
        raise
    finally:
        if conn is not None:
            conn.close()


def stage_vectors(
    pages: Iterable[Page],
    chunker: Chunker,
    embedder: Embedder,
    path: Path,
) -> int:
    """Chunk `pages`, encode `ranking_text` in bounded batches of at most 32, and write an ordered
    private SQLite spool at `path`. Closes the spool writer before returning the staged count."""
    with _new_spool(path) as conn:
        seq = 0
        batch: list[Passage] = []
        for page in pages:
            for passage in chunker.chunks(page):
                batch.append(passage)
                if len(batch) >= EMBED_BATCH_SIZE:
                    seq = _flush_batch(conn, batch, embedder, seq)
                    batch.clear()
        if batch:
            seq = _flush_batch(conn, batch, embedder, seq)
            batch.clear()
        return seq


def stage_rows(rows: Iterable[tuple], path: Path) -> None:
    """Write a spool of passages that are already chunked and embedded. A row is (page,
    heading_path, text, ranking_text, source_spans, token_count, dense_blob, sparse_weights)."""
    with _new_spool(path) as conn, conn:
        conn.executemany(
            """INSERT INTO staged_chunks (
                page, heading_path, text, ranking_text, source_spans,
                token_count, dense_blob, sparse_json
            ) VALUES (?,?,?,?,?,?,?,?)""",
            (
                (
                    *row[:4],
                    serialize_source_spans(row[4]),
                    row[5],
                    row[6],
                    serialize_sparse_weights(row[7]),
                )
                for row in rows
            ),
        )
