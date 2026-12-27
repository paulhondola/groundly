"""Where a citation's text stands in a file: its pages rebuilt from the stored passages."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from groundly_rag.chunking import SourceSpan

# A shorter text counts only where it fills whole lines or is a whole passage.
ANYWHERE_CHARS = 100


@dataclass(frozen=True, slots=True)
class StoredPassage:
    id: int  # its order in the file
    handle: str
    page: int | None
    heading_path: str | None
    text: str
    spans: tuple[SourceSpan, ...]  # empty when the index has none


@dataclass(frozen=True, slots=True)
class Place:
    page: int | None
    passage: StoredPassage | None  # the one behind the handle; None when no single one holds it


class Wanted(Protocol):
    """A citation to look for. `current`: its text is known to stand on `page`."""

    @property
    def text(self) -> str: ...
    @property
    def page(self) -> int | None: ...
    @property
    def current(self) -> bool: ...


def rebuild(passages: Sequence[StoredPassage]) -> tuple[str, list[int]] | None:
    """A page's text and where each passage starts in it, or None when anything doesn't fit.
    Nothing is sized to a number in a span: an imported index can hold any number there."""
    page = passages[0].page

    def key(s: SourceSpan) -> tuple[int, ...]:
        # A file without page numbers is ordered by position, so its parts form one page.
        if page is not None:
            return (s.block_order,)
        return (s.locator.char_start or 0, s.block_order)

    for p in passages:
        if not p.spans or any(
            s.locator.page != page or (page is None and s.locator.char_start is None)
            for s in p.spans
        ):
            return None
    order = sorted({key(s) for p in passages for s in p.spans})
    if page is not None and order != [(n,) for n in range(len(order))]:
        return None
    pieces: dict[tuple[int, ...], list[tuple[int, str]]] = {k: [] for k in order}
    leads = []
    for p in passages:
        widths = [s.end - s.start for s in p.spans]
        extra = len(p.text) - sum(widths) - (len(widths) - 1)
        first = p.spans[0]
        # A break that could stand before or after counts as the one before.
        lead = int(
            extra > 0 and first.start == 0 and key(first) != order[0] and p.text.startswith("\n")
        )
        if min(widths) < 0 or extra - lead not in (0, 1) or (extra > lead and p.text[-1] != "\n"):
            return None
        at = lead
        for n, (span, width) in enumerate(zip(p.spans, widths, strict=True)):
            if n:
                if p.text[at] != "\n":
                    return None
                at += 1
            pieces[key(span)].append((span.start, p.text[at : at + width]))
            at += width
        leads.append(lead)
    parts: list[str] = []
    starts: dict[tuple[int, ...], int] = {}
    size = 0
    for k in order:
        gap = int(k != order[0]) if page is not None else k[0] - size
        if gap not in (0, 1):
            return None
        parts.append("\n" * gap)
        size += gap
        starts[k] = size
        done = 0
        for start, piece in sorted(pieces[k]):
            if start > done:
                return None  # characters are missing inside the block
            new = piece[done - start :]
            parts.append(new)
            done += len(new)
        size += done
    text = "".join(parts)
    places = [
        starts[key(p.spans[0])] + p.spans[0].start - lead
        for p, lead in zip(passages, leads, strict=True)
    ]
    if any(
        at < 0 or not text.startswith(p.text, at) for p, at in zip(passages, places, strict=True)
    ):
        return None
    return text, places


class _Page:
    def __init__(self, passages: list[StoredPassage]) -> None:
        rebuilt = rebuild(passages)
        self.text = None if rebuilt is None else rebuilt[0]
        starts = [0] * len(passages) if rebuilt is None else rebuilt[1]
        self.by_start = sorted(zip(passages, starts, strict=True), key=lambda pair: pair[1])
        # In the order a handle is chosen: shortest first, then first in the file.
        self.shortest = sorted(passages, key=lambda p: (len(p.text), p.id))
        self.whole: dict[str, StoredPassage] = {}
        for p in passages:
            self.whole.setdefault(p.text, p)

    def containing(self, text: str) -> StoredPassage | None:
        return next((p for p in self.shortest if text in p.text), None)

    def _covering(
        self, filled: re.Pattern[str], match: re.Match[str], lead: int, text: str
    ) -> StoredPassage | None:
        """The passage that covers one of the places of `text` from end to end. The places only
        move forward with the passages' starts: a repeated line has too many to collect."""
        assert self.text is not None
        best: StoredPassage | None = None
        place = match.end() - lead
        for passage, start in self.by_start:
            if text not in passage.text:
                continue
            if place < start:
                found = filled.search(self.text, self.text.rfind("\n", 0, start) + 1)
                while found and found.end() - lead < start:
                    found = filled.search(self.text, found.end() + 1)
                if not found:
                    break
                place = found.end() - lead
            if place + len(text) <= start + len(passage.text) and (
                best is None or (len(passage.text), passage.id) < (len(best.text), best.id)
            ):
                best = passage
        return best

    def find(self, text: str, current: bool) -> Place | None:
        number = self.shortest[0].page
        if identical := self.whole.get(text):
            return Place(number, identical)
        anywhere = len(text) >= ANYWHERE_CHARS
        if self.text is None:
            passage = self.containing(text) if anywhere else None
            return Place(number, passage) if passage else None
        if text not in self.text:
            return None
        if anywhere:
            return Place(number, self.containing(text))
        if core := text.strip():
            before = text[: len(text) - len(text.lstrip())]
            after = text[len(before) + len(core) :]
            # Matches once a line that `text` fills; the place is `len(before)` before its end.
            filled = re.compile(
                rf"^[^\S\n]*(?<={re.escape(before)})(?={re.escape(core + after)})"
                rf"(?={re.escape(core)}[^\S\n]*$)",
                re.MULTILINE,
            )
            if match := filled.search(self.text):
                return Place(number, self._covering(filled, match, len(before), text))
        return Place(number, self.containing(text)) if current else None


def find(passages: Sequence[StoredPassage], citations: Sequence[Wanted]) -> list[Place | None]:
    """For each citation its page and the passage behind the handle, or None."""
    grouped: dict[int | None, list[StoredPassage]] = {}
    for p in passages:
        grouped.setdefault(p.page, []).append(p)
    numbers = sorted(grouped, key=lambda n: (n is not None, n or 0))
    pages: dict[int | None, _Page] = {}

    def on(number: int | None, citation: Wanted) -> Place | None:
        if number not in pages:
            pages[number] = _Page(grouped[number])
        return pages[number].find(citation.text, citation.current)

    def place(citation: Wanted) -> Place | None:
        own = [citation.page] if citation.page in grouped else []
        rest = [] if citation.current else [n for n in numbers if n != citation.page]
        return next((found for n in own + rest if (found := on(n, citation))), None)

    return [place(c) for c in citations]
