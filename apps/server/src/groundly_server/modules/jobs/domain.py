"""Job lifecycle. Timestamps are passed in; the domain never reads a clock."""

from dataclasses import dataclass
from typing import Any, Literal

JobState = Literal[
    "queued", "running", "succeeded", "failed", "interrupted", "cancelling", "cancelled"
]
FINISHED = frozenset({"succeeded", "failed", "interrupted", "cancelled"})
SERVER_STOPPED = "server stopped"
CORE_EXITED = "Core exited unexpectedly"


class JobNotFound(LookupError):
    def __init__(self, job_id: int) -> None:
        super().__init__(f"job {job_id} does not exist")


class CoreStopping(RuntimeError):
    def __init__(self) -> None:
        super().__init__("Groundly is stopping — try again after `groundly start`")


class InvalidTransition(RuntimeError):
    def __init__(self, job_id: int | None, state: str, action: str) -> None:
        super().__init__(f"job {job_id} is {state} — it cannot {action}")


class NotRetryable(RuntimeError):
    def __init__(self, job_id: int, state: str) -> None:
        super().__init__(
            f"job {job_id} is {state} — only failed, interrupted or cancelled jobs can be retried"
        )


class JobFailed(RuntimeError):
    """A failure whose message is the job's cause."""


class RetryRefused(RuntimeError):
    def __init__(self, job_id: int, queued_id: int, subject: str, covered: bool) -> None:
        after = "it will pick up the same changes"
        if not covered:  # the queued job would not copy what this one was to
            after = f"retry job {job_id} once it finishes"
        super().__init__(f"job {queued_id} is already queued for {subject} — {after}")


class ReplaceRetryRefused(RuntimeError):
    def __init__(self, job_id: int, subject: str) -> None:
        super().__init__(
            f"{subject} exists, and retrying job {job_id} would replace it and delete its test "
            f"history — run `groundly import <file> --as {subject} --replace`"
        )


class StaleCopyRetry(RuntimeError):
    def __init__(self, job_id: int, subject: str, source: str) -> None:
        super().__init__(
            f"job {job_id} is out of date for the copy {source} of {subject} — run "
            f"`groundly index {subject} <folder> --copy --name {source}` with the folder you want"
        )


@dataclass
class Job:
    kind: Literal["index", "import"]
    subject: str
    sources: list[str] | None  # None means every source
    state: JobState = "queued"
    created_at: str = ""
    started_at: str | None = None
    finished_at: str | None = None
    retry_of: int | None = None
    error: str | None = None
    reason: str | None = None
    # The sources whose folder the run could not reach; None until the job finishes.
    unavailable_sources: list[str] | None = None
    cache_warnings: list[str] | None = None
    # index: {"mirror": {source: folder}} or None; import: {"path": str, "replace": bool}.
    # Assign a new dict, never mutate: a retry shares it.
    params: dict[str, Any] | None = None
    id: int | None = None

    def _require(self, action: str, *allowed: str) -> None:
        if self.state not in allowed:
            raise InvalidTransition(self.id, self.state, action)

    def start(self, now: str) -> None:
        self._require("start", "queued")
        self.state, self.started_at = "running", now

    def request_cancel(self, now: str) -> bool:
        """True when a running job must now be told to stop; a queued job is cancelled outright."""
        if self.state == "queued":
            self.state, self.finished_at = "cancelled", now
        elif self.state == "running":
            self.state = "cancelling"
            return True
        return False

    def finish(
        self,
        now: str,
        *,
        stopped_on_cancel: bool,
        unavailable_sources: list[str],
        cache_warnings: list[str] | None = None,
    ) -> None:
        self._require("finish", "running", "cancelling")
        self.state = "cancelled" if stopped_on_cancel else "succeeded"
        self.finished_at = now
        self.unavailable_sources = unavailable_sources
        self.cache_warnings = list(cache_warnings) if cache_warnings else None

    def fail(self, now: str, error: str) -> None:
        self._require("fail", "running", "cancelling")
        self.state, self.finished_at, self.error = "failed", now, error

    def interrupt(self, now: str, reason: str) -> None:
        self._require("be interrupted", "queued", "running", "cancelling")
        self.state, self.finished_at, self.reason = "interrupted", now, reason


def merge_sources(a: list[str] | None, b: list[str] | None) -> list[str] | None:
    if a is None or b is None:
        return None
    return sorted(set(a) | set(b))
