"""What both gates share: a passage as the index returns it, the state of its file, and the
snapshot a gate stores. Whether a stored passage still matches its file is decided here."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

REPRESENTATION = "default"

EvidenceState = Literal["current", "changed", "removed"]


class MaterialChanged(RuntimeError):
    def __init__(self, relative_path: str) -> None:
        super().__init__(
            f"{relative_path} changed while the map was being checked — nothing was stored, "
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


@dataclass(frozen=True)
class FileState:
    """A material as Core last scanned it."""

    sha256: str
    present: bool  # the scan found the file
    indexed: bool  # the index did this revision
    cause: str | None  # why a found file has no text to read; None for a searchable or absent one


Files = Mapping[tuple[str, str], FileState]  # keyed by (source, relative_path)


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
class Unconfirmed:
    """A stored passage whose file has a revision it has not been looked for in, or whose
    confirmation lacks the handle."""

    handle: str
    source: str
    relative_path: str
    sha256: str  # the file's present revision
    page: int | None  # the snapshot's
    text: str


@dataclass(frozen=True)
class Confirmation:
    """The passage's exact text was found in revision `sha256`, on `page`, as `new_handle`.
    `handle` still names the snapshot."""

    handle: str
    sha256: str
    page: int | None
    new_handle: str


def usable(passage: Passage, files: Files) -> bool:
    """Whether a gate may accept the passage: its file was found, and is indexed at the passage's
    revision."""
    file = files.get((passage.source, passage.relative_path))
    return file is not None and file.present and file.indexed and file.sha256 == passage.sha256


def evidence_state(sha256: str, confirmed: str | None, file: FileState | None) -> EvidenceState:
    """`sha256` is the revision a passage was taken from, `confirmed` a later one in which its
    exact text was found again."""
    if file is None or not file.present:
        return "removed"
    return "current" if file.sha256 in (sha256, confirmed) else "changed"
