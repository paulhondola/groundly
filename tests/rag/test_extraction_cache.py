"""Tests for subject-scoped verified extraction cache and pipeline reuse."""

from __future__ import annotations

import hashlib
import io
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from groundly_contracts.rag import RagFile, RagFileOutcome, RagIndexRequest
from groundly_rag.chunking import FixedChunker, StructuralChunker
from groundly_rag.document import (
    DOCUMENT_SCHEMA_VERSION,
    Block,
    DocumentKey,
    Locator,
    Page,
)
from groundly_rag.document_io import read_document, write_document
from groundly_rag.embedder import BgeM3, HashEmbedder
from groundly_rag.extraction.extract import SubprocessExtractor
from groundly_rag.extraction_cache import (
    CacheCorruptionError,
    CacheUnsafePathError,
    CacheWriteError,
    ExtractionCache,
)
from groundly_rag.index_store import IndexStore
from groundly_rag.models.catalog import catalog
from groundly_rag.models.store import ModelMissing, ModelStore
from groundly_rag.pipeline import IndexPipeline, OfflineTokenizer
from groundly_rag.presets import BuiltWith


class _CountingExtractor(SubprocessExtractor):
    def __init__(self, *args, on_start, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._on_start = on_start

    def _start(self) -> None:
        self._on_start()
        super()._start()


def _write_echo_worker(tmp_path: Path) -> list[str]:
    worker = tmp_path / "echo_worker.py"
    worker.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "from groundly_rag.document import Block, Locator, Page\n"
        "from groundly_rag.document_io import _parse_key, write_document\n"
        "from groundly_rag.lifeline import parent_requests\n"
        "for line in parent_requests(sys.stdin):\n"
        "    req = json.loads(line)\n"
        "    text = Path(req['in']).read_text(encoding='utf-8').strip()\n"
        "    doc_key = _parse_key(req['key'])\n"
        "    pages = [Page(ordinal=0, physical_page=1, blocks=(Block(\n"
        "        kind='paragraph', text=text, heading_path=(), order=0,\n"
        "        locator=Locator(page=1),\n"
        "    ),))]\n"
        "    with Path(req['out']).open('wb') as fh:\n"
        "        write_document(fh, doc_key, pages)\n"
        "    sys.stdout.write(json.dumps({'status': 'ok', 'v': req.get('v')}) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )
    return [os.sys.executable, str(worker)]


STUB_WORKER = [
    os.sys.executable,
    str(Path(__file__).resolve().parent / "stub_worker.py"),
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_key(
    *,
    source: str = "lec",
    relative_path: str = "notes.md",
    source_sha256: str = "a" * 64,
    adapter: str = "docling",
    adapter_version: str = "1.0.0",
    model_revisions: dict[str, str] | None = None,
    fmt: str = "md",
    ocr_lang: str | None = None,
    schema: int = DOCUMENT_SCHEMA_VERSION,
) -> DocumentKey:
    return DocumentKey(
        source=source,
        relative_path=relative_path,
        source_sha256=source_sha256,
        adapter=adapter,
        adapter_version=adapter_version,
        model_revisions=model_revisions or {"docling-layout": "rev1"},
        format=fmt,
        settings={"ocr_lang": ocr_lang, "max_pages": 500, "max_image_pixels": 40_000_000},
        schema=schema,
    )


def _sample_stream(key: DocumentKey, text: str = "Verified page content.") -> io.BytesIO:
    buf = io.BytesIO()
    pages = [
        Page(
            ordinal=0,
            physical_page=1,
            blocks=(
                Block(
                    kind="heading",
                    text="Section 1",
                    heading_path=("Section 1",),
                    order=0,
                    locator=Locator(page=1),
                ),
                Block(
                    kind="text",
                    text=text,
                    heading_path=("Section 1",),
                    order=1,
                    locator=Locator(page=1),
                ),
            ),
        )
    ]
    write_document(buf, key, pages)
    buf.seek(0)
    return buf


def _make_installed_models(models_root: Path) -> ModelStore:
    specs = catalog(mlx=False)
    for spec in specs.values():
        (models_root / spec.name / spec.folder).mkdir(parents=True, exist_ok=True)
    return ModelStore(models_root, specs, [])


def _dump_index(db_path: Path) -> list[tuple]:
    store = IndexStore(db_path, read_only=True)
    try:
        rows = store._conn.execute(
            "SELECT source, relative_path, page, heading_path, text, ranking_text, "
            "source_spans, token_count FROM chunks ORDER BY id"
        ).fetchall()
        files = store._conn.execute(
            "SELECT source, relative_path, sha256 FROM files ORDER BY source, relative_path"
        ).fetchall()
        return [tuple(r) for r in rows] + [tuple(f) for f in files]
    finally:
        store.close()


def test_extraction_cache_open_miss_hit_and_corruption(tmp_path: Path) -> None:
    cache_root = tmp_path / "subjects" / "os" / "extraction-cache"
    cache = ExtractionCache(cache_root)
    key = _make_key()

    with cache.open(key) as hit:
        assert hit is None

    stream = _sample_stream(key)
    cache.publish(key, stream)

    digest = key.digest()
    expected_path = cache_root / digest[:2] / f"{digest}.jsonl.zst"
    assert expected_path.is_file()

    with cache.open(key) as hit:
        assert hit is not None
        assert hit.tell() == 0
        pages = list(read_document(hit, expected=key))
        assert len(pages) == 1
        assert pages[0].blocks[1].text == "Verified page content."

    # Truncating the cached entry must raise CacheCorruptionError, not return None.
    raw = expected_path.read_bytes()
    expected_path.write_bytes(raw[: len(raw) // 2])
    with pytest.raises(CacheCorruptionError), cache.open(key):
        pass


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows filesystem ACLs")
def test_windows_cache_maintenance_refuses_inherited_bucket_acl(tmp_path: Path) -> None:
    cache = ExtractionCache(tmp_path / "subjects" / "os" / "extraction-cache")
    key = _make_key()
    cache.publish(key, _sample_stream(key))
    other_prefix = "00" if key.digest()[:2] != "00" else "01"
    unsafe_bucket = cache.root / other_prefix
    unsafe_bucket.mkdir()
    abandoned = unsafe_bucket / (".tmp-" + "a" * 32 + ".jsonl.zst")
    abandoned.write_bytes(b"outside the cache trust boundary")

    assert cache.prune([], []) == ["cache_unsafe_path"]
    with pytest.raises(CacheUnsafePathError, match="storage directory is not private"):
        cache.usage()
    cleared, _, failure = cache.clear()
    assert cleared == 1
    assert failure == "refused unsafe bucket in extraction cache"
    assert abandoned.read_bytes() == b"outside the cache trust boundary"


def test_maintenance_reaps_abandoned_publications_without_touching_other_data(tmp_path: Path):
    cache = ExtractionCache(tmp_path / "subjects/os/extraction-cache")
    key = _make_key()
    cache.publish(key, _sample_stream(key))
    digest = key.digest()
    bucket = cache.root / digest[:2]
    live = bucket / f"{digest}.jsonl.zst"
    abandoned = bucket / (".tmp-" + "a" * 32 + ".jsonl.zst")
    abandoned.touch(mode=0o600)
    foreign = bucket / ".tmp-user-data"
    foreign.write_bytes(b"keep")
    foreign_document = bucket / "foreign.jsonl.zst"
    foreign_document.write_bytes(b"keep")
    foreign_bucket = cache.root / "zz"
    foreign_bucket.mkdir()
    foreign_temp = foreign_bucket / abandoned.name
    foreign_temp.touch(mode=0o600)

    assert cache.prune([], []) == []
    assert not abandoned.exists()
    assert live.exists()
    assert foreign.read_bytes() == b"keep"
    assert foreign_temp.exists()

    abandoned.touch(mode=0o600)
    live_size = live.stat().st_size
    assert cache.clear() == (1, live_size, None)
    assert not abandoned.exists()
    assert foreign.read_bytes() == b"keep"
    assert foreign_document.read_bytes() == b"keep"
    assert foreign_temp.exists()


def test_maintenance_does_not_remove_temporary_file_during_publication(tmp_path: Path):
    cache = ExtractionCache(tmp_path / "subjects/os/extraction-cache")
    key = _make_key()
    writing, release = threading.Event(), threading.Event()

    class _PausedStream(io.BytesIO):
        def read(self, size: int = -1) -> bytes:
            writing.set()
            assert release.wait(5)
            return super().read(size)

    with ThreadPoolExecutor(max_workers=1) as executor:
        publish = executor.submit(cache.publish, key, _PausedStream(_sample_stream(key).getvalue()))
        try:
            assert writing.wait(5)
            [temp] = cache.root.glob("*/.tmp-*.jsonl.zst")
            assert cache.prune([], []) == []
            assert cache.clear()[2] == "cache publication is in progress"
            assert temp.exists()
        finally:
            release.set()
        publish.result(timeout=5)
    with cache.open(key) as hit:
        assert hit is not None


def test_hit_rebuild_does_not_parse(tmp_path: Path) -> None:
    home = tmp_path / "home"
    models = _make_installed_models(home / "models")
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    notes = corpus / "notes.md"
    notes.write_text("# Memory\n\nVirtual memory maps pages to frames.\n", encoding="utf-8")

    file_item = RagFile(
        source="lec",
        path=str(notes),
        relative_path="notes.md",
        sha256=_sha256(notes),
    )
    req = RagIndexRequest(
        representation="default", subject="os", operation="op-cold001", files=[file_item]
    )
    cache = ExtractionCache(home / "subjects" / "os" / "extraction-cache")
    chunker = StructuralChunker(OfflineTokenizer())

    child_starts = 0
    echo_argv = _write_echo_worker(tmp_path)

    def _inc() -> None:
        nonlocal child_starts
        child_starts += 1

    def counting_factory() -> SubprocessExtractor:
        return _CountingExtractor(argv=echo_argv, on_start=_inc)

    index_db = home / "subjects" / "os" / "representations" / "default" / "index.db"
    store1 = IndexStore(index_db)
    pipeline1 = IndexPipeline(
        staging_root=home / "staging",
        store=store1,
        embedder=HashEmbedder(),
        chunker=chunker,
        extractor_argv=echo_argv,
        extractor_factory=counting_factory,
        cache=cache,
        models=models,
    )
    outcomes1 = [e for e in pipeline1.run(req, threading.Event()) if isinstance(e, RagFileOutcome)]
    store1.close()
    assert len(outcomes1) == 1
    assert outcomes1[0].status == "indexed"
    assert child_starts == 1
    cold_snapshot = _dump_index(index_db)

    # Remove index.db completely so rebuild has an absent index.
    index_db.unlink()
    assert not index_db.exists()

    child_starts = 0
    store2 = IndexStore(index_db)
    req2 = RagIndexRequest(
        representation="default", subject="os", operation="op-warm001", files=[file_item]
    )
    pipeline2 = IndexPipeline(
        staging_root=home / "staging",
        store=store2,
        embedder=HashEmbedder(),
        chunker=chunker,
        extractor_argv=echo_argv,
        extractor_factory=counting_factory,
        cache=cache,
        models=models,
    )
    outcomes2 = [e for e in pipeline2.run(req2, threading.Event()) if isinstance(e, RagFileOutcome)]
    store2.close()
    assert len(outcomes2) == 1
    assert outcomes2[0].status == "indexed"
    assert child_starts == 0
    assert _dump_index(index_db) == cold_snapshot


@pytest.mark.parametrize("missing_model", ["bge-m3", "docling"])
def test_preflight_checks_models_before_nonempty_work_even_on_hits(
    tmp_path: Path, missing_model: str
) -> None:
    home = tmp_path / "home"
    models = _make_installed_models(home / "models")
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    notes = corpus / "notes.md"
    notes.write_text("# Paging\n\nPage tables translate addresses.\n", encoding="utf-8")

    file_item = RagFile(
        source="lec",
        path=str(notes),
        relative_path="notes.md",
        sha256=_sha256(notes),
    )
    cache = ExtractionCache(home / "subjects" / "os" / "extraction-cache")
    chunker = StructuralChunker(OfflineTokenizer())
    index_db = home / "subjects" / "os" / "representations" / "default" / "index.db"

    # Warm the cache first.
    store1 = IndexStore(index_db)
    p1 = IndexPipeline(
        staging_root=home / "staging",
        store=store1,
        embedder=HashEmbedder(),
        chunker=chunker,
        extractor_argv=STUB_WORKER,
        cache=cache,
    )
    list(
        p1.run(
            RagIndexRequest(
                representation="default", subject="os", operation="op-warm001", files=[file_item]
            ),
            threading.Event(),
        )
    )
    store1.close()

    # Remove the required model folder.
    spec = catalog(mlx=False)[missing_model]
    (home / "models" / spec.name / spec.folder).rmdir()

    child_starts = 0

    def _inc() -> None:
        nonlocal child_starts
        child_starts += 1

    def counting_factory() -> SubprocessExtractor:
        return _CountingExtractor(argv=STUB_WORKER, on_start=_inc)

    store2 = IndexStore(index_db)
    embedder = BgeM3(models) if missing_model == "bge-m3" else HashEmbedder()
    p2 = IndexPipeline(
        staging_root=home / "staging",
        store=store2,
        embedder=embedder,
        chunker=chunker,
        extractor_argv=None if missing_model == "docling" else STUB_WORKER,
        extractor_factory=counting_factory,
        cache=cache,
        models=models,
    )
    try:
        # Empty work list must not fail preflight.
        list(
            p2.run(
                RagIndexRequest(
                    representation="default", subject="os", operation="op-empty01", files=[]
                ),
                threading.Event(),
            )
        )
        # Nonempty work list must fail before any file outcome even on a cache hit.
        with pytest.raises(ModelMissing, match=missing_model):
            list(
                p2.run(
                    RagIndexRequest(
                        representation="default",
                        subject="os",
                        operation="op-hit0001",
                        files=[file_item],
                    ),
                    threading.Event(),
                )
            )
        assert child_starts == 0
    finally:
        store2.close()


@pytest.mark.parametrize("mode", ["truncate", "changed_payload", "path_swap"])
def test_corruption_or_replacement(tmp_path: Path, mode: str) -> None:
    home = tmp_path / "home"
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    original_text = "# Scheduling\n\nRound robin gives each runnable task a time slice.\n"
    notes = corpus / "notes.md"
    notes.write_text(original_text, encoding="utf-8")

    file_item = RagFile(
        source="lec",
        path=str(notes),
        relative_path="notes.md",
        sha256=_sha256(notes),
    )
    cache_root = home / "subjects" / "os" / "extraction-cache"
    cache = ExtractionCache(cache_root)
    chunker = StructuralChunker(OfflineTokenizer())
    index_db = home / "subjects" / "os" / "representations" / "default" / "index.db"

    child_starts = 0
    echo_argv = _write_echo_worker(tmp_path)

    def _inc() -> None:
        nonlocal child_starts
        child_starts += 1

    def counting_factory() -> SubprocessExtractor:
        return _CountingExtractor(argv=echo_argv, on_start=_inc)

    store1 = IndexStore(index_db)
    p1 = IndexPipeline(
        staging_root=home / "staging",
        store=store1,
        embedder=HashEmbedder(),
        chunker=chunker,
        extractor_argv=echo_argv,
        extractor_factory=counting_factory,
        cache=cache,
    )
    list(
        p1.run(
            RagIndexRequest(
                representation="default", subject="os", operation="op-corr001", files=[file_item]
            ),
            threading.Event(),
        )
    )
    original = "\n".join(
        r[0] for r in store1._conn.execute("SELECT text FROM chunks ORDER BY id").fetchall()
    )
    store1.close()
    assert child_starts == 1

    cached_files = list(cache_root.rglob("*.jsonl.zst"))
    assert len(cached_files) == 1
    cached_file = cached_files[0]

    if mode == "truncate":
        raw = cached_file.read_bytes()
        cached_file.write_bytes(raw[:16])
    elif mode == "changed_payload":
        raw = bytearray(cached_file.read_bytes())
        raw[-5] ^= 0xFF
        cached_file.write_bytes(bytes(raw))
    elif mode == "path_swap":
        other_key = _make_key(source="other", relative_path="other.md")
        cached_file.write_bytes(_sample_stream(other_key, text="Swapped content").read())

    index_db.unlink()
    child_starts = 0
    store2 = IndexStore(index_db)
    p2 = IndexPipeline(
        staging_root=home / "staging",
        store=store2,
        embedder=HashEmbedder(),
        chunker=chunker,
        extractor_argv=echo_argv,
        extractor_factory=counting_factory,
        cache=cache,
    )
    outcomes = [
        e
        for e in p2.run(
            RagIndexRequest(
                representation="default", subject="os", operation="op-corr002", files=[file_item]
            ),
            threading.Event(),
        )
        if isinstance(e, RagFileOutcome)
    ]
    assert outcomes[0].status == "indexed"
    assert child_starts == 1
    recovered_text = "\n".join(
        r[0] for r in store2._conn.execute("SELECT text FROM chunks ORDER BY id").fetchall()
    )
    store2.close()
    assert recovered_text == original


def test_never_downgrade_invalid_fresh_output(tmp_path: Path) -> None:
    home = tmp_path / "home"
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    notes = corpus / "notes.md"
    notes.write_text("# Locks\n\nMutexes serialize critical sections.\n", encoding="utf-8")

    bad_worker = tmp_path / "bad_worker.py"
    bad_worker.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "from groundly_rag.lifeline import parent_requests\n"
        "for line in parent_requests(sys.stdin):\n"
        "    req = json.loads(line)\n"
        "    Path(req['out']).write_bytes(b'not-a-valid-zstd-stream')\n"
        "    sys.stdout.write(json.dumps({'status': 'ok', 'v': req.get('v')}) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )

    file_item = RagFile(
        source="lec",
        path=str(notes),
        relative_path="notes.md",
        sha256=_sha256(notes),
    )
    cache = ExtractionCache(home / "subjects" / "os" / "extraction-cache")
    store = IndexStore(home / "subjects" / "os" / "representations" / "default" / "index.db")
    p = IndexPipeline(
        staging_root=home / "staging",
        store=store,
        embedder=HashEmbedder(),
        chunker=StructuralChunker(OfflineTokenizer()),
        extractor_argv=[os.sys.executable, str(bad_worker)],
        cache=cache,
    )
    outcomes = [
        e
        for e in p.run(
            RagIndexRequest(
                representation="default", subject="os", operation="op-bad0001", files=[file_item]
            ),
            threading.Event(),
        )
        if isinstance(e, RagFileOutcome)
    ]
    store.close()
    assert outcomes[0].status == "failed"
    assert not list((home / "subjects" / "os" / "extraction-cache").rglob("*.jsonl.zst"))


def test_cache_key_isolation_and_invalidation(tmp_path: Path) -> None:
    home = tmp_path / "home"
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    notes = corpus / "notes.md"
    notes.write_text("# Threads\n\nThreads share an address space.\n", encoding="utf-8")
    sha = _sha256(notes)

    cache_a = ExtractionCache(home / "subjects" / "subj-a" / "extraction-cache")
    cache_b = ExtractionCache(home / "subjects" / "subj-b" / "extraction-cache")

    base_key = _make_key(source="lec", relative_path="notes.md", source_sha256=sha)
    cache_a.publish(base_key, _sample_stream(base_key))

    # Different subject does not hit.
    with cache_b.open(base_key) as hit:
        assert hit is None

    # Same file name in a second source does not hit.
    with cache_a.open(_make_key(source="lab", relative_path="notes.md", source_sha256=sha)) as hit:
        assert hit is None

    # Changed revision, language, adapter, adapter_version, model, schema all miss.
    variants = [
        _make_key(source="lec", relative_path="notes.md", source_sha256="b" * 64),
        _make_key(source="lec", relative_path="notes.md", source_sha256=sha, ocr_lang="deu"),
        _make_key(source="lec", relative_path="notes.md", source_sha256=sha, adapter="mineru"),
        _make_key(
            source="lec", relative_path="notes.md", source_sha256=sha, adapter_version="2.0.0"
        ),
        _make_key(
            source="lec",
            relative_path="notes.md",
            source_sha256=sha,
            model_revisions={"docling-layout": "rev2"},
        ),
        _make_key(source="lec", relative_path="notes.md", source_sha256=sha, schema=2),
    ]
    for variant in variants:
        with cache_a.open(variant) as hit:
            assert hit is None


def test_cache_write_denial_preserves_staging_and_indexes(tmp_path: Path) -> None:
    home = tmp_path / "home"
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    notes = corpus / "notes.md"
    notes.write_text("# Signals\n\nSignals notify processes asynchronously.\n", encoding="utf-8")

    cache_root = home / "subjects" / "os" / "extraction-cache"
    cache_root.mkdir(parents=True)
    cache_root.chmod(0o500)

    try:
        file_item = RagFile(
            source="lec",
            path=str(notes),
            relative_path="notes.md",
            sha256=_sha256(notes),
        )
        index_db = home / "subjects" / "os" / "representations" / "default" / "index.db"
        store = IndexStore(index_db)
        p = IndexPipeline(
            staging_root=home / "staging",
            store=store,
            embedder=HashEmbedder(),
            chunker=StructuralChunker(OfflineTokenizer()),
            extractor_argv=STUB_WORKER,
            cache=ExtractionCache(cache_root),
        )
        outcomes = [
            e
            for e in p.run(
                RagIndexRequest(
                    representation="default",
                    subject="os",
                    operation="op-ro00001",
                    files=[file_item],
                ),
                threading.Event(),
            )
            if isinstance(e, RagFileOutcome)
        ]
        assert outcomes[0].status == "indexed"
        assert store.indexed()[0].sha256 == file_item.sha256
        store.close()
    finally:
        cache_root.chmod(0o700)

    # Also verify ExtractionCache.publish raises CacheWriteError directly when denied.
    cache_root.chmod(0o500)
    try:
        key = _make_key()
        with pytest.raises(CacheWriteError):
            ExtractionCache(cache_root).publish(key, _sample_stream(key))
    finally:
        cache_root.chmod(0o700)


def test_final_source_mismatch_on_cache_hit(tmp_path: Path) -> None:
    home = tmp_path / "home"
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    notes = corpus / "notes.md"
    notes.write_text("# Pipes\n\nPipes connect stdout to stdin.\n", encoding="utf-8")
    original_sha = _sha256(notes)

    file_item = RagFile(
        source="lec",
        path=str(notes),
        relative_path="notes.md",
        sha256=original_sha,
    )
    cache = ExtractionCache(home / "subjects" / "os" / "extraction-cache")
    chunker = StructuralChunker(OfflineTokenizer())
    index_db = home / "subjects" / "os" / "representations" / "default" / "index.db"

    # Populate cache.
    store1 = IndexStore(index_db)
    p1 = IndexPipeline(
        staging_root=home / "staging",
        store=store1,
        embedder=HashEmbedder(),
        chunker=chunker,
        extractor_argv=STUB_WORKER,
        cache=cache,
    )
    list(
        p1.run(
            RagIndexRequest(
                representation="default", subject="os", operation="op-mism001", files=[file_item]
            ),
            threading.Event(),
        )
    )
    store1.close()

    # Mutate source file after scan, then rebuild from cache.
    notes.write_text("# Pipes\n\nMutated after scan.\n", encoding="utf-8")
    index_db.unlink()
    store2 = IndexStore(index_db)
    p2 = IndexPipeline(
        staging_root=home / "staging",
        store=store2,
        embedder=HashEmbedder(),
        chunker=chunker,
        extractor_argv=STUB_WORKER,
        cache=cache,
    )
    outcomes = [
        e
        for e in p2.run(
            RagIndexRequest(
                representation="default", subject="os", operation="op-mism002", files=[file_item]
            ),
            threading.Event(),
        )
        if isinstance(e, RagFileOutcome)
    ]
    assert outcomes[0].status == "failed"
    assert "changed after the scan" in (outcomes[0].error or "")
    assert store2.indexed() == []
    store2.close()


def test_two_indexes_one_extraction(tmp_path: Path) -> None:
    from bench.retrieval.rebuild import rebuild

    home = tmp_path / "home"
    models = _make_installed_models(home / "models")
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    notes = corpus / "notes.md"
    notes.write_text(
        "# Virtual Memory\n\n" + " ".join(f"frame{i}" for i in range(120)) + "\n",
        encoding="utf-8",
    )
    sha = _sha256(notes)
    file_item = RagFile(
        source="lec",
        path=str(notes),
        relative_path="notes.md",
        sha256=sha,
    )

    extractions = 0
    echo_argv = _write_echo_worker(tmp_path)

    def _inc() -> None:
        nonlocal extractions
        extractions += 1

    def counting_factory() -> SubprocessExtractor:
        return _CountingExtractor(argv=echo_argv, on_start=_inc)

    structural_req = RagIndexRequest(
        subject="os",
        representation="default",
        operation="op-struct1",
        files=[file_item],
    )
    structural_outcomes = rebuild(
        home,
        structural_req,
        StructuralChunker(OfflineTokenizer(), size=64, overlap=8),
        built_with=BuiltWith("structural", 1, {"size": 64, "overlap": 8}),
        embedder=HashEmbedder(),
        extractor_argv=echo_argv,
        extractor_factory=counting_factory,
        models=models,
    )
    assert len(structural_outcomes) == 1
    assert structural_outcomes[0].status == "indexed"
    assert structural_outcomes[0].cache.misses == 1
    assert structural_outcomes[0].cache.hits == 0

    structural_db = home / "subjects" / "os" / "representations" / "default" / "index.db"
    structural_bytes = structural_db.read_bytes()

    fixed_req = RagIndexRequest(
        subject="os",
        representation="fixed-64-8",
        operation="op-fixed01",
        files=[file_item],
    )
    fixed_outcomes = rebuild(
        home,
        fixed_req,
        FixedChunker(OfflineTokenizer(), size=64, overlap=8),
        built_with=BuiltWith("fixed", 1, {"size": 64, "overlap": 8}),
        embedder=HashEmbedder(),
        extractor_argv=echo_argv,
        extractor_factory=counting_factory,
        models=models,
    )
    assert len(fixed_outcomes) == 1
    assert fixed_outcomes[0].status == "indexed"
    assert fixed_outcomes[0].cache.hits == 1
    assert fixed_outcomes[0].cache.misses == 0

    fixed_db = home / "subjects" / "os" / "representations" / "fixed-64-8" / "index.db"
    assert fixed_db.is_file()

    # Exactly one extraction produced two distinct indexes from the same cached digest.
    cache_entries = list((home / "subjects" / "os" / "extraction-cache").rglob("*.jsonl.zst"))
    assert len(cache_entries) == 1
    indexes = len(list((home / "subjects" / "os" / "representations").glob("*/index.db")))
    assert (extractions, indexes) == (1, 2)

    # The structural index remained byte-identical while closed.
    assert structural_db.read_bytes() == structural_bytes
