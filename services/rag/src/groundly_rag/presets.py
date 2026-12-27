"""The presets an index is built from: each a chunker with the settings it was built with.

A preset's name is the name of its index's folder. Only this service knows the names."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from groundly_rag.chunking import Chunker, FixedChunker, StructuralChunker, Tokenizer
from groundly_rag.embedder import Embedder


@dataclass(frozen=True)
class BuiltWith:
    """What an index's manifest.json records under "built_with"."""

    chunker: str
    version: int
    settings: Mapping[str, int]


@dataclass(frozen=True)
class Preset:
    """`build` must not call the embedder: only splitting a page may."""

    name: str
    title: str
    built_with: BuiltWith
    build: Callable[[Tokenizer, Embedder], Chunker]
    offered: bool = True


PRESETS: tuple[Preset, ...] = (
    Preset(
        "default",
        "Standard",
        BuiltWith("structural", 1, {"size": 512, "overlap": 64}),
        lambda tokenizer, _embedder: StructuralChunker(tokenizer, size=512, overlap=64),
    ),
    Preset(
        "fixed",
        "Fixed-size",
        BuiltWith("fixed", 1, {"size": 512, "overlap": 64}),
        lambda tokenizer, _embedder: FixedChunker(tokenizer, size=512, overlap=64),
        offered=False,
    ),
)

# What an index that records nothing was built with.
UNRECORDED = BuiltWith("structural", 1, {"size": 512, "overlap": 64})
# The value every index had for a setting before that setting existed.
SETTINGS_BEFORE: Mapping[str, int] = {}


def recorded(manifest: Mapping[str, Any]) -> BuiltWith | None:
    """None for a record that can't be read, so it differs from every preset."""
    if "built_with" not in manifest:
        return UNRECORDED
    match manifest["built_with"]:
        case {"chunker": str(chunker), "version": int(version), "settings": dict(settings)}:
            return BuiltWith(chunker, version, settings)
    return None


def same(record: BuiltWith | None, wanted: BuiltWith) -> bool:
    if record is None:
        return False
    before = {key: SETTINGS_BEFORE[key] for key in wanted.settings if key in SETTINGS_BEFORE}
    return (record.chunker, record.version, {**before, **record.settings}) == (
        wanted.chunker,
        wanted.version,
        dict(wanted.settings),
    )


class NotOffered(Exception):
    """A preset this service doesn't offer; the message names it and the offered ones."""


def find(presets: Mapping[str, Preset], name: str) -> Preset:
    """`presets` holds the offered ones."""
    try:
        return presets[name]
    except KeyError:
        raise NotOffered(
            f"the preset `{name}` isn't offered — use one of: {', '.join(presets)}"
        ) from None
