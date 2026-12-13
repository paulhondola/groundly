"""index.db: one representation's chunks, channel tables, and the revision each file's chunks
come from. Owned only by the RAG service; Core never opens it."""

import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import sqlite_vec
from groundly_contracts.rag import RagChunk, RagIndexedFile

from groundly_rag.channels import CHANNELS, Channel
from groundly_rag.embedder import Encoded
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.pins import EMBEDDING_DIM, EMBEDDING_MODEL, HF_REVISION

# 2: chunks keyed by (source, relative_path). 3: files, each file's indexed revision.
# 4: sparse_terms channel table. 5: chunks_fts FTS5 virtual table and triggers.
SCHEMA_VERSION = 5

# What a query needs to match: an index built with other values must be rebuilt.
_IDENTITY = {"embedding_model": EMBEDDING_MODEL, "hf_revision": HF_REVISION, "dim": EMBEDDING_DIM}


class IndexTooNew(RuntimeError):
    """index.db was written by a newer Groundly."""


class IndexMissing(LookupError):
    """A read-only open found no index.db."""


class IndexOutdated(LookupError):
    """A read-only open found an index this build cannot query: an earlier schema, or another
    embedding model. Indexing the subject again rebuilds it."""


_DDL = (
    """CREATE TABLE IF NOT EXISTS files(
        source TEXT NOT NULL,
        relative_path TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        PRIMARY KEY (source, relative_path))""",
    """CREATE TABLE IF NOT EXISTS chunks(
        id INTEGER PRIMARY KEY,
        source TEXT NOT NULL,
        relative_path TEXT NOT NULL,
        page INTEGER,
        heading_path TEXT,
        text TEXT NOT NULL,
        token_count INTEGER NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS chunks_source_path ON chunks(source, relative_path)",
)


def _matches_identity(manifest: Path) -> bool:
    try:
        recorded = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(recorded, dict) and all(recorded.get(k) == v for k, v in _IDENTITY.items())


class IndexStore:
    def __init__(
        self,
        path: Path,
        *,
        read_only: bool = False,
        channels: tuple[Channel, ...] = CHANNELS,
    ) -> None:
        """`read_only` creates nothing, not even a folder: a missing or empty index.db raises
        IndexMissing, so a search racing a drop never brings the index back, and an outdated one
        raises IndexOutdated. A writable open rebuilds an outdated index from empty: it is
        derived data, and the run that opened it is the one that fills it again."""
        self._channels = channels
        manifest = path.parent / "manifest.json"
        if read_only:
            try:
                conn = sqlite3.connect(
                    f"{path.absolute().as_uri()}?mode=ro", uri=True, check_same_thread=False
                )
            except sqlite3.OperationalError as exc:
                raise IndexMissing(str(path)) from exc
            version = self._version(conn, path)
            if version == 0:
                conn.close()
                raise IndexMissing(str(path))
            if version < SCHEMA_VERSION or not _matches_identity(manifest):
                conn.close()
                raise IndexOutdated(
                    f"{path.parent.name} was built by an earlier Groundly or another embedding "
                    "model"
                )
            self._conn = conn
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect(path)
        version = self._version(conn, path)
        if version and (version < SCHEMA_VERSION or not _matches_identity(manifest)):
            conn.close()
            for stale in (path, Path(f"{path}-wal"), Path(f"{path}-shm"), manifest):
                stale.unlink(missing_ok=True)
            conn = self._connect(path)
            version = self._version(conn, path)
        if version == 0:
            with conn:
                for ddl in _DDL:
                    conn.execute(ddl)
                for channel in channels:
                    for ddl in channel.ddl:
                        conn.execute(ddl)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self._conn = conn
        if not manifest.exists():
            identity = {"id": path.parent.name, "kind": "classic-rag", **_IDENTITY}
            manifest.write_text(json.dumps(identity, indent=2) + "\n")

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    @property
    def channels(self) -> tuple[Channel, ...]:
        return self._channels

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        conn = sqlite3.connect(path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    @staticmethod
    def _version(conn: sqlite3.Connection, path: Path) -> int:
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
        return version

    def replace_file(
        self,
        source: str,
        relative_path: str,
        sha256: str | None,
        chunks: list[ChunkData],
        encoded: Sequence[Encoded],
    ) -> None:
        """Swap one file's chunks and channel entries for those of revision `sha256`, in a single
        transaction. `sha256` None removes the file: the index no longer holds any revision."""
        if len(chunks) != len(encoded):
            raise ValueError("one encoded entry per chunk")
        if sha256 is None and chunks:
            raise ValueError("chunks need the revision they come from")
        key = (source, relative_path)
        with self._conn:
            ids = [
                r[0]
                for r in self._conn.execute(
                    "SELECT id FROM chunks WHERE source = ? AND relative_path = ?", key
                )
            ]
            for channel in self._channels:
                channel.delete(self._conn, ids)
            self._conn.execute("DELETE FROM chunks WHERE source = ? AND relative_path = ?", key)
            if sha256 is None:
                self._conn.execute("DELETE FROM files WHERE source = ? AND relative_path = ?", key)
                return
            self._conn.execute(
                "INSERT INTO files(source, relative_path, sha256) VALUES (?,?,?) "
                "ON CONFLICT(source, relative_path) DO UPDATE SET sha256 = excluded.sha256",
                (*key, sha256),
            )
            for chunk, enc in zip(chunks, encoded, strict=True):
                cur = self._conn.execute(
                    "INSERT INTO chunks(source, relative_path, page, heading_path, text, token_count) "
                    "VALUES (?,?,?,?,?,?)",
                    (*key, chunk.page, chunk.heading_path, chunk.text, chunk.token_count),
                )
                assert cur.lastrowid is not None
                for channel in self._channels:
                    channel.write(self._conn, cur.lastrowid, chunk.text, enc)

    def indexed(self) -> list[RagIndexedFile]:
        rows = self._conn.execute(
            "SELECT source, relative_path, sha256 FROM files ORDER BY source, relative_path"
        ).fetchall()
        return [RagIndexedFile(source=s, relative_path=p, sha256=h) for s, p, h in rows]

    def chunks(self, ids: list[int]) -> dict[int, tuple[str, str, RagChunk]]:
        """Resolve chunk ids to `(source, relative_path, RagChunk)`."""
        unique_ids = list(dict.fromkeys(ids))
        if not unique_ids:
            return {}
        placeholders = ",".join("?" for _ in unique_ids)
        rows = self._conn.execute(
            f"""SELECT c.id, c.source, c.relative_path, c.page, c.heading_path, c.text, f.sha256
                FROM chunks c
                JOIN files f ON f.source = c.source AND f.relative_path = c.relative_path
                WHERE c.id IN ({placeholders})""",
            unique_ids,
        ).fetchall()
        return {
            cid: (s, p, RagChunk(page=pg, heading_path=hp, text=t, sha256=h))
            for cid, s, p, pg, hp, t, h in rows
        }

    def page_chunks(self, source: str, relative_path: str, page: int | None) -> list[RagChunk]:
        """Return chunks for one page (or the whole file when `page` is None), ordered by page
        then chunk id."""
        sql = """SELECT c.page, c.heading_path, c.text, f.sha256
                 FROM chunks c
                 JOIN files f ON f.source = c.source AND f.relative_path = c.relative_path
                 WHERE c.source = ? AND c.relative_path = ?"""
        params: tuple[Any, ...] = (source, relative_path)
        if page is not None:
            sql += " AND c.page = ?"
            params = (source, relative_path, page)
        sql += " ORDER BY c.page, c.id"
        rows = self._conn.execute(sql, params).fetchall()
        return [RagChunk(page=pg, heading_path=hp, text=t, sha256=h) for pg, hp, t, h in rows]

    def close(self) -> None:
        self._conn.close()
