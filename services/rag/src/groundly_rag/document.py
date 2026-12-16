"""Engine-independent intermediate document contract for verified extraction and chunking."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, TypeGuard

DOCUMENT_SCHEMA_VERSION = 1


class InvalidDocument(Exception):
    """Raised when an intermediate document or stream violates contract invariants."""


def is_strict_int(value: object) -> TypeGuard[int]:
    """Return True for integers, excluding booleans."""
    return isinstance(value, int) and not isinstance(value, bool)


def _freeze_json_value(value: Any, *, field_name: str) -> Any:
    """Validate and freeze JSON-compatible values into immutable structures."""
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise InvalidDocument(f"{field_name} must not contain non-finite floats")
        return value
    if isinstance(value, Mapping):
        frozen: dict[str, Any] = {}
        for key in sorted(value.keys()):
            if not isinstance(key, str):
                raise InvalidDocument(f"{field_name} mapping keys must be strings")
            frozen[key] = _freeze_json_value(value[key], field_name=field_name)
        return MappingProxyType(frozen)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json_value(item, field_name=field_name) for item in value)
    raise InvalidDocument(f"{field_name} contains unsupported type {type(value).__name__}")


def _thaw_json_value(value: Any) -> Any:
    """Convert frozen mapping/tuple values back into plain dicts/lists for JSON encoding."""
    if isinstance(value, Mapping):
        return {k: _thaw_json_value(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json_value(item) for item in value]
    return value


def canonical_json_bytes(obj: object) -> bytes:
    """Serialize obj to canonical UTF-8 JSON with sorted keys and compact separators."""
    try:
        text = json.dumps(
            obj,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
            ensure_ascii=False,
        )
    except (TypeError, ValueError) as exc:
        raise InvalidDocument(f"document is not canonical JSON serializable: {exc}") from exc
    return text.encode("utf-8")


def _require_non_empty_str(value: object, *, field_name: str) -> str:
    if not isinstance(value, str) or not value:
        raise InvalidDocument(f"{field_name} must be a non-empty string")
    return value


@dataclass(frozen=True, slots=True)
class DocumentKey:
    """Immutable cache and stream identity binding source revision, adapter, models and settings."""

    source: str
    relative_path: str
    source_sha256: str
    adapter: str
    adapter_version: str
    model_revisions: Mapping[str, str]
    format: str
    settings: Mapping[str, Any]
    schema: int = DOCUMENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_non_empty_str(self.source, field_name="source")
        _require_non_empty_str(self.relative_path, field_name="relative_path")
        _require_non_empty_str(self.source_sha256, field_name="source_sha256")
        _require_non_empty_str(self.adapter, field_name="adapter")
        _require_non_empty_str(self.adapter_version, field_name="adapter_version")
        _require_non_empty_str(self.format, field_name="format")
        if not is_strict_int(self.schema) or self.schema <= 0:
            raise InvalidDocument("schema must be a positive integer")
        if not isinstance(self.model_revisions, Mapping):
            raise InvalidDocument("model_revisions must be a mapping")
        frozen_models: dict[str, str] = {}
        for k in sorted(self.model_revisions.keys()):
            v = self.model_revisions[k]
            if not isinstance(k, str) or not k or not isinstance(v, str) or not v:
                raise InvalidDocument("model_revisions must map non-empty strings to strings")
            frozen_models[k] = v
        object.__setattr__(self, "model_revisions", MappingProxyType(frozen_models))

        if not isinstance(self.settings, Mapping):
            raise InvalidDocument("settings must be a mapping")
        object.__setattr__(
            self,
            "settings",
            _freeze_json_value(self.settings, field_name="settings"),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return a plain JSON-serializable dictionary representation."""
        return {
            "source": self.source,
            "relative_path": self.relative_path,
            "source_sha256": self.source_sha256,
            "adapter": self.adapter,
            "adapter_version": self.adapter_version,
            "model_revisions": dict(self.model_revisions),
            "format": self.format,
            "settings": _thaw_json_value(self.settings),
            "schema": self.schema,
        }

    def digest(self) -> str:
        """Compute the canonical SHA-256 hex digest of this document key."""
        return hashlib.sha256(canonical_json_bytes(self.to_dict())).hexdigest()


@dataclass(frozen=True, slots=True)
class Locator:
    """Source coordinate for a block: 1-based physical page and/or character offsets."""

    page: int | None = None
    char_start: int | None = None
    char_end: int | None = None

    def __post_init__(self) -> None:
        if self.page is not None and (not is_strict_int(self.page) or self.page <= 0):
            raise InvalidDocument("locator.page must be a positive integer or None")
        if (self.char_start is None) != (self.char_end is None):
            raise InvalidDocument("locator.char_start and char_end must both be set or both None")
        if self.char_start is not None:
            if not is_strict_int(self.char_start) or self.char_start < 0:
                raise InvalidDocument("locator.char_start must be a non-negative integer")
            if not is_strict_int(self.char_end) or self.char_end < self.char_start:
                raise InvalidDocument("locator.char_end must be >= char_start")
        if self.page is None and self.char_start is None:
            raise InvalidDocument("locator must specify page and/or character offsets")


@dataclass(frozen=True, slots=True)
class SplitBoundary:
    """Character span within Block.text marking an atomic split unit (sentence, row, item, line)."""

    kind: str
    start: int
    end: int

    def __post_init__(self) -> None:
        _require_non_empty_str(self.kind, field_name="split_boundary.kind")
        if not is_strict_int(self.start) or self.start < 0:
            raise InvalidDocument("split_boundary.start must be a non-negative integer")
        if not is_strict_int(self.end) or self.end < self.start:
            raise InvalidDocument("split_boundary.end must be >= start")


@dataclass(frozen=True, slots=True)
class Block:
    """One logical extracted unit with verbatim text, heading path, order and split boundaries."""

    kind: str
    text: str
    heading_path: tuple[str, ...]
    order: int
    locator: Locator
    split_boundaries: tuple[SplitBoundary, ...] = ()

    def __post_init__(self) -> None:
        _require_non_empty_str(self.kind, field_name="block.kind")
        if not isinstance(self.text, str):
            raise InvalidDocument("block.text must be a string")
        if not isinstance(self.heading_path, Sequence) or isinstance(
            self.heading_path, (str, bytes)
        ):
            raise InvalidDocument("block.heading_path must be a sequence of strings")
        normalized_headings = tuple(self.heading_path)
        for h in normalized_headings:
            if not isinstance(h, str):
                raise InvalidDocument("block.heading_path entries must be strings")
        object.__setattr__(self, "heading_path", normalized_headings)

        if not is_strict_int(self.order) or self.order < 0:
            raise InvalidDocument("block.order must be a non-negative integer")
        if not isinstance(self.locator, Locator):
            raise InvalidDocument("block.locator must be a Locator")

        if not isinstance(self.split_boundaries, Sequence) or isinstance(
            self.split_boundaries, (str, bytes)
        ):
            raise InvalidDocument("block.split_boundaries must be a sequence of SplitBoundary")
        normalized_splits = tuple(self.split_boundaries)
        text_len = len(self.text)
        for sb in normalized_splits:
            if not isinstance(sb, SplitBoundary):
                raise InvalidDocument("block.split_boundaries entries must be SplitBoundary")
            if sb.end > text_len:
                raise InvalidDocument("split_boundary.end exceeds block.text length")
        object.__setattr__(self, "split_boundaries", normalized_splits)


@dataclass(frozen=True, slots=True)
class Page:
    """One ordered page or unpaginated segment of an extracted document."""

    ordinal: int
    physical_page: int | None
    blocks: tuple[Block, ...]

    def __post_init__(self) -> None:
        if not is_strict_int(self.ordinal) or self.ordinal < 0:
            raise InvalidDocument("page.ordinal must be a non-negative integer")
        if self.physical_page is not None and (
            not is_strict_int(self.physical_page) or self.physical_page <= 0
        ):
            raise InvalidDocument("page.physical_page must be a positive integer or None")
        if not isinstance(self.blocks, Sequence) or isinstance(self.blocks, (str, bytes)):
            raise InvalidDocument("page.blocks must be a sequence of Block")
        normalized_blocks = tuple(self.blocks)
        prev_order = -1
        for block in normalized_blocks:
            if not isinstance(block, Block):
                raise InvalidDocument("page.blocks entries must be Block")
            if block.order <= prev_order:
                raise InvalidDocument("block.order must be strictly increasing within a page")
            prev_order = block.order
            if self.physical_page is not None:
                if block.locator.page != self.physical_page:
                    raise InvalidDocument(
                        "paginated block locator.page must match page.physical_page"
                    )
            else:
                if block.locator.page is not None:
                    raise InvalidDocument("unpaginated block must not set locator.page")
                if block.locator.char_start is None or block.locator.char_end is None:
                    raise InvalidDocument("unpaginated block must specify character offsets")
        object.__setattr__(self, "blocks", normalized_blocks)
