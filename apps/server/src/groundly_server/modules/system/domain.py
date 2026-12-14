"""System module domain values."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class WorkerState:
    """Lifecycle state of a supervised worker process; cause is None before first start or while
    running."""

    state: Literal["stopped", "starting", "running"]
    pid: int | None
    cause: str | None


class InvalidCacheClearTarget(ValueError):
    def __init__(self) -> None:
        super().__init__("pass either subject or all_subjects=True, never both")
