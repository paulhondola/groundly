"""The count of citations that another index of the same files holds."""

from pathlib import Path

import pytest
from groundly_rag.chunking import FixedChunker
from groundly_rag.document import Block, Locator, Page
from groundly_rag.embedder import HashEmbedder
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.index_store import IndexStore
from groundly_rag.spool import serialize_source_spans

from bench.retrieval import citations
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


def test_the_timer_counts_calls_texts_and_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter((10.0, 12.0, 20.0, 20.5))
    monkeypatch.setattr(citations.time, "perf_counter", lambda: next(clock))
    seen: list[list[str]] = []
    rows = HashEmbedder().encode(["one", "two"])

    class Inner:
        def encode(self, texts):
            seen.append(texts)
            return rows

    timed = citations._Timed(Inner())
    first = ["one", "two"]

    assert timed.encode(first) is rows
    assert timed.encode(["three"]) is rows
    assert seen[0] is first and seen[1] == ["three"]
    assert (timed.calls, timed.texts, timed.seconds) == (2, 3, 2.5)


def _report(**changed: dict[str, int]) -> dict[str, object]:
    all_found = {"passages": 100, "found": 100, "with_handle": 100, "identical": 100}
    rows = ("default_in_fixed", "default_in_semantic", "semantic_in_default")
    return {name: {**all_found, **changed.get(name, {})} for name in rows}


def test_a_text_that_is_not_found_fails_the_run() -> None:
    assert citations.holds(_report())
    assert citations.holds(_report(default_in_fixed={"with_handle": 97}))
    assert not citations.holds(_report(default_in_fixed={"with_handle": 96}))
    assert not citations.holds(_report(default_in_fixed={"found": 99}))
    for name in ("default_in_semantic", "semantic_in_default"):
        assert citations.holds(_report(**{name: {"with_handle": 0}}))
        assert not citations.holds(_report(**{name: {"found": 99}}))
    for name in ("default_in_fixed", "default_in_semantic", "semantic_in_default"):
        empty = {"passages": 0, "found": 0, "with_handle": 0, "identical": 0}
        assert not citations.holds(_report(**{name: empty}))
