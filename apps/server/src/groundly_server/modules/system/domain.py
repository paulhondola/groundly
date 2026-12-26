"""System module domain values."""

from dataclasses import dataclass
from typing import Literal

from groundly_contracts.api import Ended


@dataclass(frozen=True)
class WorkerState:
    """Lifecycle state of a supervised worker process. `cause` says why it last stopped and `ended`
    of which kind that was; both are None before the first start and while running."""

    state: Literal["stopped", "starting", "running"]
    pid: int | None
    cause: str | None
    ended: Ended | None = None


class InvalidCacheClearTarget(ValueError):
    def __init__(self) -> None:
        super().__init__("pass either subject or all_subjects=True, never both")


class UnknownCall(LookupError):
    def __init__(self) -> None:
        super().__init__("that call isn't kept")
