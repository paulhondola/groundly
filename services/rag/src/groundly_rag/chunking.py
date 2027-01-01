"""Page-local structural chunking with verbatim evidence spans and separate ranking context."""

from __future__ import annotations

import heapq
import math
import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Protocol, runtime_checkable

import numpy as np

from groundly_rag.document import Block, Locator, Page, SplitBoundary
from groundly_rag.embedder import Embedder
from groundly_rag.embedding.embeddings import ModelOutputError, validate_dense_row
from groundly_rag.pins import CHUNK_MAX_TOKENS, EMBEDDING_DIM

__all__ = [
    "Chunker",
    "ChunkingError",
    "FixedChunker",
    "Passage",
    "RustTokenizer",
    "SemanticChunker",
    "SourceSpan",
    "StructuralChunker",
    "Tokenizer",
    "load_tokenizer",
]

_HEADING_KINDS = frozenset({"title", "heading"})
_PROSE_KINDS = frozenset({"paragraph", "list_item", "text"})
# Extraction's own rule, for the blocks it gives without sentence boundaries.
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")
EMBED_UNITS = 32  # units in one call of the embedder


class ChunkingError(Exception):
    """Raised when chunking configuration is invalid or forward progress is impossible."""


@runtime_checkable
class Tokenizer(Protocol):
    """Minimal tokenizer interface for counting tokens and slicing by character offsets."""

    def count_tokens(self, text: str) -> int:
        """Return the total encoded token count for `text`, including special tokens."""
        ...

    def token_offsets(self, text: str) -> tuple[tuple[int, int], ...]:
        """Return character `(start, end)` offsets for content tokens of `text`."""
        ...


class RustTokenizer:
    """Direct `tokenizers.Tokenizer` wrapper matching BGE-M3's trailing-whitespace handling."""

    def __init__(self, raw: object) -> None:
        self._raw = raw

    def count_tokens(self, text: str) -> int:
        return len(self._raw.encode(text.rstrip(), add_special_tokens=True).ids)  # type: ignore[attr-defined]

    def token_offsets(self, text: str) -> tuple[tuple[int, int], ...]:
        return tuple(
            self._raw.encode(text.rstrip(), add_special_tokens=False).offsets  # type: ignore[attr-defined]
        )


def load_tokenizer(model_dir: Path | str) -> RustTokenizer:
    """Load `tokenizer.json` from an installed model directory without importing docling or torch."""
    from tokenizers import Tokenizer as HfTokenizer

    path = Path(model_dir) / "tokenizer.json"
    if not path.is_file():
        raise FileNotFoundError(f"tokenizer.json not found in {model_dir}")
    tok = HfTokenizer.from_file(str(path))
    tok.no_truncation()
    tok.no_padding()
    return RustTokenizer(tok)


@dataclass(frozen=True, slots=True)
class SourceSpan:
    """Exact character span within one source `Block` on a `Page`."""

    block_order: int
    start: int
    end: int
    locator: Locator


@dataclass(frozen=True, slots=True)
class Passage:
    """One immutable page-local evidence passage with separate ranking context."""

    text: str
    ranking_text: str
    page: int | None
    heading_path: tuple[str, ...]
    source_spans: tuple[SourceSpan, ...]
    token_count: int


@runtime_checkable
class Chunker(Protocol):
    """Chunker interface producing page-local `Passage`s from a structured `Page`."""

    def chunks(self, page: Page) -> Iterator[Passage]: ...


def _is_combining(ch: str) -> bool:
    return unicodedata.combining(ch) != 0 or unicodedata.category(ch).startswith("M")


def _extend_past_combining(text: str, pos: int, limit: int) -> int:
    while pos < limit and _is_combining(text[pos]):
        pos += 1
    return pos


def _contiguous_units(
    boundaries: tuple[SplitBoundary, ...],
    *,
    kinds: frozenset[str],
    start: int,
    end: int,
) -> list[tuple[int, int]]:
    """Build contiguous `(u_start, u_end)` spans covering `[start, end)` from `boundaries`."""
    selected = sorted(
        (
            (b.start, b.end)
            for b in boundaries
            if b.kind in kinds and b.start >= start and b.end <= end and b.end > b.start
        ),
        key=lambda span: (span[0], span[1]),
    )
    if not selected:
        return [(start, end)] if end > start else []

    units: list[tuple[int, int]] = []
    cursor = start
    for idx, (u_start, u_end) in enumerate(selected):
        if u_start < cursor:
            continue
        next_start = selected[idx + 1][0] if idx + 1 < len(selected) else end
        span_start = cursor
        span_end = max(u_end, next_start)
        if span_end > span_start:
            units.append((span_start, span_end))
            cursor = span_end
    if cursor < end:
        if units:
            prev_start, _ = units[-1]
            units[-1] = (prev_start, end)
        else:
            units.append((cursor, end))
    return units


def _table_header_context(block: Block) -> tuple[str | None, int]:
    """Return `(header_text, header_end)` for a table's `header_row` boundaries, if any."""
    headers = sorted(
        (b for b in block.split_boundaries if b.kind == "header_row" and b.end > b.start),
        key=lambda b: (b.start, b.end),
    )
    if not headers:
        return None, 0
    header_text = "\n".join(block.text[b.start : b.end] for b in headers)
    return header_text, max(b.end for b in headers)


def _join_ranking(context_prefix: str, evidence_text: str) -> str:
    if context_prefix:
        return f"{context_prefix}\n{evidence_text}"
    return evidence_text


def _context_fits(tokenizer: Tokenizer, candidate: str, max_context_tokens: int) -> bool:
    if not candidate:
        return True
    return len(tokenizer.token_offsets(f"{candidate}\n")) <= max_context_tokens


def _build_context_prefix(
    tokenizer: Tokenizer,
    heading_path: tuple[str, ...],
    max_context_tokens: int,
    *,
    table_header: str | None = None,
) -> str:
    parts: list[str] = []
    if table_header and _context_fits(tokenizer, table_header, max_context_tokens):
        parts.append(table_header)

    kept_headings: list[str] = []
    for heading in reversed(heading_path):
        trial_headings = [heading, *kept_headings]
        heading_str = " > ".join(trial_headings)
        trial_parts = [*parts, heading_str] if parts else [heading_str]
        candidate = "\n".join(trial_parts)
        if _context_fits(tokenizer, candidate, max_context_tokens):
            kept_headings = trial_headings
        else:
            break

    if kept_headings:
        parts.append(" > ".join(kept_headings))
    return "\n".join(parts)


def _fit_token_slice(
    tokenizer: Tokenizer,
    size: int,
    text: str,
    start: int,
    end: int,
    context_prefix: str,
) -> tuple[int, str, int]:
    slice_text = text[start:end]
    offsets = tokenizer.token_offsets(slice_text)
    if not offsets:
        ranking = _join_ranking(context_prefix, slice_text)
        tokens = tokenizer.count_tokens(ranking)
        if tokens > size:
            raise ChunkingError(f"cannot fit empty-offset slice within token budget {size}")
        return end, ranking, tokens

    # Binary search the largest token count k in [1, len(offsets)] that fits in `size`.
    lo = 1
    hi = len(offsets)
    best_cut: int | None = None
    best_ranking = ""
    best_tokens = 0

    while lo <= hi:
        mid = (lo + hi) // 2
        rel_cut = len(slice_text) if mid == len(offsets) else offsets[mid - 1][1]
        rel_cut = _extend_past_combining(slice_text, rel_cut, len(slice_text))
        if rel_cut <= 0:
            lo = mid + 1
            continue
        cand_ranking = _join_ranking(context_prefix, slice_text[:rel_cut])
        cand_tokens = tokenizer.count_tokens(cand_ranking)
        if cand_tokens <= size:
            best_cut = start + rel_cut
            best_ranking = cand_ranking
            best_tokens = cand_tokens
            lo = mid + 1
        else:
            hi = mid - 1

    if best_cut is None or best_cut <= start:
        raise ChunkingError(f"cannot make forward progress within token budget {size}")
    return best_cut, best_ranking, best_tokens


@dataclass(frozen=True, slots=True)
class _Joined:
    """A page as one text, a line break between two blocks, with one tokenization of it."""

    page: int | None
    text: str
    blocks: tuple[tuple[Block, int, int], ...]  # a block, its start and end in `text`
    offsets: tuple[tuple[int, int], ...]


def _joined(tokenizer: Tokenizer, page: Page) -> _Joined | None:
    """Return `page` joined, or None when no block has text."""
    ranges: list[tuple[Block, int, int]] = []
    pos = 0
    for block in page.blocks:
        if not block.text:
            continue
        if ranges:
            pos += 1
        ranges.append((block, pos, pos + len(block.text)))
        pos += len(block.text)
    if not ranges:
        return None
    text = "\n".join(block.text for block, _, _ in ranges)
    return _Joined(page.physical_page, text, tuple(ranges), tokenizer.token_offsets(text))


def _windows(
    tokenizer: Tokenizer,
    joined: _Joined,
    start: int,
    end: int,
    *,
    size: int,
    overlap: int,
    heading: Callable[[int, int], tuple[str, ...]],
) -> Iterator[Passage]:
    """Cut `[start, end)` of a joined page into windows of at most `size` tokens.

    `heading` names a window by its start and end; each window is fitted with the context of
    the heading it ends up with.
    """
    text, blocks, offsets = joined.text, joined.blocks, joined.offsets
    max_context_tokens = math.floor(0.20 * size)
    cursor = start
    while cursor < end:
        tok_idx = bisect_left(offsets, cursor, key=lambda offset: offset[0])
        limit = end
        if tok_idx + size < len(offsets):
            limit = min(offsets[tok_idx + size][0], end)
        path = heading(cursor, limit)
        while True:
            prefix = _build_context_prefix(tokenizer, path, max_context_tokens)
            end_pos, ranking_text, token_count = _fit_token_slice(
                tokenizer, size, text, cursor, limit, prefix
            )
            found = heading(cursor, end_pos)
            if found == path:
                break
            path, limit = found, end_pos  # the window only shrinks, so this ends

        spans: list[SourceSpan] = []
        for idx in range(bisect_right(blocks, cursor, key=lambda item: item[2]), len(blocks)):
            block, b_start, b_end = blocks[idx]
            if b_start >= end_pos:
                break
            low, high = max(cursor, b_start), min(end_pos, b_end)
            if low < high:
                spans.append(SourceSpan(block.order, low - b_start, high - b_start, block.locator))
        yield Passage(
            text=text[cursor:end_pos],
            ranking_text=ranking_text,
            page=joined.page,
            heading_path=path,
            source_spans=tuple(spans),
            token_count=token_count,
        )

        if end_pos >= end:
            break

        if overlap == 0:
            cursor = end_pos
            continue

        end_tok_idx = tok_idx
        while end_tok_idx < len(offsets) and offsets[end_tok_idx][1] <= end_pos:
            end_tok_idx += 1
        if end_tok_idx - tok_idx > overlap:
            cand = offsets[end_tok_idx - overlap][0]
            cand = _extend_past_combining(text, cand, end_pos)
            cursor = cand if cursor < cand < end_pos else end_pos
        else:
            cursor = end_pos


class StructuralChunker:
    """Page-local structural chunker respecting split hierarchy and evidence-first budgets."""

    def __init__(
        self,
        tokenizer: Tokenizer,
        *,
        size: int = CHUNK_MAX_TOKENS,
        overlap: int = 64,
    ) -> None:
        if size <= 0:
            raise ChunkingError(f"chunk size must be positive, got {size}")
        if overlap < 0:
            raise ChunkingError(f"chunk overlap must be non-negative, got {overlap}")
        if overlap >= size:
            raise ChunkingError(f"chunk overlap ({overlap}) must be smaller than size ({size})")
        self._tokenizer = tokenizer
        self._size = size
        self._overlap = overlap
        self._max_context_tokens = math.floor(0.20 * size)

    def chunks(self, page: Page) -> Iterator[Passage]:
        if not page.blocks:
            return

        group: list[Block] = []
        group_heading_path: tuple[str, ...] = ()

        for block in page.blocks:
            if group and self._can_group(group, group_heading_path, block):
                candidate_group = [*group, block]
                candidate_heading = self._group_heading_path(candidate_group)
                candidate_text = "\n".join(b.text for b in candidate_group)
                candidate_ctx = self._build_context_prefix(candidate_heading)
                candidate_ranking = self._join_ranking(candidate_ctx, candidate_text)
                if self._tokenizer.count_tokens(candidate_ranking) <= self._size:
                    group = candidate_group
                    group_heading_path = candidate_heading
                    continue

            if group:
                yield self._emit_group(group, group_heading_path, page.physical_page)
                group = []
                group_heading_path = ()

            single_ctx = self._build_context_prefix(block.heading_path)
            single_ranking = self._join_ranking(single_ctx, block.text)
            if self._tokenizer.count_tokens(single_ranking) <= self._size:
                group = [block]
                group_heading_path = block.heading_path
            else:
                yield from self._split_block(block, page.physical_page)

        if group:
            yield self._emit_group(group, group_heading_path, page.physical_page)

    def _can_group(
        self,
        group: list[Block],
        group_heading_path: tuple[str, ...],
        nxt: Block,
    ) -> bool:
        if nxt.kind in _HEADING_KINDS:
            return False
        if all(b.kind in _HEADING_KINDS for b in group):
            last_heading = group[-1]
            introduced = last_heading.heading_path + (last_heading.text.strip(),)
            return nxt.heading_path == introduced or nxt.heading_path == group_heading_path
        if nxt.heading_path != group_heading_path:
            return False
        return all(b.kind in (_PROSE_KINDS | _HEADING_KINDS) for b in group) and (
            nxt.kind in _PROSE_KINDS
        )

    def _group_heading_path(self, group: list[Block]) -> tuple[str, ...]:
        for b in group:
            if b.kind not in _HEADING_KINDS:
                return b.heading_path
        return group[-1].heading_path

    def _join_ranking(self, context_prefix: str, evidence_text: str) -> str:
        return _join_ranking(context_prefix, evidence_text)

    def _context_fits(self, candidate: str) -> bool:
        return _context_fits(self._tokenizer, candidate, self._max_context_tokens)

    def _build_context_prefix(
        self,
        heading_path: tuple[str, ...],
        *,
        table_header: str | None = None,
    ) -> str:
        return _build_context_prefix(
            self._tokenizer,
            heading_path,
            self._max_context_tokens,
            table_header=table_header,
        )

    def _emit_group(
        self,
        group: list[Block],
        heading_path: tuple[str, ...],
        physical_page: int | None,
    ) -> Passage:
        evidence_text = "\n".join(b.text for b in group)
        context_prefix = self._build_context_prefix(heading_path)
        ranking_text = self._join_ranking(context_prefix, evidence_text)
        token_count = self._tokenizer.count_tokens(ranking_text)
        if token_count > self._size:
            raise ChunkingError(
                f"grouped passage token count {token_count} exceeds budget {self._size}"
            )
        spans = tuple(SourceSpan(b.order, 0, len(b.text), b.locator) for b in group)
        return Passage(
            text=evidence_text,
            ranking_text=ranking_text,
            page=physical_page,
            heading_path=heading_path,
            source_spans=spans,
            token_count=token_count,
        )

    def _block_units(self, block: Block) -> list[tuple[int, int]]:
        n = len(block.text)
        if block.kind == "table":
            return _contiguous_units(
                block.split_boundaries,
                kinds=frozenset({"header_row", "row"}),
                start=0,
                end=n,
            )
        if block.kind == "code":
            return _contiguous_units(
                block.split_boundaries,
                kinds=frozenset({"line"}),
                start=0,
                end=n,
            )
        if block.kind in _PROSE_KINDS:
            return _contiguous_units(
                block.split_boundaries,
                kinds=frozenset({"sentence"}),
                start=0,
                end=n,
            )
        return [(0, n)] if n > 0 else []

    def _split_block(self, block: Block, physical_page: int | None) -> Iterator[Passage]:
        text = block.text
        n = len(text)
        if n == 0:
            return

        units = self._block_units(block)
        offsets = self._tokenizer.token_offsets(text)
        table_header, header_end = (
            _table_header_context(block) if block.kind == "table" else (None, 0)
        )
        heading_context = self._build_context_prefix(block.heading_path)
        table_context = (
            self._build_context_prefix(block.heading_path, table_header=table_header)
            if table_header and header_end < n
            else heading_context
        )

        cursor = 0
        unit_idx = 0
        while cursor < n:
            while unit_idx < len(units) and units[unit_idx][1] <= cursor:
                unit_idx += 1

            context_prefix = table_context if cursor >= header_end else heading_context

            end_pos, ranking_text, token_count = self._pack_from_cursor(
                block=block,
                units=units,
                offsets=offsets,
                unit_idx=unit_idx,
                cursor=cursor,
                context_prefix=context_prefix,
            )

            yield Passage(
                text=text[cursor:end_pos],
                ranking_text=ranking_text,
                page=physical_page,
                heading_path=block.heading_path,
                source_spans=(SourceSpan(block.order, cursor, end_pos, block.locator),),
                token_count=token_count,
            )

            if end_pos >= n:
                break

            cursor = self._next_cursor_with_progress(
                block=block,
                units=units,
                offsets=offsets,
                prev_start=cursor,
                prev_end=end_pos,
                heading_context=heading_context,
                table_context=table_context,
                header_end=header_end,
            )

    def _pack_from_cursor(
        self,
        *,
        block: Block,
        units: list[tuple[int, int]],
        offsets: tuple[tuple[int, int], ...],
        unit_idx: int,
        cursor: int,
        context_prefix: str,
    ) -> tuple[int, str, int]:
        text = block.text
        best_end: int | None = None
        best_ranking = ""
        best_tokens = 0
        token_limit = self._token_window_end(text, offsets, cursor, context_prefix)

        for idx in range(unit_idx, len(units)):
            cand_end = units[idx][1]
            if cand_end <= cursor:
                continue
            if cand_end > token_limit:
                break
            cand_ranking = self._join_ranking(context_prefix, text[cursor:cand_end])
            cand_tokens = self._tokenizer.count_tokens(cand_ranking)
            if cand_tokens <= self._size:
                best_end = cand_end
                best_ranking = cand_ranking
                best_tokens = cand_tokens
            else:
                break

        if best_end is not None:
            return best_end, best_ranking, best_tokens

        # First unit itself overflows: try cell boundaries for tables, then token-offset slicing.
        first_end = units[unit_idx][1] if unit_idx < len(units) else len(text)
        if block.kind == "table":
            cell_units = _contiguous_units(
                block.split_boundaries,
                kinds=frozenset({"cell"}),
                start=cursor,
                end=first_end,
            )
            if len(cell_units) > 1:
                for _, c_end in cell_units:
                    if c_end > token_limit:
                        break
                    cand_ranking = self._join_ranking(context_prefix, text[cursor:c_end])
                    cand_tokens = self._tokenizer.count_tokens(cand_ranking)
                    if cand_tokens <= self._size:
                        best_end = c_end
                        best_ranking = cand_ranking
                        best_tokens = cand_tokens
                    else:
                        break
                if best_end is not None:
                    return best_end, best_ranking, best_tokens
                first_end = cell_units[0][1]

        return _fit_token_slice(
            self._tokenizer,
            self._size,
            text,
            cursor,
            min(first_end, token_limit),
            context_prefix,
        )

    def _token_window_end(
        self,
        text: str,
        offsets: tuple[tuple[int, int], ...],
        start: int,
        context_prefix: str,
    ) -> int:
        # Reuse block offsets to bound each packing probe, including overlap lookahead.
        # Retokenize the window and candidates because a new start can change tokenization.
        first = bisect_right(offsets, start, key=lambda offset: offset[1])
        width = 2 * self._size
        while first + width < len(offsets):
            end = _extend_past_combining(text, offsets[first + width - 1][1], len(text))
            ranking = self._join_ranking(context_prefix, text[start:end])
            if self._tokenizer.count_tokens(ranking) > self._size:
                return end
            width *= 2
        return len(text)

    def _next_cursor_with_progress(
        self,
        *,
        block: Block,
        units: list[tuple[int, int]],
        offsets: tuple[tuple[int, int], ...],
        prev_start: int,
        prev_end: int,
        heading_context: str,
        table_context: str,
        header_end: int,
    ) -> int:
        if self._overlap == 0:
            return prev_end

        text = block.text
        chunk_text = text[prev_start:prev_end]
        chunk_offsets = self._tokenizer.token_offsets(chunk_text)
        if len(chunk_offsets) <= 1:
            return prev_end

        # Prefer unit boundaries in [min_unit_start, prev_end) first, then tok_start and
        # smaller-overlap token positions as fallback.
        tok_start: int | None = None
        if len(chunk_offsets) > self._overlap:
            candidate = _extend_past_combining(
                text, prev_start + chunk_offsets[-self._overlap][0], prev_end
            )
            if candidate >= prev_end:
                min_unit_start = prev_end
            else:
                min_unit_start = max(candidate, prev_start + 1)
                if prev_start < candidate < prev_end:
                    tok_start = candidate
        else:
            min_unit_start = prev_start + 1

        seen: set[int] = set()
        ordered: list[int] = []
        unit_start = bisect_right(units, min_unit_start - 1, key=lambda unit: unit[0])
        unit_end = bisect_right(units, prev_end - 1, key=lambda unit: unit[0])
        for pos, _ in units[unit_start:unit_end]:
            seen.add(pos)
            ordered.append(pos)

        if tok_start is not None and tok_start not in seen:
            seen.add(tok_start)
            ordered.append(tok_start)

        # Also add progressively smaller token overlaps if needed.
        step = max(1, self._overlap // 2)
        for back in range(self._overlap - step, 0, -step):
            if len(chunk_offsets) > back:
                pos = _extend_past_combining(text, prev_start + chunk_offsets[-back][0], prev_end)
                if prev_start < pos < prev_end and pos not in seen:
                    seen.add(pos)
                    ordered.append(pos)
        ordered.append(prev_end)

        for cand in ordered:
            if cand >= prev_end:
                return prev_end
            ctx = table_context if cand >= header_end else heading_context
            unit_idx = bisect_right(units, cand, key=lambda unit: unit[1])
            next_end, _, _ = self._pack_from_cursor(
                block=block,
                units=units,
                offsets=offsets,
                unit_idx=unit_idx,
                cursor=cand,
                context_prefix=ctx,
            )
            if next_end > prev_end:
                return cand

        return prev_end


class FixedChunker:
    """Page-local fixed-size token window chunker resetting at page and file boundaries."""

    def __init__(
        self,
        tokenizer: Tokenizer,
        *,
        size: int = CHUNK_MAX_TOKENS,
        overlap: int = 64,
    ) -> None:
        if size <= 0:
            raise ChunkingError(f"chunk size must be positive, got {size}")
        if size > CHUNK_MAX_TOKENS:
            raise ChunkingError(f"chunk size ({size}) exceeds encoder budget ({CHUNK_MAX_TOKENS})")
        if overlap < 0:
            raise ChunkingError(f"chunk overlap must be non-negative, got {overlap}")
        max_context_tokens = math.floor(0.20 * size)
        special_tokens = tokenizer.count_tokens("")
        usable_capacity = size - special_tokens - max_context_tokens
        if overlap >= usable_capacity:
            raise ChunkingError(
                f"chunk overlap ({overlap}) must be smaller than usable capacity ({usable_capacity})"
            )
        self._tokenizer = tokenizer
        self._size = size
        self._overlap = overlap

    def chunks(self, page: Page) -> Iterator[Passage]:
        joined = _joined(self._tokenizer, page)
        if joined is None:
            return
        named = [
            (end, block.heading_path)
            for block, _, end in joined.blocks
            if block.kind not in _HEADING_KINDS
        ]
        last = joined.blocks[-1][0].heading_path

        def heading(start: int, _end: int) -> tuple[str, ...]:
            # The window's first text names it, even past the window's end: a heading's own
            # path doesn't include the heading.
            idx = bisect_right(named, start, key=lambda item: item[0])
            return named[idx][1] if idx < len(named) else last

        yield from _windows(
            self._tokenizer,
            joined,
            0,
            len(joined.text),
            size=self._size,
            overlap=self._overlap,
            heading=heading,
        )


def _sentence_boundaries(text: str) -> tuple[SplitBoundary, ...]:
    """The sentences of `text`, as extraction finds them."""
    breaks = [(m.start(), m.end()) for m in _SENTENCE_BREAK.finditer(text)]
    starts = [0, *(end for _, end in breaks)]
    ends = [*(start for start, _ in breaks), len(text)]
    return tuple(
        SplitBoundary("sentence", start, end)
        for start, end in zip(starts, ends, strict=True)
        if end > start
    )


def _semantic_units(joined: _Joined) -> list[tuple[int, int]]:
    """The spans of a joined page that are compared with each other: a sentence of prose or a
    whole other block, each with the headings before it. Headings that end the page form one."""
    units: list[tuple[int, int]] = []
    waiting: int | None = None  # where the first heading without its text starts
    end = 0
    for block, start, end in joined.blocks:
        if block.kind in _HEADING_KINDS:
            waiting = start if waiting is None else waiting
            continue
        if block.kind in _PROSE_KINDS:
            found = _contiguous_units(
                block.split_boundaries
                if any(b.kind == "sentence" for b in block.split_boundaries)
                else _sentence_boundaries(block.text),
                kinds=frozenset({"sentence"}),
                start=0,
                end=len(block.text),
            )
        else:
            found = [(0, len(block.text))]
        spans = [(start + low, start + high) for low, high in found]
        if waiting is not None:
            spans[0] = (waiting, spans[0][1])
            waiting = None
        units += spans
    if waiting is not None:
        units.append((waiting, end))
    return units


def _join_short(tokens: list[int], cuts: list[float], minimum: int) -> list[int]:
    """The pieces that begin a joined piece. `cuts[i]` is the similarity at the cut before piece
    i; `cuts[0]` isn't read. The smallest piece joins first, the first one of equals."""
    count = len(tokens)
    tokens = list(tokens)
    before, after = list(range(-1, count - 1)), list(range(1, count + 1))
    gone = [False] * count
    short = [(size, i) for i, size in enumerate(tokens) if size < minimum]
    heapq.heapify(short)
    while short:
        size, i = heapq.heappop(short)
        if gone[i] or size != tokens[i]:
            continue  # it joined another piece, or grew, after this entry was made
        left, right = before[i], after[i]
        if left < 0 and right == count:
            break
        if right == count or (left >= 0 and cuts[i] >= cuts[right]):
            keep, lost = left, i
        else:
            keep, lost = i, right
        tokens[keep] += tokens[lost]
        gone[lost] = True
        after[keep] = after[lost]
        if after[lost] < count:
            before[after[lost]] = keep
        if tokens[keep] < minimum:
            heapq.heappush(short, (tokens[keep], keep))
    return [i for i in range(count) if not gone[i]]


class SemanticChunker:
    """Page-local chunker that cuts where neighbouring sentences are least alike. Its passages
    don't overlap."""

    def __init__(
        self,
        tokenizer: Tokenizer,
        embedder: Embedder,
        *,
        size: int = CHUNK_MAX_TOKENS,
        minimum: int = 64,
        cutoff_percent: int = 43,
    ) -> None:
        self._tokenizer = tokenizer
        self._embedder = embedder
        self._size = size
        self._minimum = minimum
        self._cutoff_percent = cutoff_percent

    def chunks(self, page: Page) -> Iterator[Passage]:
        joined = _joined(self._tokenizer, page)
        if joined is None:
            return
        units = _semantic_units(joined)
        firsts, cuts = [0], [0.0]  # each piece's first unit, and the similarity before it
        for unit, similarity in enumerate(self._similarities(joined.text, units), 1):
            if similarity < self._cutoff_percent / 100:
                firsts.append(unit)
                cuts.append(similarity)
        pieces = [(units[a][0], units[b - 1][1]) for a, b in pairwise([*firsts, len(units)])]

        def ended(position: int) -> int:
            # A token can begin at the space before its word, so it counts where it ends.
            return bisect_right(joined.offsets, position, key=lambda offset: offset[1])

        tokens = [ended(end) - ended(start) for start, end in pieces]
        kept = _join_short(tokens, cuts, self._minimum)

        def heading(start: int, end: int) -> tuple[str, ...]:
            blocks = joined.blocks
            idx = bisect_right(blocks, start, key=lambda item: item[2])
            path = blocks[min(idx, len(blocks) - 1)][0].heading_path
            for i in range(idx, len(blocks)):
                block, b_start, b_end = blocks[i]
                if b_start >= end:
                    break
                path = block.heading_path
                inside = block.text[max(start, b_start) - b_start : min(end, b_end) - b_start]
                if block.kind not in _HEADING_KINDS and inside.strip():
                    break
            return path

        for first, following in pairwise([*kept, len(pieces)]):
            yield from _windows(
                self._tokenizer,
                joined,
                pieces[first][0],
                pieces[following - 1][1],
                size=self._size,
                overlap=0,
                heading=heading,
            )

    def _similarities(self, text: str, units: list[tuple[int, int]]) -> Iterator[float]:
        """The product of each unit's dense vector with the next one's."""
        if len(units) < 2:
            return
        previous = None
        for at in range(0, len(units), EMBED_UNITS):
            texts = [text[start:end] for start, end in units[at : at + EMBED_UNITS]]
            rows = self._embedder.encode(texts)
            if len(rows) != len(texts):
                raise ModelOutputError(f"embedder returned {len(rows)} rows for {len(texts)} units")
            for dense, _ in rows:
                row = validate_dense_row(dense, expected_dim=EMBEDDING_DIM, as_numpy=True)
                if previous is not None:
                    yield float(np.dot(previous, row))
                previous = row
