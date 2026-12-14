"""Parent side of extraction: drive one warm worker per indexing run and map its replies
to specific causes.

Subprocess controls: argv exec (no shell), temp working directory, a wall-clock timeout
that restarts on every finished page, output size cap. A worker that crashes or times out is replaced before the next
file. Worker stderr goes to a file on disk, never an in-memory buffer, and only the tail
written during the current file is read."""

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Self, TypeGuard

from groundly_rag.document import DocumentKey, InvalidDocument
from groundly_rag.document_io import MAX_COMPRESSED_BYTES, read_document
from groundly_rag.extraction.extract_worker import (
    PROTOCOL_VERSION,
    validate_reader_id,
)
from groundly_rag.extraction.formats import IMAGE_SUFFIXES
from groundly_rag.pins import DEFAULT_READER, IngestionSettings, validate_ocr_lang

STDERR_TAIL_BYTES = 4096
MAX_EXTRACTION_JSON_BYTES = 200 * 1024 * 1024  # far beyond any real textbook
REAP_SECONDS = 5  # a worker given EOF or found dead gets this long to exit before a kill


@dataclass
class ChunkData:
    text: str
    heading_path: str | None
    page: int | None
    token_count: int


@dataclass
class Extraction:
    pages: int | None
    chunks: list[ChunkData]


class ExtractionFailure(Exception):
    """reason is user-facing and names the specific cause."""


class ModelUnavailable(Exception):
    """The worker couldn't load its model (uncached + offline, HF rate-limit, missing
    dep). Transient, not the document's fault — the pipeline retries, records no row."""


def _is_strict_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_chunk_dict(raw: object, *, expected_page: int | None = None) -> ChunkData:
    if not isinstance(raw, dict):
        raise ExtractionFailure("parser failed: malformed chunk entry")
    if set(raw) != {"text", "heading_path", "page", "token_count"}:
        raise ExtractionFailure("parser failed: unexpected chunk fields")
    text = raw["text"]
    heading_path = raw["heading_path"]
    page = raw["page"]
    token_count = raw["token_count"]
    if not isinstance(text, str):
        raise ExtractionFailure("parser failed: chunk text must be a string")
    if heading_path is not None and not isinstance(heading_path, str):
        raise ExtractionFailure("parser failed: chunk heading_path must be a string or null")
    if page is not None and (not _is_strict_int(page) or page <= 0):
        raise ExtractionFailure("parser failed: chunk page must be a positive integer or null")
    if expected_page is not None and page != expected_page:
        raise ExtractionFailure(
            f"parser failed: chunk page {page!r} does not match expected page {expected_page}"
        )
    if not _is_strict_int(token_count) or token_count < 0:
        raise ExtractionFailure("parser failed: chunk token_count must be a nonnegative integer")
    return ChunkData(
        text=text,
        heading_path=heading_path,
        page=page,
        token_count=token_count,
    )


def _read_json_output(out_json: Path) -> object:
    if out_json.is_symlink() or not out_json.is_file():
        raise ExtractionFailure("parser failed: worker produced no valid output")
    if out_json.stat().st_size > MAX_EXTRACTION_JSON_BYTES:
        raise ExtractionFailure("extraction output too large")
    try:
        raw_text = out_json.read_text(encoding="utf-8")
        return json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExtractionFailure(
            f"parser failed: extraction output was malformed JSON ({exc})"
        ) from None


def _parse_extraction_output(data: object) -> Extraction:
    if not isinstance(data, dict) or "pages" not in data or "chunks" not in data:
        raise ExtractionFailure("parser failed: malformed extraction output")
    pages = data["pages"]
    if pages is not None and (not _is_strict_int(pages) or pages <= 0):
        raise ExtractionFailure("parser failed: invalid extraction page count")
    raw_chunks = data["chunks"]
    if not isinstance(raw_chunks, list):
        raise ExtractionFailure("parser failed: extraction chunks must be a list")
    chunks = [_validate_chunk_dict(c) for c in raw_chunks]
    return Extraction(pages=pages, chunks=chunks)


def _stderr_tail(path: Path, start: int = 0) -> str:
    """The last non-empty line written to `path` at or after byte `start`."""
    with open(path, "rb") as f:
        f.seek(max(start, path.stat().st_size - STDERR_TAIL_BYTES))
        lines = [ln for ln in f.read().decode(errors="replace").strip().splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def _pump(stream: IO[str], replies: queue.Queue) -> None:
    """Every reply line onto `replies`, then None at EOF. A thread, because Windows has no
    select() on pipes."""
    with stream:
        for line in stream:
            replies.put(line)
    replies.put(None)


def _reap(proc: subprocess.Popen) -> int:
    """Wait for a worker that was told to stop or found dead; kill it if it lingers."""
    try:
        return proc.wait(timeout=REAP_SECONDS)
    except subprocess.TimeoutExpired:
        proc.kill()
        return proc.wait()


class SubprocessExtractor:
    """Extracts document content in a worker subprocess (Docling, RapidOCR), started on first
    use and kept for the run. Call close(), or use it as a context manager."""

    def __init__(
        self,
        settings: IngestionSettings | None = None,
        argv: list[str] | None = None,
        *,
        reader: str = DEFAULT_READER,
        docling: Path | None = None,
    ) -> None:
        settings = settings or IngestionSettings()
        self.timeout = settings.timeout_seconds
        self.max_image_pixels = settings.max_image_pixels
        self.max_pages = settings.max_pages
        self.max_file_size_mb = settings.max_file_size_mb
        self.reader = validate_reader_id(reader)
        self._docling = docling
        self.argv = argv or [
            sys.executable,
            "-m",
            "groundly_rag.extraction.extract_worker",
            "--serve",
        ]
        self._proc: subprocess.Popen | None = None
        self._tmp: tempfile.TemporaryDirectory | None = None
        self._replies: queue.Queue = queue.Queue()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _start(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        # image-pixel and page caps via env, read by the worker, never via the document
        # HF_DEACTIVATE_ASYNC_LOAD disables transformers/safetensors threaded loading, which
        # deadlocks on Python 3.14 in pyo3::sync::once_lock.
        env = {
            **os.environ,
            "GROUNDLY_MAX_IMAGE_PIXELS": str(int(self.max_image_pixels)),
            "GROUNDLY_MAX_PAGES": str(int(self.max_pages)),
            "HF_DEACTIVATE_ASYNC_LOAD": "1",
        }
        if self._docling is not None:
            env["HF_HUB_CACHE"] = str(self._docling)
            env["GROUNDLY_DOCLING"] = str(self._docling)
            env["HF_HUB_OFFLINE"] = "1"
            env["HF_HUB_DISABLE_TELEMETRY"] = "1"
        # Never let the worker turn on logging: this parent reads only the *last line* of
        # its stderr to name the failure cause, so a log line written after the cause
        # would silently replace it.
        env.pop("GROUNDLY_LOG_LEVEL", None)
        with open(tmp / "stderr.log", "wb") as stderr_file:
            self._proc = subprocess.Popen(
                self.argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr_file,
                cwd=tmp,
                env=env,
                text=True,
                bufsize=1,
            )
        self._replies = queue.Queue()
        threading.Thread(target=_pump, args=(self._proc.stdout, self._replies), daemon=True).start()

    def close(self) -> None:
        """End the worker (EOF, then a kill if it lingers) and remove its temp dir."""
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except OSError:  # a dead worker's pipe
                pass
            _reap(proc)
        if self._tmp is not None:
            self._tmp.cleanup()
            self._tmp = None

    def _build_request(
        self,
        in_path: str,
        out_path: Path,
        ocr_lang: str | None,
        *,
        reader: str,
        pages: list[int] | None,
        preview: bool,
        document_key: DocumentKey | None = None,
    ) -> tuple[dict[str, Any], bool]:
        use_v2 = preview or pages is not None or reader != DEFAULT_READER or document_key is not None
        request: dict[str, Any] = {
            "in": in_path,
            "out": str(out_path),
            "ocr_lang": ocr_lang,
        }
        if use_v2:
            request["v"] = PROTOCOL_VERSION
            request["reader"] = reader
            request["settings"] = {
                "max_image_pixels": self.max_image_pixels,
                "max_pages": self.max_pages,
            }
            if pages is not None:
                request["pages"] = pages
            if preview:
                request["preview"] = True
            if document_key is not None:
                request["mode"] = "document"
                request["key"] = document_key.to_dict()
        return request, use_v2

    @staticmethod
    def _parse_reply_line(line: str) -> dict[str, Any]:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            raise ExtractionFailure("parser failed: worker emitted malformed JSON") from None
        if not isinstance(msg, dict):
            raise ExtractionFailure("parser failed: worker emitted invalid protocol reply")
        return msg

    def _exchange(
        self,
        in_path: str,
        ocr_lang: str | None,
        *,
        reader: str = DEFAULT_READER,
        pages: list[int] | None = None,
        preview: bool = False,
        out_path: Path | None = None,
        document_key: DocumentKey | None = None,
    ) -> tuple[str, Path, int]:
        """Send one request; return the status, the worker's temp dir and the stderr
        offset the request started at. A dead, timed-out, or interrupted worker is reaped
        and cleaned before raising."""
        for attempt in range(2):
            if self._proc is not None and self._proc.poll() is not None:
                self.close()  # died while idle: it never saw this file
            if self._proc is None:
                self._start()
            proc, tmpdir = self._proc, self._tmp
            assert proc is not None and proc.stdin is not None and tmpdir is not None
            tmp = Path(tmpdir.name)
            dest = out_path if out_path is not None else (tmp / "extraction.json")
            dest.unlink(missing_ok=True)
            start = (tmp / "stderr.log").stat().st_size
            request, use_v2 = self._build_request(
                in_path,
                dest,
                ocr_lang,
                reader=reader,
                pages=pages,
                preview=preview,
                document_key=document_key,
            )
            paged = False  # a page line proves the worker read this request
            reply_msg: dict[str, Any] | None = None
            try:
                proc.stdin.write(json.dumps(request) + "\n")
                proc.stdin.flush()
                # the wait restarts on every finished page: the limit is per page, not per file
                while (line := self._replies.get(timeout=self.timeout)) is not None:
                    msg = self._parse_reply_line(line)
                    if "page" not in msg:
                        reply_msg = msg
                        break
                    page_no = msg["page"]
                    if not _is_strict_int(page_no) or page_no <= 0:
                        raise ExtractionFailure(
                            "parser failed: worker emitted invalid page progress"
                        )
                    paged = True
            except OSError:  # broken pipe: the worker is gone
                reply_msg = None
            except queue.Empty:
                proc.kill()
                self.close()
                raise ExtractionFailure(
                    f"extraction timed out — no page finished within {int(self.timeout)}s"
                ) from None
            except ExtractionFailure:
                proc.kill()
                self.close()
                raise
            except BaseException:
                proc.kill()
                self.close()
                raise
            if reply_msg is not None:
                status = reply_msg.get("status")
                if not isinstance(status, str):
                    proc.kill()
                    self.close()
                    raise ExtractionFailure("parser failed: worker reply missing status")
                if use_v2 and status == "ok" and reply_msg.get("v") != PROTOCOL_VERSION:
                    proc.kill()
                    self.close()
                    raise ExtractionFailure(
                        "worker does not support requested extraction protocol options"
                    )
                return status, tmp, start
            rc = _reap(proc)
            tail = _stderr_tail(tmp / "stderr.log", start)
            self.close()
            # A death with nothing said since this request may have happened before the
            # worker read it: resend once to a fresh worker. A file that kills workers
            # silently still fails on the second try.
            if tail or attempt or paged:
                raise ExtractionFailure(f"parser failed: {tail or f'exit code {rc}'}")
        raise AssertionError("unreachable: the second attempt returns or raises")

    def _check_file_size(self, path: Path) -> None:
        if self.max_file_size_mb:  # None/0 = no limit
            size_mb = path.stat().st_size / (1024 * 1024)
            if size_mb > self.max_file_size_mb:
                raise ExtractionFailure(
                    f"file too large — {size_mb:.0f} MB exceeds the {self.max_file_size_mb:.0f} MB "
                    "limit (raise it with: groundly config set ingestion.max_file_size_mb <MB>)"
                )

    @staticmethod
    def _raise_for_status(status: str, path: Path, tail: str) -> None:
        if status == "model_unavailable":
            raise ModelUnavailable(tail or "extractor model unavailable")
        if status == "input_too_large":
            raise ExtractionFailure(tail or "image too large to process")
        if status == "no_text":
            if path.suffix.lower() == ".pdf" or path.suffix.lower() in IMAGE_SUFFIXES:
                raise ExtractionFailure("no readable text — OCR found nothing to extract")
            raise ExtractionFailure("no extractable text")
        if status != "ok":
            raise ExtractionFailure(f"parser failed: {tail or 'the worker reported no cause'}")

    def _run_worker(
        self,
        path: Path,
        ocr_lang: str | None,
        *,
        reader: str,
        pages: list[int] | None,
        preview: bool,
    ) -> object:
        self._check_file_size(path)
        # resolved: the worker's cwd is its temp dir
        status, tmp, start = self._exchange(
            str(path.resolve()),
            ocr_lang,
            reader=reader,
            pages=pages,
            preview=preview,
        )
        out_json = tmp / "extraction.json"
        tail = _stderr_tail(tmp / "stderr.log", start)
        if status != "ok":
            out_json.unlink(missing_ok=True)
        self._raise_for_status(status, path, tail)

        try:
            return _read_json_output(out_json)
        except ExtractionFailure:
            self.close()
            raise
        finally:
            out_json.unlink(missing_ok=True)

    def extract_document(self, path: Path, key: DocumentKey, output: Path) -> None:
        """Extract `path` in the isolated child into the compressed document stream at `output`."""
        if output.is_symlink():
            raise ExtractionFailure("refusing to write extraction output through a symlink")
        active_reader = validate_reader_id(key.adapter)
        raw_lang = key.settings.get("ocr_lang")
        if raw_lang is not None:
            if not isinstance(raw_lang, str):
                raise ValueError("ocr_lang must be a string or null")
            validate_ocr_lang(raw_lang)
        self._check_file_size(path)
        dest = output.resolve()
        try:
            status, tmp, start = self._exchange(
                str(path.resolve()),
                raw_lang,
                reader=active_reader,
                out_path=dest,
                document_key=key,
            )
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
        tail = _stderr_tail(tmp / "stderr.log", start)
        if status != "ok":
            dest.unlink(missing_ok=True)
        self._raise_for_status(status, path, tail)

        if dest.is_symlink() or not dest.is_file():
            dest.unlink(missing_ok=True)
            self.close()
            raise ExtractionFailure("parser failed: worker produced no valid output")
        if dest.stat().st_size > MAX_COMPRESSED_BYTES:
            dest.unlink(missing_ok=True)
            self.close()
            raise ExtractionFailure("extraction output too large")
        try:
            with dest.open("rb") as f:
                for _ in read_document(f, expected=key):
                    pass
        except InvalidDocument as exc:
            dest.unlink(missing_ok=True)
            self.close()
            raise ExtractionFailure(f"parser failed: {exc}") from None

    def extract(
        self,
        path: Path,
        ocr_lang: str | None = None,
        *,
        reader: str | None = None,
    ) -> Extraction:
        active_reader = validate_reader_id(self.reader if reader is None else reader)
        if ocr_lang is not None:
            validate_ocr_lang(ocr_lang)
        data = self._run_worker(path, ocr_lang, reader=active_reader, pages=None, preview=False)
        try:
            return _parse_extraction_output(data)
        except ExtractionFailure:
            self.close()
            raise
