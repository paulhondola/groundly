"""What a student has answered, stored as they gave it: nothing here is derived."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class NewAnswer:
    question_id: int
    topic_id: int
    kind: str
    response: tuple[int, ...] | str  # chosen positions in order, or the written text
    correct: bool | None  # None while it awaits review


@dataclass(frozen=True)
class Answer(NewAnswer):
    id: int
    comment: str | None


@dataclass(frozen=True)
class Attempt:
    id: int
    submitted_at: str
    scope_topic_id: int | None  # None for the whole course
    drawn: int
    answers: tuple[Answer, ...]  # in test order


@dataclass(frozen=True)
class Review:
    answer_id: int
    correct: bool
    comment: str


ReviewReason = Literal["unknown_answer_id", "already_reviewed", "duplicate_answer_id"]


class ReviewRefused(ValueError):
    def __init__(self, faults: Sequence[tuple[int, ReviewReason]]) -> None:
        self.faults = tuple(faults)
        super().__init__(
            "reviews refused: " + ", ".join(f"answer {i} ({reason})" for i, reason in self.faults)
        )


class ProgressUnreadable(RuntimeError):
    def __init__(self, name: str = "progress.db") -> None:
        super().__init__(f"{name} is damaged and cannot be read")
