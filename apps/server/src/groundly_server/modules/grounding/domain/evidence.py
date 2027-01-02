"""What both gates share: a passage as the index returns it, the state of its file, and the
snapshot a gate stores. Whether a stored passage still matches its file is decided here."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

EvidenceState = Literal["current", "changed", "removed"]
# A confirmation holding this in place of a revision says the opposite: a restore didn't find the
# passage's text in its backup's index, so it reads as changed, at its own revision too, until a
# lookup finds it. It is never dumped.
NOT_FOUND = ""


class MaterialChanged(RuntimeError):
    def __init__(self, relative_path: str) -> None:
        super().__init__(
            f"{relative_path!r} changed while the map was being checked — nothing was stored, "
            "submit the map again"
        )


class PassageMismatch(RuntimeError):
    def __init__(self) -> None:
        super().__init__(
            "the index returned different text for a saved passage — nothing was stored"
        )


@dataclass(frozen=True)
class Passage:
    handle: str
    source: str
    relative_path: str
    sha256: str
    page: int | None
    heading_path: str | None
    text: str
    score: float = 0.0  # 0 for a passage that was looked up, not ranked
    indexed_at: str | None = None  # when its file's outcome was written, read before RAG was asked


@dataclass(frozen=True)
class FileState:
    """A material as Core last scanned it."""

    sha256: str
    present: bool  # the scan found the file
    indexed: bool  # the index did this revision
    cause: str | None  # why a found file has no text to read; None for a searchable or absent one


Files = Mapping[tuple[str, str], FileState]  # keyed by (source, relative_path)


def file_state(
    subject: str,
    *,
    sha256: str,
    available: bool,
    status: str | None,
    outcome_sha256: str | None,
    error: str | None,
    unread_cause: Callable[[str, str | None, bool, str | None], str],
) -> FileState:
    """`status` and `error` are the outcome of the course's index at `outcome_sha256`, which
    counts only at the file's present revision. `unread_cause` words why a file has no text; it
    is handed in because the domain may not import the module that has it."""
    current = status if outcome_sha256 == sha256 else None
    changed = outcome_sha256 is not None and outcome_sha256 != sha256
    cause = None
    if available and current != "indexed":
        cause = unread_cause(subject, current, changed, error)
    return FileState(sha256, available, current == "indexed", cause)


@dataclass(frozen=True)
class Evidence:
    """A stored passage as it reads today: `page` follows it into the confirmed revision, and
    `handle` is the one the index holds for it now, or None."""

    source: str
    relative_path: str
    page: int | None
    heading_path: str | None
    text: str
    state: EvidenceState
    handle: str | None
    indexed: bool  # the file's material has the status `indexed`


@dataclass(frozen=True)
class LookupFile:
    """A file to look citations up in, with the outcome its answers are stored under."""

    source: str
    relative_path: str
    sha256: str
    indexed_at: str


@dataclass(frozen=True)
class Wanted:
    """A citation without a handle that counts. `key` names it and is never shown or sent."""

    id: int  # only pages through the rows
    key: str
    page: int | None  # where it stands now if current, else the snapshot's
    text: str
    current: bool
    own_page: bool  # current, or taken from the file's present revision: only `page` counts
    marked: bool  # a mark at the file's revision is what makes it read as changed


@dataclass(frozen=True)
class Found:
    """What a lookup learned about one citation. `handle` is None when no single passage holds
    the text."""

    key: str
    found: bool
    page: int | None
    handle: str | None
    mark: bool = False  # not found, and the citation is to be marked `NOT_FOUND`


def usable(passage: Passage, files: Files) -> bool:
    """Whether a gate may accept the passage: its file was found, and is indexed at the passage's
    revision."""
    file = files.get((passage.source, passage.relative_path))
    return file is not None and file.present and file.indexed and file.sha256 == passage.sha256


def changed_by_mark(confirmed: str | None, present: str | None, marked: str | None) -> bool:
    """Whether the mark is what makes this citation changed: it names the file's present
    revision, and no confirmation there or empty one decides first."""
    return present is not None and present == marked and confirmed not in (NOT_FOUND, present)


def evidence_state(
    sha256: str, confirmed: str | None, present: str | None, marked: str | None
) -> EvidenceState:
    """`sha256` is the revision a passage was taken from, `confirmed` a later one in which its
    exact text was found again, `present` the file's revision, None for a file the last scan
    didn't find, and `marked` the revision at which the text wasn't found in an index."""
    if present is None:
        return "removed"
    if confirmed == NOT_FOUND:
        return "changed"
    if present == confirmed:
        return "current"
    if changed_by_mark(confirmed, present, marked):
        return "changed"
    return "current" if present == sha256 else "changed"


def standing(
    sha256: str,
    page: int | None,
    confirmed: str | None,
    confirmed_page: int | None,
    present: str | None,
    marked: str | None,
) -> tuple[EvidenceState, int | None]:
    """A stored passage's state and the page it is on today: the confirmed one only while the
    file is at the revision that was confirmed."""
    state = evidence_state(sha256, confirmed, present, marked)
    moved = state == "current" and confirmed == present
    return state, confirmed_page if moved else page
