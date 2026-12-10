"""index.db: one representation's chunks and dense vectors (sqlite-vec). Owned only by the RAG
service; Core never opens it."""

import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import sqlite_vec
from groundly_contracts.rag import RagHit

from groundly_rag.extraction.extract import ChunkData
from groundly_rag.pins import EMBEDDING_DIM, EMBEDDING_MODEL, HF_REVISION

# 2: chunks keyed by (source, relative_path).
SCHEMA_VERSION = 2


class IndexTooNew(RuntimeError):
    """index.db was written by a newer Groundly."""


class IndexTooOld(RuntimeError):
    """index.db was written by an earlier development build, in a schema this one cannot read."""


class IndexMissing(LookupError):
    """A read-only open found no index.db."""


_DDL = (
    """CREATE TABLE IF NOT EXISTS chunks(
        id INTEGER PRIMARY KEY,
        source TEXT NOT NULL,
        relative_path TEXT NOT NULL,
        page INTEGER,
        heading_path TEXT,
        text TEXT NOT NULL,
        token_count INTEGER NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS chunks_source_path ON chunks(source, relative_path)",
    f"""CREATE VIRTUAL TABLE IF NOT EXISTS vectors USING vec0(
        chunk_id INTEGER PRIMARY KEY,
        embedding float[{EMBEDDING_DIM}] distance_metric=cosine)""",
)


class IndexStore:
    def __init__(self, path: Path, *, read_only: bool = False) -> None:
        """`read_only` creates nothing, not even a folder: a missing or empty index.db raises
        IndexMissing, so a search racing a drop never brings the index back."""
        if read_only:
            try:
                conn = sqlite3.connect(
                    f"{path.absolute().as_uri()}?mode=ro", uri=True, check_same_thread=False
                )
            except sqlite3.OperationalError as exc:
                raise IndexMissing(str(path)) from exc
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(path, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            conn.close()
            raise IndexTooNew(
                f"{path.name} was written by a newer Groundly (schema {version}) — upgrade Groundly"
            )
        if 0 < version < SCHEMA_VERSION:
            conn.close()
            raise IndexTooOld(
                f"{path.name} was written by an earlier Groundly (schema {version}) — remove the "
                "subject and index it again"
            )
        if read_only:
            if version == 0:
                conn.close()
                raise IndexMissing(str(path))
            self._conn = conn
            return
        if version == 0:
            with conn:
                for ddl in _DDL:
                    conn.execute(ddl)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._conn = conn
        manifest = path.parent / "manifest.json"
        if not manifest.exists():
            manifest.write_text(
                json.dumps(
                    {
                        "id": "default",
                        "kind": "classic-rag",
                        "embedding_model": EMBEDDING_MODEL,
                        "hf_revision": HF_REVISION,
                        "dim": EMBEDDING_DIM,
                    },
                    indent=2,
                )
                + "\n"
            )

    def replace_file(
        self, source: str, relative_path: str, chunks: list[ChunkData], vectors: Sequence[Any]
    ) -> None:
        """Swap one file's chunks and vectors in a single transaction; no chunks removes the file."""
        if len(chunks) != len(vectors):
            raise ValueError("one vector per chunk")
        with self._conn:
            ids = [
                r[0]
                for r in self._conn.execute(
                    "SELECT id FROM chunks WHERE source = ? AND relative_path = ?",
                    (source, relative_path),
                )
            ]
            self._conn.executemany("DELETE FROM vectors WHERE chunk_id = ?", [(i,) for i in ids])
            self._conn.execute(
                "DELETE FROM chunks WHERE source = ? AND relative_path = ?", (source, relative_path)
            )
            for chunk, vec in zip(chunks, vectors, strict=True):
                cur = self._conn.execute(
                    "INSERT INTO chunks(source, relative_path, page, heading_path, text, token_count) "
                    "VALUES (?,?,?,?,?,?)",
                    (
                        source,
                        relative_path,
                        chunk.page,
                        chunk.heading_path,
                        chunk.text,
                        chunk.token_count,
                    ),
                )
                self._conn.execute(
                    "INSERT INTO vectors(chunk_id, embedding) VALUES (?,?)",
                    (cur.lastrowid, sqlite_vec.serialize_float32(vec)),
                )

    def search(self, vector: list[float], k: int) -> list[RagHit]:
        rows = self._conn.execute(
            """SELECT c.source, c.relative_path, c.page, c.heading_path, c.text, v.distance
               FROM (SELECT chunk_id, distance FROM vectors
                     WHERE embedding MATCH ? AND k = ?) v
               JOIN chunks c ON c.id = v.chunk_id
               ORDER BY v.distance""",
            (sqlite_vec.serialize_float32(vector), k),
        ).fetchall()
        return [
            RagHit(source=s, relative_path=p, page=pg, heading_path=h, text=t, score=1.0 - d)
            for s, p, pg, h, t, d in rows
        ]

    def close(self) -> None:
        self._conn.close()
