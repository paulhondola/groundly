"""Tests for page-local structural chunking and verbatim evidence spans."""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
import sys
from dataclasses import FrozenInstanceError, replace
from itertools import pairwise
from pathlib import Path

import pytest
from groundly_rag.chunking import (
    Chunker,
    ChunkingError,
    FixedChunker,
    Passage,
    StructuralChunker,
    _joined,
    _windows,
    load_tokenizer,
)
from groundly_rag.document import Block, Locator, Page, SplitBoundary
from groundly_rag.pipeline import OfflineTokenizer


class StubTokenizer:
    """Deterministic whitespace-and-punctuation tokenizer with exact character offsets."""

    SPECIAL_TOKENS = 2  # simulates <s> ... </s>

    def token_offsets(self, text: str) -> tuple[tuple[int, int], ...]:
        stripped = text.rstrip()
        if not stripped:
            return ()
        offsets: list[tuple[int, int]] = []
        pos = 0
        n = len(stripped)
        while pos < n:
            if stripped[pos].isspace():
                pos += 1
                continue
            start = pos
            while pos < n and not stripped[pos].isspace():
                pos += 1
            offsets.append((start, pos))
        return tuple(offsets)

    def count_tokens(self, text: str) -> int:
        return len(self.token_offsets(text)) + self.SPECIAL_TOKENS


def _make_tokenizer(kind: str, docling_models: Path):
    if kind == "stub":
        return StubTokenizer()
    return load_tokenizer(docling_models)


def _sentence_boundaries(text: str) -> tuple[SplitBoundary, ...]:
    bounds: list[SplitBoundary] = []
    start = 0
    for idx, ch in enumerate(text):
        if ch == "." and (idx + 1 == len(text) or text[idx + 1] == " "):
            end = idx + 1
            bounds.append(SplitBoundary(kind="sentence", start=start, end=end))
            start = end + 1 if end < len(text) else end
    if start < len(text):
        bounds.append(SplitBoundary(kind="sentence", start=start, end=len(text)))
    return tuple(bounds)


def _line_boundaries(text: str) -> tuple[SplitBoundary, ...]:
    bounds: list[SplitBoundary] = []
    pos = 0
    for line in text.splitlines(keepends=True):
        end = pos + len(line)
        bounds.append(SplitBoundary(kind="line", start=pos, end=end))
        pos = end
    return tuple(bounds)


def _reconstruct_block_coverage(block: Block, passages: list[Passage]) -> str:
    """Reconstruct contiguous non-overlapping text for `block` from passage source_spans."""
    intervals: list[tuple[int, int]] = []
    for passage in passages:
        for span in passage.source_spans:
            if span.block_order == block.order:
                intervals.append((span.start, span.end))
    assert intervals, f"no source spans emitted for block {block.order}"
    intervals.sort()
    cursor = 0
    parts: list[str] = []
    for start, end in intervals:
        assert start <= cursor, f"gap in coverage for block {block.order}: {cursor}..{start}"
        if end > cursor:
            parts.append(block.text[cursor:end])
            cursor = end
    return "".join(parts)


@pytest.mark.parametrize("overlap", [0, 8])
def test_oversized_sentence_tokenizer_work_scales_with_input(overlap: int) -> None:
    class MeasuringTokenizer(StubTokenizer):
        def __init__(self) -> None:
            self.characters = 0

        def token_offsets(self, text: str) -> tuple[tuple[int, int], ...]:
            self.characters += len(text)
            return super().token_offsets(text)

    def measure(word_count: int) -> int:
        text = "Short sentence. " + "word " * (word_count - 1) + "word. Final sentence."
        block = Block(
            kind="paragraph",
            text=text,
            heading_path=("Chapter",),
            order=0,
            locator=Locator(page=1),
            split_boundaries=_sentence_boundaries(text),
        )
        page = Page(ordinal=0, physical_page=1, blocks=(block,))
        tokenizer = MeasuringTokenizer()
        passages = list(StructuralChunker(tokenizer, size=48, overlap=overlap).chunks(page))

        assert passages[0].text == "Short sentence. "
        assert _reconstruct_block_coverage(block, passages) == text
        exact_tokenizer = StubTokenizer()
        for passage in passages:
            (span,) = passage.source_spans
            assert passage.text == text[span.start : span.end]
            assert passage.token_count == exact_tokenizer.count_tokens(passage.ranking_text)
            assert passage.token_count <= 48
        for previous, current in pairwise(passages[1:]):
            previous_span = previous.source_spans[0]
            current_span = current.source_spans[0]
            assert current_span.end > previous_span.end
            if overlap:
                shared_text = text[current_span.start : previous_span.end]
                assert 0 < len(exact_tokenizer.token_offsets(shared_text)) <= overlap
            else:
                assert current_span.start == previous_span.end
        return tokenizer.characters

    assert measure(4_000) < 2.5 * measure(2_000)


@pytest.mark.parametrize("tok_kind", ["stub", "installed"])
def test_budget_and_verbatim_spans(tok_kind: str, docling_models: Path) -> None:
    tokenizer = _make_tokenizer(tok_kind, docling_models)
    chunker: Chunker = StructuralChunker(tokenizer, size=512, overlap=64)
    assert isinstance(chunker, Chunker)

    long_headings = tuple(f"Chapter {i}: " + " ".join(["topic"] * 25) for i in range(4))
    sentences = [f"Sentence {i} explains grounded retrieval with citation {i}." for i in range(90)]
    para_text = " ".join(sentences)
    block = Block(
        kind="paragraph",
        text=para_text,
        heading_path=long_headings,
        order=0,
        locator=Locator(page=3, char_start=0, char_end=len(para_text)),
        split_boundaries=_sentence_boundaries(para_text),
    )
    page = Page(ordinal=2, physical_page=3, blocks=(block,))

    passages = list(chunker.chunks(page))
    assert len(passages) >= 2

    max_context = math.floor(0.20 * 512)
    assert max_context == 102

    for passage in passages:
        encoded_length = tokenizer.count_tokens(passage.ranking_text)
        assert encoded_length <= 512
        assert passage.token_count == encoded_length

        # Evidence text must never contain fabricated heading prefixes.
        assert "Chapter 0:" not in passage.text
        assert passage.heading_path == long_headings
        assert passage.page == 3

        # Context tokens added to ranking_text must stay within floor(0.20 * size).
        if passage.ranking_text != passage.text:
            assert passage.ranking_text.endswith(passage.text)
            prefix = passage.ranking_text[: -len(passage.text)]
            context_tokens = len(tokenizer.token_offsets(prefix))
        else:
            context_tokens = 0
        assert context_tokens <= 102

        # Immutability check.
        with pytest.raises(FrozenInstanceError):
            passage.text = "mutated"  # type: ignore[misc]

    reconstructed_from_spans = _reconstruct_block_coverage(block, passages)
    original = para_text
    assert reconstructed_from_spans == original


@pytest.mark.parametrize("tok_kind", ["stub", "installed"])
def test_page_local_splits(tok_kind: str, docling_models: Path) -> None:
    tokenizer = _make_tokenizer(tok_kind, docling_models)

    # 1. Combining characters: must never drop combining marks or split inside a grapheme.
    combining_text = " ".join(["a\u0301\u0327b" for _ in range(40)])
    comb_page = Page(
        ordinal=0,
        physical_page=1,
        blocks=(
            Block(
                kind="paragraph",
                text=combining_text,
                heading_path=("Unicode",),
                order=0,
                locator=Locator(page=1),
            ),
        ),
    )
    small_chunker = StructuralChunker(tokenizer, size=24, overlap=4)
    comb_passages = list(small_chunker.chunks(comb_page))
    assert len(comb_passages) >= 2
    assert _reconstruct_block_coverage(comb_page.blocks[0], comb_passages) == combining_text
    for p in comb_passages:
        assert p.token_count <= 24
        # No passage should start with a combining mark.
        assert not p.text.startswith(("\u0301", "\u0327"))

    # 2. Heading-only slides: standalone title/heading blocks must not be dropped.
    slide_page = Page(
        ordinal=1,
        physical_page=2,
        blocks=(
            Block(
                kind="title",
                text="Lecture 5: Indexing",
                heading_path=(),
                order=0,
                locator=Locator(page=2),
            ),
            Block(
                kind="heading",
                text="Key Takeaways",
                heading_path=("Lecture 5: Indexing",),
                order=1,
                locator=Locator(page=2),
            ),
        ),
    )
    slide_passages = list(StructuralChunker(tokenizer, size=128, overlap=16).chunks(slide_page))
    assert len(slide_passages) >= 1
    assert "Lecture 5: Indexing" in "\n".join(p.text for p in slide_passages)
    assert "Key Takeaways" in "\n".join(p.text for p in slide_passages)

    # 3. Duplicate headings: natural section boundary prevents merging or overlapping across sections.
    dup_page = Page(
        ordinal=2,
        physical_page=3,
        blocks=(
            Block(kind="heading", text="Notes", heading_path=(), order=0, locator=Locator(page=3)),
            Block(
                kind="paragraph",
                text="Alpha section body.",
                heading_path=("Notes",),
                order=1,
                locator=Locator(page=3),
            ),
            Block(kind="heading", text="Notes", heading_path=(), order=2, locator=Locator(page=3)),
            Block(
                kind="paragraph",
                text="Beta section body.",
                heading_path=("Notes",),
                order=3,
                locator=Locator(page=3),
            ),
        ),
    )
    dup_passages = list(StructuralChunker(tokenizer, size=128, overlap=16).chunks(dup_page))
    assert len(dup_passages) == 2
    assert "Alpha section body." in dup_passages[0].text
    assert "Beta section body." not in dup_passages[0].text
    assert "Beta section body." in dup_passages[1].text
    assert "Alpha section body." not in dup_passages[1].text

    # 3b. Heading followed by multiple prose blocks in the same section groups together when fitting.
    multi_para_page = Page(
        ordinal=2,
        physical_page=3,
        blocks=(
            Block(
                kind="heading", text="Overview", heading_path=(), order=0, locator=Locator(page=3)
            ),
            Block(
                kind="paragraph",
                text="First paragraph.",
                heading_path=("Overview",),
                order=1,
                locator=Locator(page=3),
            ),
            Block(
                kind="paragraph",
                text="Second paragraph.",
                heading_path=("Overview",),
                order=2,
                locator=Locator(page=3),
            ),
        ),
    )
    multi_para_passages = list(
        StructuralChunker(tokenizer, size=128, overlap=16).chunks(multi_para_page)
    )
    assert len(multi_para_passages) == 1
    assert multi_para_passages[0].text == "Overview\nFirst paragraph.\nSecond paragraph."
    assert multi_para_passages[0].heading_path == ("Overview",)

    # 4. Long rows in tables: split by row then cell, repeating header_row in ranking_text only.
    header = "ColA\tColB"
    row1 = (
        " ".join([f"r1c1_{i}" for i in range(20)])
        + "\t"
        + " ".join([f"r1c2_{i}" for i in range(20)])
    )
    row2 = (
        " ".join([f"r2c1_{i}" for i in range(20)])
        + "\t"
        + " ".join([f"r2c2_{i}" for i in range(20)])
    )
    table_text = f"{header}\n{row1}\n{row2}"
    # Build exact SplitBoundary offsets
    boundaries: list[SplitBoundary] = []
    pos = 0
    for r_idx, (r_kind, r_str) in enumerate([("header_row", header), ("row", row1), ("row", row2)]):
        if r_idx > 0:
            pos += 1  # \n
        r_start = pos
        c1, c2 = r_str.split("\t")
        boundaries.append(SplitBoundary(kind="cell", start=pos, end=pos + len(c1)))
        pos += len(c1) + 1  # \t
        boundaries.append(SplitBoundary(kind="cell", start=pos, end=pos + len(c2)))
        pos += len(c2)
        boundaries.append(SplitBoundary(kind=r_kind, start=r_start, end=pos))

    table_block = Block(
        kind="table",
        text=table_text,
        heading_path=("Results",),
        order=0,
        locator=Locator(page=4),
        split_boundaries=tuple(boundaries),
    )
    table_page = Page(ordinal=3, physical_page=4, blocks=(table_block,))
    table_passages = list(StructuralChunker(tokenizer, size=32, overlap=4).chunks(table_page))
    assert len(table_passages) >= 3
    assert _reconstruct_block_coverage(table_block, table_passages) == table_text
    # Subsequent table passages must repeat header in ranking_text but NOT fabricate it in text.
    later_table_passages = [p for p in table_passages if header not in p.text]
    assert later_table_passages
    for p in later_table_passages:
        assert header in p.ranking_text
        assert header not in p.text

    # 5. Equations: kept whole when <= size, split only when oversized.
    eq_text = r"\sum_{i=1}^n x_i^2 = \int_0^1 f(t)\,dt"
    eq_page = Page(
        ordinal=4,
        physical_page=5,
        blocks=(
            Block(
                kind="equation",
                text=eq_text,
                heading_path=("Math",),
                order=0,
                locator=Locator(page=5),
            ),
        ),
    )
    eq_passages = list(StructuralChunker(tokenizer, size=64, overlap=8).chunks(eq_page))
    assert len(eq_passages) == 1
    assert eq_passages[0].text == eq_text

    # 6. Lists: split by item, then by sentence.
    list_item1 = "First item sentence one. First item sentence two."
    list_item2 = " ".join([f"Second item sentence {i}." for i in range(15)])
    list_page = Page(
        ordinal=5,
        physical_page=6,
        blocks=(
            Block(
                kind="list_item",
                text=list_item1,
                heading_path=("Steps",),
                order=0,
                locator=Locator(page=6),
                split_boundaries=_sentence_boundaries(list_item1),
            ),
            Block(
                kind="list_item",
                text=list_item2,
                heading_path=("Steps",),
                order=1,
                locator=Locator(page=6),
                split_boundaries=_sentence_boundaries(list_item2),
            ),
        ),
    )
    list_passages = list(StructuralChunker(tokenizer, size=36, overlap=6).chunks(list_page))
    assert len(list_passages) >= 3
    for p in list_passages:
        assert p.token_count <= 36

    # 7. Code: split by line.
    code_text = "\n".join(f"def fn_{i}(x): return x + {i}" for i in range(20))
    code_block = Block(
        kind="code",
        text=code_text,
        heading_path=("Implementation",),
        order=0,
        locator=Locator(page=7),
        split_boundaries=_line_boundaries(code_text),
    )
    code_page = Page(ordinal=6, physical_page=7, blocks=(code_block,))
    code_passages = list(StructuralChunker(tokenizer, size=40, overlap=6).chunks(code_page))
    assert len(code_passages) >= 2
    assert _reconstruct_block_coverage(code_block, code_passages) == code_text

    # 8. Page-locality across all emitted passages.
    all_pages = [comb_page, slide_page, dup_page, table_page, eq_page, list_page, code_page]
    chunker = StructuralChunker(tokenizer, size=64, overlap=8)
    for pg in all_pages:
        for passage in chunker.chunks(pg):
            source_pages = {span.locator.page for span in passage.source_spans}
            assert len(source_pages) == 1
            assert next(iter(source_pages)) == pg.physical_page
            assert passage.page == pg.physical_page


def test_overlap_reduced_first_and_forward_progress() -> None:
    tokenizer = StubTokenizer()
    # Size 10, overlap 7 -> overlap is large relative to capacity, must reduce overlap to make progress.
    text = " ".join(f"w{i}" for i in range(25))
    page = Page(
        ordinal=0,
        physical_page=1,
        blocks=(
            Block(kind="paragraph", text=text, heading_path=(), order=0, locator=Locator(page=1)),
        ),
    )
    passages = list(StructuralChunker(tokenizer, size=10, overlap=7).chunks(page))
    assert len(passages) >= 3
    assert _reconstruct_block_coverage(page.blocks[0], passages) == text

    # Budget too small for even 1 token + special tokens (2) must raise ChunkingError.
    with pytest.raises(ChunkingError):
        list(StructuralChunker(tokenizer, size=2, overlap=0).chunks(page))


def test_invalid_chunker_config_raises() -> None:
    tokenizer = StubTokenizer()
    with pytest.raises(ChunkingError):
        StructuralChunker(tokenizer, size=0, overlap=0)
    with pytest.raises(ChunkingError):
        StructuralChunker(tokenizer, size=64, overlap=-1)
    with pytest.raises(ChunkingError):
        StructuralChunker(tokenizer, size=64, overlap=64)


def test_empty_and_unpaginated_pages() -> None:
    tokenizer = StubTokenizer()
    chunker = StructuralChunker(tokenizer, size=64, overlap=8)

    empty_page = Page(ordinal=0, physical_page=1, blocks=())
    assert list(chunker.chunks(empty_page)) == []

    unpaginated = Page(
        ordinal=0,
        physical_page=None,
        blocks=(
            Block(
                kind="text",
                text="Unpaginated line one.\nUnpaginated line two.",
                heading_path=(),
                order=0,
                locator=Locator(page=None, char_start=0, char_end=43),
            ),
        ),
    )
    passages = list(chunker.chunks(unpaginated))
    assert len(passages) == 1
    assert passages[0].page is None
    assert passages[0].source_spans[0].locator.char_start == 0
    assert passages[0].source_spans[0].locator.char_end == 43


def test_importing_chunking_loads_no_docling_or_torch(docling_models: Path) -> None:
    code = (
        "import sys; "
        "from pathlib import Path; "
        "from groundly_rag.chunking import StructuralChunker, load_tokenizer; "
        f"tok = load_tokenizer(Path({str(docling_models)!r})); "
        "StructuralChunker(tok); "
        "print(sorted(m for m in ('torch','docling','FlagEmbedding','transformers','mlx') "
        "if m in sys.modules))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]"


@pytest.mark.parametrize("tok_kind", ["stub", "installed"])
def test_fixed_window_progress_and_reset(tok_kind: str, docling_models: Path) -> None:
    tokenizer = _make_tokenizer(tok_kind, docling_models)
    chunker: Chunker = FixedChunker(tokenizer, size=512, overlap=64)
    assert isinstance(chunker, Chunker)

    # Reject invalid sizes and overlaps (including overlap at or above usable capacity).
    special = tokenizer.count_tokens("")
    with pytest.raises(ChunkingError):
        FixedChunker(tokenizer, size=0, overlap=0)
    with pytest.raises(ChunkingError):
        FixedChunker(tokenizer, size=513, overlap=0)
    with pytest.raises(ChunkingError):
        FixedChunker(tokenizer, size=64, overlap=-1)
    usable_64 = 64 - special - math.floor(0.20 * 64)
    with pytest.raises(ChunkingError):
        FixedChunker(tokenizer, size=64, overlap=usable_64)
    with pytest.raises(ChunkingError):
        FixedChunker(tokenizer, size=64, overlap=usable_64 + 1)
    with pytest.raises(ChunkingError):
        FixedChunker(tokenizer, size=special, overlap=0)

    # Adjacent pages with multiple blocks each.
    p1_b0 = Block(
        kind="heading",
        text="Section One",
        heading_path=(),
        order=0,
        locator=Locator(page=1),
    )
    p1_b1_text = " ".join(f"alpha{i}" for i in range(90))
    p1_b1 = Block(
        kind="paragraph",
        text=p1_b1_text,
        heading_path=("Section One",),
        order=1,
        locator=Locator(page=1),
    )
    p2_b0_text = " ".join(f"beta{i}" for i in range(80))
    p2_b0 = Block(
        kind="paragraph",
        text=p2_b0_text,
        heading_path=("Section Two",),
        order=0,
        locator=Locator(page=2),
    )
    page1 = Page(ordinal=0, physical_page=1, blocks=(p1_b0, p1_b1))
    page2 = Page(ordinal=1, physical_page=2, blocks=(p2_b0,))

    small_chunker = FixedChunker(tokenizer, size=48, overlap=8)
    p1_passages = list(small_chunker.chunks(page1))
    p2_passages = list(small_chunker.chunks(page2))

    assert len(p1_passages) >= 2
    assert len(p2_passages) >= 2

    # Page boundary reset: page 2 starts cleanly at block 0 offset 0 with no page 1 leakage.
    assert p2_passages[0].page == 2
    assert p2_passages[0].source_spans[0].start == 0
    assert "alpha" not in p2_passages[0].text
    assert "beta" not in p1_passages[-1].text

    # Overlap within page 1: second passage starts before first passage ends.
    p1_first_end = p1_passages[0].source_spans[-1].end
    if p1_passages[1].source_spans[0].block_order == p1_passages[0].source_spans[-1].block_order:
        assert p1_passages[1].source_spans[0].start < p1_first_end

    # Budget, page-locality, and exact span reconstruction across adjacent pages.
    for pg, passages in ((page1, p1_passages), (page2, p2_passages)):
        for passage in passages:
            assert passage.page == pg.physical_page
            assert {s.locator.page for s in passage.source_spans} == {pg.physical_page}
            encoded_len = tokenizer.count_tokens(passage.ranking_text)
            assert encoded_len <= 48
            assert passage.token_count == encoded_len
        for block in pg.blocks:
            reconstructed_from_spans = _reconstruct_block_coverage(block, passages)
            original = block.text
            assert reconstructed_from_spans == original

    # Boundary overlap (usable_capacity - 1) still makes forward progress.
    tight_chunker = FixedChunker(tokenizer, size=64, overlap=usable_64 - 1)
    tight_passages = list(tight_chunker.chunks(page2))
    assert len(tight_passages) >= 2
    assert _reconstruct_block_coverage(p2_b0, tight_passages) == p2_b0_text


def test_overlap_prefers_unit_boundary_over_mid_unit_token_offset() -> None:
    tokenizer = StubTokenizer()
    chunker = StructuralChunker(tokenizer, size=18, overlap=8)

    # 1. Multi-sentence prose: tok_start (8 tokens from end) lands mid-sentence 1,
    #    while sentence 2 starts cleanly inside [tok_start, prev_end).
    sentences = [
        "Alpha zero one two three four.",
        "Beta five six seven eight nine.",
        "Gamma ten eleven twelve.",
        "Delta thirteen fourteen fifteen sixteen.",
    ]
    para_text = " ".join(sentences)
    para_block = Block(
        kind="paragraph",
        text=para_text,
        heading_path=(),
        order=0,
        locator=Locator(page=1),
        split_boundaries=_sentence_boundaries(para_text),
    )
    para_passages = list(chunker.chunks(Page(ordinal=0, physical_page=1, blocks=(para_block,))))
    assert len(para_passages) >= 2
    assert para_passages[1].text.startswith("Gamma ")
    assert _reconstruct_block_coverage(para_block, para_passages) == para_text

    # 2. Code block: overlap must start on a line boundary when one falls in [tok_start, prev_end).
    code_lines = [
        "def alpha(a, b, c): return a",
        "def beta(x, y, z): return x",
        "def gamma(p): return p",
        "def delta(m, n, k): return m",
    ]
    code_text = "\n".join(code_lines)
    code_block = Block(
        kind="code",
        text=code_text,
        heading_path=(),
        order=0,
        locator=Locator(page=2),
        split_boundaries=_line_boundaries(code_text),
    )
    code_passages = list(chunker.chunks(Page(ordinal=1, physical_page=2, blocks=(code_block,))))
    assert len(code_passages) >= 2
    assert code_passages[1].text.startswith("def gamma(")
    assert _reconstruct_block_coverage(code_block, code_passages) == code_text

    # 3. Table block: overlap must start on a row boundary when one falls in [tok_start, prev_end).
    header = "ColA\tColB"
    row1 = "r1a r1b r1c r1d\tr1e r1f"
    row2 = "r2a r2b r2c r2d\tr2e r2f"
    row3 = "r3a r3b r3c\tr3d r3e"
    row4 = "r4a r4b r4c r4d\tr4e r4f"
    table_text = f"{header}\n{row1}\n{row2}\n{row3}\n{row4}"
    table_bounds: list[SplitBoundary] = []
    pos = 0
    for idx, (kind, row_str) in enumerate(
        [("header_row", header), ("row", row1), ("row", row2), ("row", row3), ("row", row4)]
    ):
        if idx > 0:
            pos += 1
        r_start = pos
        c1, c2 = row_str.split("\t")
        table_bounds.append(SplitBoundary(kind="cell", start=pos, end=pos + len(c1)))
        pos += len(c1) + 1
        table_bounds.append(SplitBoundary(kind="cell", start=pos, end=pos + len(c2)))
        pos += len(c2)
        table_bounds.append(SplitBoundary(kind=kind, start=r_start, end=pos))
    table_block = Block(
        kind="table",
        text=table_text,
        heading_path=(),
        order=0,
        locator=Locator(page=3),
        split_boundaries=tuple(table_bounds),
    )
    table_passages = list(
        StructuralChunker(tokenizer, size=22, overlap=8).chunks(
            Page(ordinal=2, physical_page=3, blocks=(table_block,))
        )
    )
    assert len(table_passages) >= 2
    assert table_passages[1].text.startswith("r3a ")
    assert header in table_passages[1].ranking_text
    assert _reconstruct_block_coverage(table_block, table_passages) == table_text

    # 4. Fallback: a single oversized unit with no internal unit boundaries still overlaps at tok_start.
    single_sentence = " ".join(f"w{i}" for i in range(30)) + "."
    single_block = Block(
        kind="paragraph",
        text=single_sentence,
        heading_path=(),
        order=0,
        locator=Locator(page=4),
        split_boundaries=_sentence_boundaries(single_sentence),
    )
    single_passages = list(
        StructuralChunker(tokenizer, size=18, overlap=4).chunks(
            Page(ordinal=3, physical_page=4, blocks=(single_block,))
        )
    )
    assert len(single_passages) >= 2
    assert single_passages[1].source_spans[0].start < single_passages[0].source_spans[0].end
    assert _reconstruct_block_coverage(single_block, single_passages) == single_sentence


def _blocks(*specs: tuple[str, str, tuple[str, ...]]) -> Page:
    blocks = tuple(
        Block(kind=kind, text=text, heading_path=path, order=order, locator=Locator(page=1))
        for order, (kind, text, path) in enumerate(specs)
    )
    return Page(ordinal=0, physical_page=1, blocks=blocks)


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        pytest.param(
            _blocks(
                ("title", "Title", ()),
                ("list_item", "one two", ("Title",)),
                ("list_item", "three", ("Title",)),
            ),
            [("Title\none two\nthree", ("Title",))],
            id="title-and-bullets",
        ),
        pytest.param(
            _blocks(
                ("paragraph", "a1 a2 a3 a4 a5 a6 a7 a8 a9", ("A",)),
                ("heading", "B", ()),
                ("paragraph", "b1", ("B",)),
            ),
            [("a1 a2 a3 a4 a5 a6 a7", ("A",)), (" a8 a9\nB\nb1", ("A",))],
            id="starts-inside-a-paragraph",
        ),
        pytest.param(
            _blocks(
                ("paragraph", "a1 a2 a3 a4 a5 a6 a7", ("A",)),
                ("heading", "B", ()),
                ("paragraph", "b1", ("B",)),
            ),
            [("a1 a2 a3 a4 a5 a6 a7", ("A",)), ("\nB\nb1", ("B",))],
            id="starts-at-the-end-of-a-paragraph",
        ),
        pytest.param(
            _blocks(
                ("paragraph", "a1 a2 a3 a4", ("A",)),
                ("heading", "h1 h2 h3 h4 h5", ()),
                ("paragraph", "b1", ("B",)),
            ),
            [("a1 a2 a3 a4\nh1 h2 h3", ("A",)), (" h4 h5\nb1", ("B",))],
            id="starts-inside-a-heading",
        ),
        pytest.param(
            _blocks(
                ("title", "t1 t2 t3 t4 t5 t6 t7 t8", ()),
                ("heading", "h1", ("T",)),
            ),
            [
                ("t1 t2 t3 t4 t5 t6 t7", ("T",)),
                (" t8\nh1", ("T",)),
            ],
            id="only-headings",
        ),
    ],
)
def test_a_window_takes_the_heading_of_its_first_text(
    page: Page, expected: list[tuple[str, tuple[str, ...]]]
) -> None:
    # Ten tokens: two special, and seven words beside a one-word heading.
    passages = FixedChunker(StubTokenizer(), size=10, overlap=0).chunks(page)
    assert [(p.text, p.heading_path) for p in passages] == expected


def _pinned_block(page: int, index: int, physical: int | None, headings: list[str]) -> Block:
    """One block of the pinned pages, chosen by index arithmetic with coprime moduli."""
    seed = page * 31 + index * 7
    kinds = ("paragraph", "list_item", "text", "table", "code", "equation", "heading", "title")
    kind = kinds[(page + index * 3) % len(kinds)]
    length = (1, 3, 9, 27, 61, 140, 2, 650, 5, 17, 33)[seed % 11]
    if kind in ("heading", "title"):
        length = 1 + seed % 5
    words = [f"p{page}b{index}w{i}" for i in range(length)]
    splits: list[SplitBoundary] = []
    if kind in ("paragraph", "list_item", "text"):
        text = " ".join(w + "." if i % (3 + seed % 7) == 2 else w for i, w in enumerate(words))
        splits = list(_sentence_boundaries(text))
    elif kind in ("table", "code"):
        width = 2 + seed % 4
        lines = [" ".join(words[i : i + width]) for i in range(0, length, width)]
        text = "\n".join(lines)
        start = 0
        for number, line in enumerate(lines):
            if kind == "code":
                splits.append(SplitBoundary(kind="line", start=start, end=start + len(line)))
            else:
                row = "header_row" if number == 0 else "row"
                splits.append(SplitBoundary(kind=row, start=start, end=start + len(line)))
                cell = start
                for word in line.split(" "):
                    splits.append(SplitBoundary(kind="cell", start=cell, end=cell + len(word)))
                    cell += len(word) + 1
            start += len(line) + 1
    else:
        text = " ".join(words)
    locator = Locator(page=physical) if physical else Locator(char_start=0, char_end=len(text))
    return Block(
        kind=kind,
        text=text,
        heading_path=tuple(headings),
        order=index,
        locator=locator,
        split_boundaries=tuple(splits),
    )


def _pinned_pages() -> list[Page]:
    pages: list[Page] = []
    for number in range(120):
        physical = None if number % 7 == 3 else number + 1
        headings: list[str] = []
        blocks: list[Block] = []
        for index in range(1 + number % 13):
            block = _pinned_block(number, index, physical, headings)
            # Pages that end in headings, and runs of headings longer than a small window.
            if number % 9 == 4 and index >= number % 13 // 2:
                block = replace(
                    block,
                    kind="heading",
                    text=f"h{number} " * (1 + index % 6) + "end",
                    split_boundaries=(),
                    locator=Locator(page=physical)
                    if physical
                    else Locator(
                        char_start=0, char_end=len(f"h{number} " * (1 + index % 6) + "end")
                    ),
                )
            if number % 11 == 5 and index % 3 == 1 or number == 66:
                block = replace(block, text="", split_boundaries=())
            blocks.append(block)
            if block.kind in ("heading", "title") and block.text:
                headings = [*headings[: (number + index) % 3], block.text]
        pages.append(Page(ordinal=number, physical_page=physical, blocks=tuple(blocks)))
    return pages


@pytest.mark.parametrize(
    ("chunker", "expected"),
    [
        (StructuralChunker, "eb039ef1227906f7f5009d3aed7f52569216ab060e264870f7209941ddd6cc4c"),
        (FixedChunker, "ad20e51058bc2721b8c714b9f0f7323146a6df29abc87dc8ff67813f5dba6d8a"),
    ],
)
def test_the_passages_of_default_and_fixed_are_pinned(
    chunker: type[StructuralChunker | FixedChunker], expected: str
) -> None:
    digest = hashlib.sha256()
    for size, overlap in ((512, 64), (30, 5), (12, 2), (12, 0)):
        split = chunker(OfflineTokenizer(), size=size, overlap=overlap)
        for page in _pinned_pages():
            for passage in split.chunks(page):
                spans = [[s.block_order, s.start, s.end] for s in passage.source_spans]
                row = [
                    passage.text,
                    passage.ranking_text,
                    passage.page,
                    passage.heading_path,
                    spans,
                    passage.token_count,
                ]
                digest.update(json.dumps(row).encode() + b"\n")
    assert digest.hexdigest() == expected


def test_windows_stay_in_their_range_and_end_with_the_heading_they_were_fitted_to() -> None:
    first = " ".join(f"a{i}" for i in range(30))
    second = " ".join(f"b{i}" for i in range(30))
    blocks = tuple(
        Block(kind="paragraph", text=text, heading_path=(), order=i, locator=Locator(page=1))
        for i, text in enumerate((first, second))
    )
    tokenizer = StubTokenizer()
    joined = _joined(tokenizer, Page(ordinal=0, physical_page=1, blocks=blocks))
    assert joined is not None
    start, end = joined.offsets[3][0], joined.offsets[40][1]
    # The token limit of the first window lies past `mark`, and its fitted end before it.
    mark = joined.offsets[3 + 19][0]

    def heading(_start: int, window_end: int) -> tuple[str, ...]:
        return () if window_end > mark else ("early",)

    passages = list(_windows(tokenizer, joined, start, end, size=20, overlap=4, heading=heading))

    assert passages[0].heading_path == ("early",)
    assert passages[0].ranking_text == f"early\n{passages[0].text}"
    assert passages[0].text.startswith("a3 ")
    assert passages[-1].text.endswith("b10")
    for passage in passages:
        assert passage.text in joined.text[start:end]
        assert passage.token_count == tokenizer.count_tokens(passage.ranking_text) <= 20
        for span in passage.source_spans:
            assert span.start >= (start if span.block_order == 0 else 0)
            assert span.end <= len((first, second)[span.block_order])
    assert passages[-1].source_spans[-1].end == end - len(first) - 1
    assert len(passages) > 2
