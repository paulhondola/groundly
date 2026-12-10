"""Subjects and their materials. A subject's name is its ID: strict, used in paths and URIs."""

import re
from dataclasses import dataclass

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


class InvalidSubjectName(ValueError):
    def __init__(self, name: str) -> None:
        super().__init__(f"invalid subject name {name!r}: use letters, digits, - and _")


class SubjectNotFound(LookupError):
    def __init__(self, name: str) -> None:
        super().__init__(
            f"no subject named {name} — index it first: groundly index {name} <folder>"
        )


class StoreTooNew(RuntimeError):
    def __init__(self, name: str, version: int) -> None:
        super().__init__(
            f"{name} was written by a newer Groundly (schema {version}) — upgrade Groundly"
        )


class SubjectName:
    @staticmethod
    def parse(raw: str) -> str:
        if not _NAME.fullmatch(raw):
            raise InvalidSubjectName(raw)
        return raw


@dataclass
class Material:
    relative_path: str
    sha256: str
    status: str
    pages: int | None
    chunks: int
    error: str | None
    indexed_at: str
    source_path: str | None = None
    id: int | None = None
