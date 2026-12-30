"""Hand-built bundles for tests: a zip written entry by entry, and one small consistent bundle."""

import contextlib
import dataclasses
import hashlib
import json
import os
import threading
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import pytest
from groundly_rag.embedder import HashEmbedder
from groundly_rag.index_store import passage_handle
from groundly_rag.pins import EMBEDDING_DIM, EMBEDDING_MODEL, HF_REVISION
from groundly_server.modules.sharing import (
    DATA_ENTRIES,
    PARTS,
    REPRESENTATION_KIND,
    BundleFile,
    BundleManifest,
    Entry,
    Pin,
    manifest_bytes,
)
from groundly_server.modules.subjects import Manifest
from groundly_server.modules.subjects.adapters import FileRegistry

SOURCE, PATH = "lectures", "unit1/processes.pdf"
FILE = b"%PDF-1.4 a course file\n"
SHA = hashlib.sha256(FILE).hexdigest()
TEXTS = (
    "round robin gives each process a fixed time quantum",
    "a deadlock needs mutual exclusion and circular wait",
    "a page fault loads the page that is not resident",
)
PAGES = 3


def write_bundle(
    path: Path,
    manifest: BundleManifest,
    data: dict[str, bytes],
    extra: Callable[[zipfile.ZipFile], None] | None = None,
) -> Path:
    """`bundle.json`, then `data` by entry name as given: nothing is checked, so a test can
    build a bundle that lies. `extra` adds what a plain entry cannot say."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("bundle.json", manifest_bytes(manifest))
        for name, content in data.items():
            bundle.writestr(name, content)
        if extra is not None:
            extra(bundle)
    return path


def _jsonl(*rows: dict) -> bytes:
    return b"".join(
        json.dumps(row, sort_keys=True, ensure_ascii=False).encode() + b"\n" for row in rows
    )


def _handle(position: int) -> str:
    return passage_handle(SOURCE, PATH, SHA, position, position + 1, TEXTS[position])


def _passages() -> dict[str, bytes]:
    encoded = HashEmbedder().encode(list(TEXTS))
    lines = [
        {
            "source": SOURCE,
            "relative_path": PATH,
            "sha256": SHA,
            "position": position,
            "page": position + 1,
            "heading_path": "Unit 1",
            "text": text,
            "ranking_text": f"Unit 1\n{text}",
            "source_spans": [],
            "token_count": len(text.split()),
            "sparse": sorted(sparse.items()),
        }
        for position, (text, (_, sparse)) in enumerate(zip(TEXTS, encoded, strict=True))
    ]
    vectors = b"".join(np.asarray(dense, dtype="<f4").tobytes() for dense, _ in encoded)
    return {"index/passages.jsonl": _jsonl(*lines), "index/vectors.f32": vectors}


def _evidence(position: int) -> dict:
    return {
        "handle": _handle(position),
        "source": SOURCE,
        "relative_path": PATH,
        "sha256": SHA,
        "page": position + 1,
        "heading_path": "Unit 1",
        "text": TEXTS[position],
        "profile": "topic",
        "created_at": "2026-12-01T10:00:00+00:00",
        "confirmation": None,
    }


def _topic(id: int, parent_id: int | None, title: str, cites: int) -> dict:
    return {
        "id": id,
        "parent_id": parent_id,
        "position": 0,
        "title": title,
        "summary": f"About {title.lower()}.",
        "evidence": [{"handle": _handle(cites), "score": 1.5}],
    }


def _data() -> dict[str, bytes]:
    """One big topic, one subtopic with one question."""
    question = {
        "id": 1,
        "topic_id": 2,
        "kind": "single",
        "stem": "What does a page fault load?",
        "code": None,
        "reference_answer": None,
        "created_at": "2026-12-01T10:00:00+00:00",
        "options": [{"text": "the page", "correct": True}, {"text": "nothing", "correct": False}],
        "evidence": [_handle(2)],
    }
    return _passages() | {
        "map/topics.jsonl": _jsonl(
            {"highest_id": 2},
            _topic(1, None, "Scheduling", 0),
            _topic(2, 1, "Deadlocks", 1),
        ),
        "map/evidence.jsonl": _jsonl(_evidence(0), _evidence(1)),
        "questions/questions.jsonl": _jsonl({"highest_id": 1}, question),
        "questions/evidence.jsonl": _jsonl(_evidence(2)),
    }


def sound_bundle(tmp_path: Path, **changes) -> Path:
    """A bundle import accepts, of one file, three passages, two topics and one question, with
    the stub embedder's vectors. `changes` replace fields of its manifest; the entries written
    are those of the manifest's parts."""
    data = _data()
    parts = changes.get("parts", PARTS)
    entries = [name for part in parts for name in DATA_ENTRIES.get(part, ())]
    manifest = BundleManifest(
        subject="apd",
        title="Parallel algorithms",
        parts=parts,
        files=(BundleFile(SOURCE, PATH, SHA, len(FILE), PAGES),),
        entries=tuple(
            Entry(name, hashlib.sha256(data[name]).hexdigest(), len(data[name])) for name in entries
        ),
        pin=Pin(EMBEDDING_MODEL, HF_REVISION, EMBEDDING_DIM) if "index" in parts else None,
        representation="default" if "index" in parts else None,
        representation_kind=REPRESENTATION_KIND if "index" in parts else None,
        passages=len(TEXTS) if "index" in parts else 0,
        topics=2 if "map" in parts else 0,
        questions=1 if "questions" in parts else 0,
        written_at="2026-12-01T10:00:00+00:00",
        groundly_version="2.0.0",
    )
    manifest = dataclasses.replace(manifest, **changes)
    content = {name: data[name] for name in entries}
    if "materials" in manifest.parts:
        content[f"materials/{SOURCE}/{PATH}"] = FILE
    return write_bundle(tmp_path / f"{manifest.subject[:80]}.groundly", manifest, content)


needs_pipes = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes in folders")


@contextlib.contextmanager
def named_pipe(path: Path) -> Iterator[threading.Event]:
    """A named pipe at `path`, which nobody writes to: whoever opens it to read waits. After 5 s
    such a wait is ended, and the event is set, so that a test fails instead of hanging."""
    waited = threading.Event()
    os.mkfifo(path)

    def end_the_wait() -> None:
        waited.set()
        os.close(os.open(path, os.O_RDWR))

    timer = threading.Timer(5, end_the_wait)
    timer.start()
    try:
        yield waited
    finally:
        timer.cancel()


class CaseTellingRegistry(FileRegistry):
    """Finds a subject by its exact name only, as a disk that tells case apart does."""

    def manifest(self, subject: str) -> Manifest | None:
        root = self.home / "subjects"
        if not root.is_dir() or subject not in os.listdir(root):
            return None
        return super().manifest(subject)
