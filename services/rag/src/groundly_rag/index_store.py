"""index.db: one representation's chunks, channel tables, and the revision each file's chunks
come from. Owned only by the RAG service; Core never opens it."""

import hashlib
import json
import sqlite3
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

import sqlite_vec
from groundly_contracts.rag import (
    RagChunk,
    RagFile,
    RagFileHeadings,
    RagHeading,
    RagIndexedFile,
    RagPassage,
)

from groundly_rag.channels import CHANNELS, Channel
from groundly_rag.citations import StoredPassage
from groundly_rag.embedder import Encoded
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.models.paths import is_link
from groundly_rag.pins import EMBEDDING_DIM, EMBEDDING_MODEL, HF_REVISION
from groundly_rag.presets import BuiltWith, recorded, same
from groundly_rag.spool import (
    SPOOL_SCHEMA_VERSION,
    deserialize_dense_blob,
    deserialize_source_spans,
    deserialize_sparse_weights,
)

# 2: chunks keyed by (source, relative_path). 3: files, each file's indexed revision.
# 4: sparse_terms channel table. 5: chunks_fts FTS5 virtual table and triggers.
# 6: separate ranking_text and source_spans on chunks; FTS5 indexes ranking_text.
# 8: a handle on every chunk.
SCHEMA_VERSION = 8
_DELETE_BATCH_SIZE = 256
_STAGE_READ_BATCH_SIZE = 64
# index.db's `application_id`, the clean mark: no passage was deleted since the file was created
# or last rewritten whole. An index with any other value is rewritten at its next cleanup.
CLEAN = 0x47524E32

# What a query needs to match: an index built with other values must be rebuilt.
_IDENTITY = {"embedding_model": EMBEDDING_MODEL, "hf_revision": HF_REVISION, "dim": EMBEDDING_DIM}


class IndexTooNew(RuntimeError):
    """index.db was written by a newer Groundly."""


class RepresentationMismatch(RuntimeError):
    """The directory is owned by a different representation. Never rebuild over it."""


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
        ranking_text TEXT NOT NULL,
        source_spans TEXT NOT NULL,
        token_count INTEGER NOT NULL,
        handle TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS chunks_handle ON chunks(handle)",
    "CREATE INDEX IF NOT EXISTS chunks_source_path ON chunks(source, relative_path)",
)


def passage_handle(
    source: str, relative_path: str, sha256: str, position: int, page: int | None, text: str
) -> str:
    """A name for one passage of one revision of a file. `position` is the passage's 0-based
    order in the file, which tells apart identical passages on one page."""
    key = json.dumps(
        [source, relative_path, sha256, position, page, text],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def _read_manifest(manifest: Path) -> dict[str, Any] | None:
    """The representation's manifest, None when it has none."""
    try:
        found = json.loads(manifest.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise RepresentationMismatch("cannot read the representation manifest") from exc
    if (
        not isinstance(found, dict)
        or found.get("id") != manifest.parent.name
        or found.get("kind") != "classic-rag"
    ):
        raise RepresentationMismatch(
            f"the manifest does not identify the classic-rag representation {manifest.parent.name}"
        )
    return found


class IndexStore:
    def __init__(
        self,
        path: Path,
        *,
        read_only: bool = False,
        channels: tuple[Channel, ...] = CHANNELS,
        built_with: BuiltWith | None = None,
    ) -> None:
        """`read_only` creates nothing, not even a folder: a missing or empty index.db raises
        IndexMissing, so a search racing a drop never brings the index back, and an outdated one
        raises IndexOutdated. A writable open rebuilds an outdated index from empty: it is
        derived data, and the run that opened it is the one that fills it again. A writable open
        given `built_with` also rebuilds an index built with other settings, which stays
        searchable until then. The attribute `built_with` is what the manifest recorded, or what
        a rebuild here wrote into it."""
        self._channels = channels
        manifest = path.parent / "manifest.json"
        # SQLite may open its own sibling files even for read-only access.
        sidecars = [Path(f"{path}{suffix}") for suffix in ("-wal", "-shm", "-journal")]
        for entry in (path.parent, manifest, path, *sidecars):
            if entry.is_symlink():
                raise RepresentationMismatch(f"the representation entry {entry.name} is a symlink")
        found = _read_manifest(manifest)
        compatible = found is not None and all(found.get(k) == v for k, v in _IDENTITY.items())
        self.built_with = recorded(found or {})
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
            if version < SCHEMA_VERSION or not compatible:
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
        outdated = built_with is not None and not same(self.built_with, built_with)
        if version and (version < SCHEMA_VERSION or not compatible or outdated):
            conn.close()
            for stale in (path, *sidecars, manifest):
                stale.unlink(missing_ok=True)
            conn = self._connect(path)
            version = self._version(conn, path)
        if version == 0:
            with conn:
                # Before any content, so that no later step can mark a file that had a deletion.
                conn.execute(f"PRAGMA application_id = {CLEAN}")
                for ddl in _DDL:
                    conn.execute(ddl)
                for channel in channels:
                    for ddl in channel.ddl:
                        conn.execute(ddl)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            identity: dict[str, object] = {
                "id": path.parent.name,
                "kind": "classic-rag",
                **_IDENTITY,
            }
            if built_with is not None:
                identity["built_with"] = asdict(built_with)
                self.built_with = built_with
            # Publish the complete identity at once, including when rebuilding a lost database.
            try:
                with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                    pending = Path(tmp) / manifest.name
                    pending.write_text(json.dumps(identity, indent=2) + "\n", encoding="utf-8")
                    pending.replace(manifest)
            except BaseException:
                conn.close()
                raise
        self._conn = conn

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
        # Wipes what a deletion frees. Stale copies elsewhere go only with `scrub`'s rewrite.
        conn.execute("PRAGMA secure_delete=ON")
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

    def _delete_file_chunks(self, key: tuple[str, str]) -> None:
        first = True
        while True:
            ids = [
                r[0]
                for r in self._conn.execute(
                    "SELECT id FROM chunks WHERE source = ? AND relative_path = ? LIMIT ?",
                    (*key, _DELETE_BATCH_SIZE),
                ).fetchall()
            ]
            if not ids:
                if first:
                    for channel in self._channels:
                        channel.delete(self._conn, [])
                break
            first = False
            for channel in self._channels:
                channel.delete(self._conn, ids)
            placeholders = ",".join("?" for _ in ids)
            self._conn.execute(f"DELETE FROM chunks WHERE id IN ({placeholders})", ids)
            # After the delete, so inside its transaction.
            self._conn.execute("PRAGMA application_id = 0")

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
            self._delete_file_chunks(key)
            if sha256 is None:
                self._conn.execute("DELETE FROM files WHERE source = ? AND relative_path = ?", key)
                return
            self._conn.execute(
                "INSERT INTO files(source, relative_path, sha256) VALUES (?,?,?) "
                "ON CONFLICT(source, relative_path) DO UPDATE SET sha256 = excluded.sha256",
                (*key, sha256),
            )
            for position, (chunk, enc) in enumerate(zip(chunks, encoded, strict=True)):
                cur = self._conn.execute(
                    "INSERT INTO chunks(source, relative_path, page, heading_path, text, "
                    "ranking_text, source_spans, token_count, handle) VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        *key,
                        chunk.page,
                        chunk.heading_path,
                        chunk.text,
                        chunk.text,
                        "[]",
                        chunk.token_count,
                        passage_handle(*key, sha256, position, chunk.page, chunk.text),
                    ),
                )
                assert cur.lastrowid is not None
                for channel in self._channels:
                    channel.write(self._conn, cur.lastrowid, chunk.text, enc)

    def remove_files(self, files: Iterable[tuple[str, str]]) -> None:
        """Forget the (source, relative path) files, in one transaction, also a file whose
        passages were already deleted. Their words may stay in the file until `scrub`."""
        keys = list(files)
        if not keys:
            return
        with self._conn:
            for key in keys:
                self._delete_file_chunks(key)
                self._conn.execute("DELETE FROM files WHERE source = ? AND relative_path = ?", key)
            # Merges the full-text segments, which drops most of a deleted passage's words;
            # `scrub` rebuilds the index, which leaves none.
            self._conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('optimize')")

    def scrub(self) -> None:
        """After a removal, leave its text in none of the index's files: an index that is not
        marked clean gets its full-text index rebuilt from the passages and its file rewritten,
        then the log is emptied, which a reader that only reads never does. Raises when a step
        fails or a reader holds the log, and then leaves the mark as it was."""
        clean = self._conn.execute("PRAGMA application_id").fetchone()[0] == CLEAN
        if not clean:
            with self._conn:
                self._conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('rebuild')")
            self._conn.execute("VACUUM")
        if self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
            raise sqlite3.OperationalError("the log is in use")
        # Last: being cut off anywhere above leaves the index to be rewritten again.
        if not clean:
            self._conn.execute(f"PRAGMA application_id = {CLEAN}")

    def replace_staged(self, file: RagFile, path: Path) -> None:
        """Atomically swap one file's chunks and all channel entries from a closed SQLite spool."""
        sidecars = [Path(f"{path}{suffix}") for suffix in ("-wal", "-shm", "-journal")]
        for entry in (path, *sidecars):
            if is_link(entry):
                raise RepresentationMismatch(f"the spool entry {entry.name} is a symlink")
        spool_conn = sqlite3.connect(
            f"{path.absolute().as_uri()}?mode=ro", uri=True, check_same_thread=False
        )
        try:
            spool_conn.execute("PRAGMA busy_timeout=5000")
            spool_version = spool_conn.execute("PRAGMA user_version").fetchone()[0]
            if spool_version != SPOOL_SCHEMA_VERSION:
                raise ValueError(
                    f"unsupported spool schema version {spool_version} != {SPOOL_SCHEMA_VERSION}"
                )
            dim_row = spool_conn.execute(
                "SELECT value FROM spool_meta WHERE key = 'embedding_dim'"
            ).fetchone()
            if dim_row is None or dim_row[0] != str(EMBEDDING_DIM):
                raise ValueError("spool embedding dimension does not match index")

            key = (file.source, file.relative_path)
            spool_cur = spool_conn.execute(
                """SELECT page, heading_path, text, ranking_text, source_spans, token_count,
                          dense_blob, sparse_json
                   FROM staged_chunks
                   ORDER BY seq"""
            )
            with self._conn:
                self._delete_file_chunks(key)
                self._conn.execute(
                    "INSERT INTO files(source, relative_path, sha256) VALUES (?,?,?) "
                    "ON CONFLICT(source, relative_path) DO UPDATE SET sha256 = excluded.sha256",
                    (*key, file.sha256),
                )
                position = 0
                while batch := spool_cur.fetchmany(_STAGE_READ_BATCH_SIZE):
                    for (
                        page,
                        heading_path,
                        text,
                        ranking_text,
                        source_spans,
                        token_count,
                        dense_blob,
                        sparse_json,
                    ) in batch:
                        dense = deserialize_dense_blob(dense_blob)
                        sparse = deserialize_sparse_weights(sparse_json)
                        cur = self._conn.execute(
                            "INSERT INTO chunks(source, relative_path, page, heading_path, text, "
                            "ranking_text, source_spans, token_count, handle) "
                            "VALUES (?,?,?,?,?,?,?,?,?)",
                            (
                                *key,
                                page,
                                heading_path,
                                text,
                                ranking_text,
                                source_spans,
                                token_count,
                                passage_handle(*key, file.sha256, position, page, text),
                            ),
                        )
                        position += 1
                        assert cur.lastrowid is not None
                        enc: Encoded = (dense, sparse)
                        for channel in self._channels:
                            channel.write(self._conn, cur.lastrowid, ranking_text, enc)
        finally:
            spool_conn.close()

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
            f"""SELECT c.id, c.source, c.relative_path, c.page, c.heading_path, c.text, f.sha256,
                       c.handle
                FROM chunks c
                JOIN files f ON f.source = c.source AND f.relative_path = c.relative_path
                WHERE c.id IN ({placeholders})""",
            unique_ids,
        ).fetchall()
        return {
            cid: (s, p, RagChunk(page=pg, heading_path=hp, text=t, sha256=h, handle=ph))
            for cid, s, p, pg, hp, t, h, ph in rows
        }

    def ranking_texts(self, ids: list[int]) -> dict[int, str]:
        """Resolve chunk ids to their ranking_text inside the caller's snapshot."""
        unique_ids = list(dict.fromkeys(ids))
        if not unique_ids:
            return {}
        placeholders = ",".join("?" for _ in unique_ids)
        rows = self._conn.execute(
            f"SELECT id, ranking_text FROM chunks WHERE id IN ({placeholders})",
            unique_ids,
        ).fetchall()
        return {cid: rt for cid, rt in rows}

    def page_chunks(self, source: str, relative_path: str, page: int | None) -> list[RagChunk]:
        """Return chunks for one page (or the whole file when `page` is None), ordered by page
        then chunk id."""
        if page is not None and page > 2**63 - 1:
            return []  # Past every page SQLite can store or bind as an INTEGER.
        sql = """SELECT c.page, c.heading_path, c.text, f.sha256, c.handle
                 FROM chunks c
                 JOIN files f ON f.source = c.source AND f.relative_path = c.relative_path
                 WHERE c.source = ? AND c.relative_path = ?"""
        params: tuple[Any, ...] = (source, relative_path)
        if page is not None:
            sql += " AND c.page = ?"
            params = (source, relative_path, page)
        sql += " ORDER BY c.page, c.id"
        rows = self._conn.execute(sql, params).fetchall()
        return [
            RagChunk(page=pg, heading_path=hp, text=t, sha256=h, handle=ph)
            for pg, hp, t, h, ph in rows
        ]

    def passages(self, handles: list[str]) -> list[RagPassage]:
        """The passages of the current index that carry these handles; unknown ones are left out."""
        unique = list(dict.fromkeys(handles))
        if not unique:
            return []
        placeholders = ",".join("?" for _ in unique)
        rows = self._conn.execute(
            f"""SELECT c.handle, c.source, c.relative_path, f.sha256, c.page, c.heading_path,
                       c.text
                FROM chunks c
                JOIN files f ON f.source = c.source AND f.relative_path = c.relative_path
                WHERE c.handle IN ({placeholders})
                ORDER BY c.id""",
            unique,
        ).fetchall()
        return [
            RagPassage(
                handle=h, source=s, relative_path=p, sha256=sha, page=pg, heading_path=hp, text=t
            )
            for h, s, p, sha, pg, hp, t in rows
        ]

    def file_passages(self, source: str, relative_path: str, sha256: str) -> list[StoredPassage]:
        """One file's passages, ordered by page then chunk id, and none unless the index holds
        the file at revision `sha256`. One statement, so both are of one moment."""
        rows = self._conn.execute(
            """SELECT c.id, c.handle, c.page, c.heading_path, c.text, c.source_spans
               FROM chunks c
               JOIN files f ON f.source = c.source AND f.relative_path = c.relative_path
               WHERE c.source = ? AND c.relative_path = ? AND f.sha256 = ?
               ORDER BY c.page, c.id""",
            (source, relative_path, sha256),
        )
        return [
            StoredPassage(cid, handle, page, heading, text, deserialize_source_spans(spans))
            for cid, handle, page, heading, text, spans in rows
        ]

    def headings(self, source: str, prefix: str | None) -> list[RagFileHeadings]:
        """Each file of `source` at or under `prefix`, ordered by path, with its distinct page
        headings in order. A file without headings is listed too."""
        where, params = "f.source = ?", [source]
        if prefix is not None:
            # Equality, never LIKE: `_` and `%` in a name match only themselves.
            where += (
                " AND (f.relative_path = ? OR substr(f.relative_path, 1, length(?) + 1) = ? || '/')"
            )
            params += [prefix] * 3
        rows = self._conn.execute(
            f"""SELECT f.relative_path, f.sha256, c.page, c.heading_path
                FROM files f
                LEFT JOIN chunks c ON c.source = f.source AND c.relative_path = f.relative_path
                    AND c.heading_path != ''
                WHERE {where}
                ORDER BY f.relative_path, c.page, c.id""",
            params,
        )
        files: dict[tuple[str, str], dict[tuple[int | None, str], None]] = {}
        for relative_path, sha256, page, heading_path in rows:
            seen = files.setdefault((relative_path, sha256), {})
            if heading_path is not None:
                seen[page, heading_path] = None
        return [
            RagFileHeadings(
                relative_path=relative_path,
                sha256=sha256,
                headings=[RagHeading(page=page, heading_path=path) for page, path in seen],
            )
            for (relative_path, sha256), seen in files.items()
        ]

    def close(self) -> None:
        self._conn.close()
