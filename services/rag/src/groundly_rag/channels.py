"""Retrieval channels: each channel owns its SQLite tables and searches them for one query."""

import sqlite3
from dataclasses import dataclass
from typing import Any, Protocol

import sqlite_vec

from groundly_rag.embedder import Encoded
from groundly_rag.pins import EMBEDDING_DIM


@dataclass(frozen=True)
class EncodedQuery:
    text: str
    dense: Any
    sparse: dict[int, float]


class Channel(Protocol):
    name: str
    ddl: tuple[str, ...]

    def write(
        self, conn: sqlite3.Connection, chunk_id: int, text: str, encoded: Encoded
    ) -> None: ...

    def delete(self, conn: sqlite3.Connection, chunk_ids: list[int]) -> None: ...

    def search(self, conn: sqlite3.Connection, query: EncodedQuery, k: int) -> list[int]: ...


class DenseChannel:
    """Exact KNN over bge-m3 dense vectors in sqlite-vec."""

    name: str = "dense"
    ddl: tuple[str, ...] = (
        f"""CREATE VIRTUAL TABLE IF NOT EXISTS vectors USING vec0(
            chunk_id INTEGER PRIMARY KEY,
            embedding float[{EMBEDDING_DIM}] distance_metric=cosine)""",
    )

    def write(self, conn: sqlite3.Connection, chunk_id: int, text: str, encoded: Encoded) -> None:
        dense, _sparse = encoded
        conn.execute(
            "INSERT INTO vectors(chunk_id, embedding) VALUES (?,?)",
            (chunk_id, sqlite_vec.serialize_float32(dense)),
        )

    def delete(self, conn: sqlite3.Connection, chunk_ids: list[int]) -> None:
        if not chunk_ids:
            return
        conn.executemany("DELETE FROM vectors WHERE chunk_id = ?", [(i,) for i in chunk_ids])

    def search(self, conn: sqlite3.Connection, query: EncodedQuery, k: int) -> list[int]:
        if k <= 0:
            return []
        rows = conn.execute(
            "SELECT chunk_id FROM vectors WHERE embedding MATCH ? AND k = ? ORDER BY distance",
            (sqlite_vec.serialize_float32(query.dense), k),
        ).fetchall()
        return [r[0] for r in rows]


CHANNELS: tuple[Channel, ...] = (DenseChannel(),)
