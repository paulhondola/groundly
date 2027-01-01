"""Data files of one JSON object a line, as a bundle or a backup carries them. Reading reads a
stranger's files: no message quotes text from a line."""

import json
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, Any, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

MAX_LINE = 4 * 2**20

_T = TypeVar("_T")
# A line of 4 MiB holds a million wrong items: without `fail_fast` each becomes an error kept in
# memory, over 1 GB in all.
FailFastList = Annotated[list[_T], Field(fail_fast=True)]

_UNKNOWN = "<unknown>"  # stands in for a line's unknown fields


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @model_validator(mode="before")
    @classmethod
    def _known_fields(cls, data: Any) -> Any:
        """All unknown fields become one: pydantic keeps an error for each in memory, and
        reports the known fields' faults first."""
        if isinstance(data, dict) and not data.keys() <= cls.model_fields.keys():
            return {k: v for k, v in data.items() if k in cls.model_fields} | {_UNKNOWN: None}
        return data


_Shape = TypeVar("_Shape", bound=Strict)


class LineFault(ValueError):
    def __init__(self, file: str, line: int, cause: str) -> None:
        super().__init__(f"{file}, line {line}: {cause}")


def fault(error: ValidationError) -> str:
    """The first fault, by field and rule: never a value, nor a key that isn't Groundly's own."""
    first = error.errors(include_url=False, include_input=False, include_context=False)[0]
    if first["type"] == "json_invalid":
        return "not JSON Groundly can read"
    loc = first["loc"][:-1] if first["type"] == "extra_forbidden" else first["loc"]
    where = ".".join(map(str, loc))
    return f"{where}: {first['msg']}" if where else first["msg"]


@dataclass(frozen=True)
class Line:
    """One line of one data file, and where it is."""

    file: str
    number: int
    raw: bytes
    error: type[LineFault]

    def place(self) -> "Line":
        """This line without its bytes, for a refusal made after the file is read."""
        return replace(self, raw=b"")

    def refuse(self, cause: str) -> LineFault:
        return self.error(self.file, self.number, cause)

    def read(self, shape: type[_Shape]) -> _Shape:
        if len(self.raw) > MAX_LINE:
            raise self.refuse(f"the line is over {MAX_LINE // 2**20} MiB")
        try:
            return shape.model_validate_json(self.raw)
        except ValidationError as e:
            raise self.refuse(fault(e)) from None


def read_lines(folder: Path, name: str, error: type[LineFault]) -> Iterator[Line]:
    """The file's lines, each refused with `error`."""
    with (folder / name).open("rb") as data:
        number = 0
        while raw := data.readline(MAX_LINE + 1):
            number += 1
            yield Line(name, number, raw, error)


def write_lines(
    folder: Path,
    name: str,
    rows: Iterable[Mapping[str, Any]],
    header: Mapping[str, Any] | None = None,
) -> int:
    """The number of rows written, the header aside."""
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("wb") as out:

        def line(row: Mapping[str, Any]) -> None:
            text = json.dumps(row, sort_keys=True, ensure_ascii=False, allow_nan=False)
            out.write(text.encode() + b"\n")

        if header is not None:
            line(header)
        for row in rows:
            line(row)
            count += 1
    return count
