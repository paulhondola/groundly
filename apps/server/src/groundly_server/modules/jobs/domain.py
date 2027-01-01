"""Job lifecycle. Timestamps are passed in; the domain never reads a clock."""

from dataclasses import dataclass
from typing import Any, Literal

from groundly_contracts.rag import DEFAULT_INDEX

JobState = Literal[
    "queued", "running", "succeeded", "failed", "interrupted", "cancelling", "cancelled"
]
FINISHED = frozenset({"succeeded", "failed", "interrupted", "cancelled"})
SERVER_STOPPED = "server stopped"
CORE_EXITED = "Core exited unexpectedly"
MAX_WORKING_RUNS, MAX_WAITING_RUNS, RUN_LIMIT_SECONDS = 5, 10, 1200.0
# The gate writes of a run that wrote nothing.
NO_WRITES = {"maps": 0, "questions": 0, "rejected": 0, "reviews": 0}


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


class UnknownPreset(ValueError):
    def __init__(self, asked: str, offered: list[str]) -> None:
        super().__init__(f"there is no index `{asked}` — use one of: {', '.join(offered)}")


class OtherIndexQueued(RuntimeError):
    def __init__(self, job_id: int, subject: str, index: str, retry_of: int | None = None) -> None:
        then = "try again" if retry_of is None else f"retry job {retry_of}"
        super().__init__(
            f"job {job_id} is already queued for the index `{index}` of {subject} — {then} once "
            "it finishes"
        )


class ReplaceRetryRefused(RuntimeError):
    def __init__(self, job_id: int, subject: str) -> None:
        super().__init__(
            f"{subject} exists, and retrying job {job_id} would replace it and delete its test "
            f"history — run `groundly import <file> --as {subject} --replace`"
        )


class RestoreRetryRefused(RuntimeError):
    """A retry never replaces a course: only a restore request asks first."""

    def __init__(self, job_id: int, subject: str) -> None:
        # `<folder>` stands there literally: no reply returns a path its request didn't name.
        super().__init__(
            f"job {job_id} would have to replace {subject} — run "
            f"`groundly restore <folder> {subject} --replace`, which asks first"
        )


class StaleCopyRetry(RuntimeError):
    def __init__(self, job_id: int, subject: str, source: str) -> None:
        super().__init__(
            f"job {job_id} is out of date for the copy {source} of {subject} — run "
            f"`groundly index {subject} <folder> --copy --name {source}` with the folder you want"
        )


class RunQueueFull(RuntimeError):
    def __init__(self) -> None:
        super().__init__(f"{MAX_WAITING_RUNS} runs are already waiting — try again when one starts")


class DuplicateRun(RuntimeError):
    def __init__(self, job_id: int) -> None:
        super().__init__(f"job {job_id} is already doing this")
        self.job_id = job_id


class BackupNotRetryable(RuntimeError):
    def __init__(self, job_id: int) -> None:
        # `<folder>` stands there literally: no reply returns a path its request didn't name.
        super().__init__(f"job {job_id} was a backup — run `groundly backup --to <folder>` again")


class RunNotRetryable(RuntimeError):
    def __init__(self, job_id: int) -> None:
        super().__init__(f"job {job_id} is an agent run — start it again from the page")


@dataclass(frozen=True)
class RunOutcome:
    state: Literal["succeeded", "failed", "cancelled"]
    error: str | None
    gate_writes: dict[str, int]  # maps, questions, rejected, reviews
    isolation: str  # held, foreign_tool or outside_scope


@dataclass
class Job:
    kind: Literal["index", "import", "run", "backup"]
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
    # A run's own fields; None for an index job. `gate_writes` and `isolation` stay None until
    # the run ends, and for a working run that a crashed Core left.
    flow: str | None = None
    topic_id: int | None = None
    agent: str | None = None
    model: str | None = None  # None is the agent's default, as for the effort
    model_label: str | None = None
    effort: str | None = None
    gate_writes: dict[str, int] | None = None
    isolation: str | None = None
    # index: {"mirror": {source: folder}} or None; import: {"path": str, "replace": bool}.
    # backup: {"folder": str, "created_at": str, "confirmed": str | None}.
    # Assign a new dict, never mutate: a retry shares it.
    params: dict[str, Any] | None = None
    id: int | None = None
    # Bytes done and in all while a job works, None while that isn't known. Never stored.
    progress: tuple[int, int] | None = None

    def _require(self, action: str, *allowed: str) -> None:
        if self.state not in allowed:
            raise InvalidTransition(self.id, self.state, action)

    def start(self, now: str) -> None:
        self._require("start", "queued")
        self.state, self.started_at = "running", now

    def request_cancel(self, now: str) -> bool:
        """True when a running job must now be told to stop; a queued job is cancelled outright."""
        if self.state == "queued":
            self._never_started()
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
        self.finished_at, self.progress = now, None
        self.unavailable_sources = unavailable_sources
        self.cache_warnings = list(cache_warnings) if cache_warnings else None

    def fail(self, now: str, error: str) -> None:
        # A waiting backup fails when its course goes; no other queued job does.
        waiting = ("queued",) if self.kind == "backup" else ()
        self._require("fail", "running", "cancelling", *waiting)
        self.state, self.finished_at, self.error = "failed", now, error
        self.progress = None

    def finish_run(self, now: str, outcome: RunOutcome) -> None:
        self._require("finish", "running", "cancelling")
        self.state, self.finished_at, self.error = outcome.state, now, outcome.error
        self.gate_writes, self.isolation = dict(outcome.gate_writes), outcome.isolation

    def _never_started(self) -> None:
        if self.kind == "run" and self.state == "queued":
            self.gate_writes, self.isolation = dict(NO_WRITES), "held"

    def interrupt(self, now: str, reason: str) -> None:
        self._require("be interrupted", "queued", "running", "cancelling")
        self._never_started()
        self.state, self.finished_at, self.reason = "interrupted", now, reason
        self.progress = None


def index_of(job: Job) -> str:
    """The index an index job works on; a job stored without one is of the default index."""
    return (job.params or {}).get("index", DEFAULT_INDEX)


def merge_sources(a: list[str] | None, b: list[str] | None) -> list[str] | None:
    if a is None or b is None:
        return None
    return sorted(set(a) | set(b))
