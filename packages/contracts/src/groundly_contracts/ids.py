"""The IDs a host is given for what belongs to one course: the number stored in subject.db and a
tag of that database. An import that replaces a course, or a removal and a new one, changes the
tag, so an ID read before can't name something else."""

import base64
import hashlib
import re
from dataclasses import dataclass

_ID = re.compile(r"[1-9][0-9]{0,17}-[a-z2-7]{4}")


class MalformedId(ValueError):
    def __init__(self, raw: str) -> None:
        super().__init__(f"{raw[:40]!r} is not an ID — copy it whole, as in 42-k7f3")


@dataclass(frozen=True)
class CourseId:
    number: int
    tag: str

    def __str__(self) -> str:
        return f"{self.number}-{self.tag}"

    @classmethod
    def of(cls, number: int, marker: str) -> "CourseId":
        """`marker` is when the course's database was made."""
        digest = hashlib.sha256(marker.encode()).digest()
        return cls(number, base64.b32encode(digest)[:4].decode("ascii").lower())

    @classmethod
    def parse(cls, raw: str) -> "CourseId":
        if not _ID.fullmatch(raw):
            raise MalformedId(raw)
        number, tag = raw.split("-")
        return cls(int(number), tag)
