"""The count of citations that another index of the same files holds."""

from pathlib import Path

from groundly_rag.chunking import FixedChunker
from groundly_rag.document import Block, Locator, Page
from groundly_rag.embedder import HashEmbedder
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.index_store import IndexStore
from groundly_rag.spool import serialize_source_spans

from bench.retrieval.citations import survival

SHA = "a" * 64
# The first page is one passage of the large windows and two of the small ones; the second is the
# same passage in both.
PAGES = ("abcdefghij klmnopqrst uvwxyz", "short")


class CharTokenizer:
    def token_offsets(self, text):
        return tuple((i, i + 1) for i in range(len(text)))

    def count_tokens(self, text):
        return len(text)


def _index(path: Path, size: int, pages: tuple[str, ...], extra: tuple[str, ...] = ()) -> Path:
    chunker = FixedChunker(CharTokenizer(), size=size, overlap=0)
    store = IndexStore(path)
    for name, texts in (("a.pdf", pages), ("b.pdf", extra)):
        chunks = [
            chunk
            for number, text in enumerate(texts, 1)
            for chunk in chunker.chunks(
                Page(number - 1, number, (Block("paragraph", text, (), 0, Locator(page=number)),))
            )
        ]
        rows = [ChunkData(c.text, "", c.page, c.token_count) for c in chunks]
        store.replace_file("lec", name, SHA, rows, HashEmbedder().encode([c.text for c in chunks]))
        with store.conn:
            for chunk, (row,) in zip(
                chunks,
                store.conn.execute(
                    "SELECT id FROM chunks WHERE relative_path = ? ORDER BY id", (name,)
                ).fetchall(),
                strict=True,
            ):
                store.conn.execute(
                    "UPDATE chunks SET source_spans = ? WHERE id = ?",
                    (serialize_source_spans(chunk.source_spans), row),
                )
    store.close()
    return path


def test_survival_counts_what_the_other_index_holds(tmp_path: Path) -> None:
    large = _index(tmp_path / "default" / "index.db", 40, PAGES, ("only here",))
    small = _index(tmp_path / "fixed" / "index.db", 16, PAGES)

    # "only here" is in no other index; the long passage is found, but no one passage holds it.
    assert survival(large, small) == {"passages": 3, "found": 2, "with_handle": 1, "identical": 1}
    # Each half of the long passage is held by it, and isn't identical to it.
    assert survival(small, large) == {"passages": 3, "found": 3, "with_handle": 3, "identical": 1}
