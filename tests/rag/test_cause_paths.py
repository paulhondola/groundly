"""Whatever fails for a file, the cause the RAG service answers with holds no absolute path."""

import errno
import hashlib
from pathlib import Path

import pytest
from groundly_contracts.paths import without_path
from groundly_contracts.rag import RagFile
from groundly_rag.chunking import StructuralChunker
from groundly_rag.embedder import HashEmbedder
from groundly_rag.extraction.extract import ExtractionFailure, ModelUnavailable, _stderr_tail
from groundly_rag.index_store import IndexStore
from groundly_rag.models.store import ModelMissing
from groundly_rag.pipeline import IndexPipeline, OfflineTokenizer
from groundly_rag.staging import StagingWriteError

PATHS = [
    "/Users/ana maria/Library/Groundly/staging/op-1/f-2/bad.pdf",
    "/home/Ștefan/курс/bad.pdf",
    "C:\\Users\\Ana Maria\\groundly\\bad.pdf",
    "C:/Users/ana/bad.pdf",
    "\\\\server\\share\\bad.pdf",
    "~/groundly/bad.pdf",
    "file:///Users/ana/bad.pdf",
    "//server/share/bad.pdf",
    "/Users/ana/it's here/bad.pdf",
    'C:\\Users\\ana\\it\'s "here"\\bad.pdf',
]
# As a message holds them: as they are, quoted, as `repr` writes them and inside an OSError.
WRITTEN = [
    form
    for p in PATHS
    for form in (p, f"'{p}'", f'"{p}"', repr(p), str(OSError(errno.EIO, "cannot read", p)))
]
RAISED = {
    "parser": lambda p: ExtractionFailure(f"parser failed: could not load {p} with status: x"),
    "model": lambda p: ModelUnavailable(f"model unavailable: no such folder '{p}'"),
    "missing model": lambda p: ModelMissing("docling", f"cannot read '{p}'"),
    "staging": lambda p: StagingWriteError(errno.ELOOP, f"{p} is a link", p),
    "read": lambda p: OSError(errno.EIO, f"cannot open {p}"),
    "other": lambda p: RuntimeError(f"boom at={p}"),
}


@pytest.mark.parametrize(
    "cause",
    [f"parser failed: {p}" for p in WRITTEN] + [f"error:{p}" for p in WRITTEN],
)
def test_a_cause_with_a_path_is_replaced_whole(cause):
    assert without_path(cause, "known") == "known"


@pytest.mark.parametrize(
    "cause",
    [
        None,
        "no extractable text",
        "parser failed: exit code 9",
        "binary content, or text in UTF-16/UTF-32 (save it as UTF-8)",
        "looks like a key or credentials file — never indexed, it would ship in exports",
        "ambiguous cross-page attribution: [1, 2]",
        "too many pages — raise it with: groundly config set ingestion.max_pages <N>",
        "model unavailable: cannot reach https://example.com/model and/or n/a",
    ],
)
def test_a_cause_without_a_path_is_kept(cause):
    assert without_path(cause, "known") == cause


@pytest.mark.parametrize("path", PATHS + [repr(p)[1:-1] for p in PATHS])
@pytest.mark.parametrize("raised", RAISED)
def test_no_handler_passes_a_path_on(tmp_path, monkeypatch, raised, path):
    note = tmp_path / "note.txt"
    note.write_text("first words")
    file = RagFile(
        source="lec",
        path=str(note),
        relative_path="note.txt",
        sha256=hashlib.sha256(note.read_bytes()).hexdigest(),
    )
    store = IndexStore(tmp_path / "index.db")
    pipeline = IndexPipeline(
        staging_root=tmp_path / "staging",
        store=store,
        embedder=HashEmbedder(),
        chunker=StructuralChunker(OfflineTokenizer()),
    )
    assert pipeline.index_one(file).status == "indexed"

    def fail(*args, **kwargs):
        raise RAISED[raised](path)

    monkeypatch.setattr("groundly_rag.pipeline._document_key", fail)
    try:
        out = pipeline.index_one(file)
        assert out.status == "failed" and out.error
        for part in (path, repr(path)[1:-1], "bad.pdf", "server", "Users", "home"):
            assert part not in out.error, out.error
        # A model that can't load isn't the file's fault: its passages stay.
        assert bool(store.indexed()) is (raised in ("model", "missing model"))
    finally:
        store.close()


def test_a_cut_line_of_the_worker_is_not_passed_on(tmp_path):
    log = tmp_path / "stderr.log"
    log.write_text("failed for: /Users/ana/" + "x" * 5000 + "/bad.pdf\n")
    assert _stderr_tail(log) == ""
    log.write_text("x" * 5000 + "\nSegmentation fault\n")
    assert _stderr_tail(log) == "Segmentation fault"


@pytest.mark.parametrize(
    "sent",
    ["/Users/ana maria/staging/op-1/f-2/bad.pdf", "/home/Ștefan/курс/bad.pdf"],
)
def test_the_file_sent_to_the_worker_is_named_without_its_folders(tmp_path, sent):
    log = tmp_path / "stderr.log"
    log.write_text(f"Conversion failed for: {sent} - cannot identify {sent!r}\n", "utf-8")
    name = Path(sent).name
    expected = f"Conversion failed for: {name} - cannot identify '{name}'"
    assert _stderr_tail(log, sent=sent) == expected
