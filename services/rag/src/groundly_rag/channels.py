"""Retrieval channels: each channel owns its SQLite tables and searches them for one query."""

import json
import math
import sqlite3
from dataclasses import dataclass
from typing import Any, Protocol

import sqlite_vec

from groundly_rag.embedder import Encoded
from groundly_rag.fusion.base import Ranking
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

    def search(
        self, conn: sqlite3.Connection, query: EncodedQuery, k: int, filtered: bool = False
    ) -> Ranking:
        """The channel's best `k` passages, each with its score, higher is better. A passage
        without a finite score is left out, so fewer than `k` may come back. With `filtered`,
        the passages in `temp.left_out(chunk_id)` are left out before the channel picks its
        `k`."""
        ...


def _finite(rows: list[tuple[int, float | None]]) -> Ranking:
    """The rows that have a finite score. An imported index can hold a vector or weights that
    give none."""
    return [(i, score) for i, score in rows if score is not None and math.isfinite(score)]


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

    def search(
        self, conn: sqlite3.Connection, query: EncodedQuery, k: int, filtered: bool = False
    ) -> Ranking:
        if k <= 0:
            return []
        # A list to keep, not `NOT IN` on the left-out ids: vec0 would pick its k nearest first
        # and drop the left-out ones afterwards, returning fewer without an error.
        keep = (
            " AND chunk_id IN (SELECT id FROM chunks"
            " WHERE id NOT IN (SELECT chunk_id FROM temp.left_out))"
            if filtered
            else ""
        )
        rows = conn.execute(
            "SELECT chunk_id, 1 - distance FROM vectors "
            f"WHERE embedding MATCH ? AND k = ?{keep} ORDER BY distance",
            (sqlite_vec.serialize_float32(query.dense), k),
        ).fetchall()
        return _finite(rows)


_SPARSE_VALUES_LIMIT = 450


class SparseChannel:
    """Learned-sparse inverted table over bge-m3 lexical weights."""

    name: str = "sparse"
    ddl: tuple[str, ...] = (
        """CREATE TABLE IF NOT EXISTS sparse_terms (
            token_id INTEGER NOT NULL,
            chunk_id INTEGER NOT NULL,
            weight REAL NOT NULL,
            PRIMARY KEY (token_id, chunk_id)
        ) WITHOUT ROWID""",
        "CREATE INDEX IF NOT EXISTS idx_sparse_chunk ON sparse_terms(chunk_id)",
    )

    def write(self, conn: sqlite3.Connection, chunk_id: int, text: str, encoded: Encoded) -> None:
        _dense, weights = encoded
        if not weights:
            return
        conn.executemany(
            "INSERT INTO sparse_terms (token_id, chunk_id, weight) VALUES (?, ?, ?)",
            [(token_id, chunk_id, weight) for token_id, weight in weights.items()],
        )

    def delete(self, conn: sqlite3.Connection, chunk_ids: list[int]) -> None:
        if not chunk_ids:
            return
        conn.executemany("DELETE FROM sparse_terms WHERE chunk_id = ?", [(i,) for i in chunk_ids])

    def search(
        self, conn: sqlite3.Connection, query: EncodedQuery, k: int, filtered: bool = False
    ) -> Ranking:
        weights = query.sparse
        if k <= 0 or not weights:
            return []
        keep = " WHERE st.chunk_id NOT IN (SELECT chunk_id FROM temp.left_out)" if filtered else ""
        if len(weights) <= _SPARSE_VALUES_LIMIT:
            values_sql = ",".join("(?,?)" for _ in weights)
            params: list[object] = [item for pair in weights.items() for item in pair]
            rows = conn.execute(
                f"WITH qw(token_id, val) AS (VALUES {values_sql}) "
                "SELECT st.chunk_id AS chunk_id, SUM(st.weight * qw.val) AS score "
                f"FROM sparse_terms st JOIN qw ON qw.token_id = st.token_id{keep} "
                "GROUP BY st.chunk_id ORDER BY score DESC LIMIT ?",
                (*params, k),
            ).fetchall()
        else:
            query_json = json.dumps({str(token_id): w for token_id, w in weights.items()})
            rows = conn.execute(
                "SELECT st.chunk_id AS chunk_id, SUM(st.weight * qw.value) AS score "
                "FROM sparse_terms st "
                f"JOIN json_each(?) AS qw ON CAST(qw.key AS INTEGER) = st.token_id{keep} "
                "GROUP BY st.chunk_id ORDER BY score DESC LIMIT ?",
                (query_json, k),
            ).fetchall()
        return _finite(rows)


class Bm25Channel:
    """FTS5 BM25 lexical channel synced to `chunks.ranking_text` by SQLite triggers."""

    name: str = "bm25"
    ddl: tuple[str, ...] = (
        (
            "CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts "
            "USING fts5(ranking_text, content='chunks', content_rowid='id')"
        ),
        """CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
            INSERT INTO chunks_fts(rowid, ranking_text) VALUES (new.id, new.ranking_text);
        END""",
        """CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
            INSERT INTO chunks_fts(chunks_fts, rowid, ranking_text)
            VALUES ('delete', old.id, old.ranking_text);
        END""",
        """CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON chunks BEGIN
            INSERT INTO chunks_fts(chunks_fts, rowid, ranking_text)
            VALUES ('delete', old.id, old.ranking_text);
            INSERT INTO chunks_fts(rowid, ranking_text) VALUES (new.id, new.ranking_text);
        END""",
    )

    def write(self, conn: sqlite3.Connection, chunk_id: int, text: str, encoded: Encoded) -> None:
        pass

    def delete(self, conn: sqlite3.Connection, chunk_ids: list[int]) -> None:
        pass

    def search(
        self, conn: sqlite3.Connection, query: EncodedQuery, k: int, filtered: bool = False
    ) -> Ranking:
        # Each term is individually double-quoted before joining with OR so stray FTS5
        # operators, quotes, or wildcards are matched as literals and never raise syntax errors.
        # FTS5 treats a NUL as the end of the expression, even inside a quoted term.
        terms = query.text.replace("\x00", " ").split()
        if k <= 0 or not terms:
            return []
        match_expr = " OR ".join('"' + t.replace('"', '""') + '"' for t in terms)
        # The left-out ids with `+rowid`, never a list of rowids to keep: FTS5 takes 400 ms then.
        keep = " AND +rowid NOT IN (SELECT chunk_id FROM temp.left_out)" if filtered else ""
        rows = conn.execute(
            f"SELECT rowid, -bm25(chunks_fts) FROM chunks_fts WHERE chunks_fts MATCH ?{keep}"
            " ORDER BY bm25(chunks_fts) LIMIT ?",
            (match_expr, k),
        ).fetchall()
        return _finite(rows)


CHANNELS: tuple[Channel, ...] = (DenseChannel(), SparseChannel(), Bm25Channel())
