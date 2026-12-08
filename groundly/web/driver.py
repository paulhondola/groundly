"""Driver-agnostic agent protocol, RunSpec, RunHandle, and neutral RunEvent IR."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from groundly.web.schemas import ProviderId, ProviderInfo, RunSelection


@dataclass(frozen=True)
class ReadyEvent:
    """Handshake/session initialization succeeded; transition Runner from starting to thinking."""


@dataclass(frozen=True)
class DeltaBlockStart:
    """Start of a streamed thinking or response text block."""

    channel: Literal["thinking", "text"]


@dataclass(frozen=True)
class DeltaChunk:
    """Incremental text chunk belonging to the active stream channel."""

    channel: Literal["thinking", "text"]
    text: str


@dataclass(frozen=True)
class ToolStart:
    """Beginning of an allowlisted Groundly MCP tool invocation."""

    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ToolEnd:
    """Completion of a Groundly MCP tool invocation."""

    call_id: str
    name: str
    output: dict[str, Any] | None
    is_error: bool


@dataclass(frozen=True)
class AuditViolation:
    """Non-Groundly tool activity detected at the permission seam or tool stream, triggering abort."""

    tool: str
    action: Literal["denied", "ran_unasked"]


@dataclass(frozen=True)
class RunDone:
    """Terminal driver event carrying the student-facing summary or error pair."""

    summary: str | None
    error: tuple[str, str] | None


RunEvent = (
    ReadyEvent | DeltaBlockStart | DeltaChunk | ToolStart | ToolEnd | AuditViolation | RunDone
)


class RunFault(Exception):
    """Ends the run with `reason` (a run failure code) and `detail` for the student."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


class RunError(Exception):
    """A run that cannot start, with a reason and HTTP status for the page route."""

    def __init__(
        self,
        reason: str,
        detail: str,
        status: int,
        *,
        install_command: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail
        self.status = status
        self.install_command = install_command


@dataclass(frozen=True)
class RunSpec:
    """Immutable launch specification handed by Runner to an AgentDriver."""

    kind: Literal["write", "grade", "map"]
    subject: str
    topic_id: int | None
    prompt: str
    skill_path: str
    allowed_tools: frozenset[str]
    selection: RunSelection
    cwd: Path
    path_env: str
    mcp_url: str | None
    outcome_file: Path


class RunHandle(Protocol):
    """Live handle to a launched agent run."""

    def events(self) -> Iterator[RunEvent]: ...
    def stop(self) -> None: ...
    def alive(self) -> bool: ...
    def wait(self) -> int | None: ...
    def stderr_tail(self, max_bytes: int = 500) -> str: ...


class AgentDriver(Protocol):
    """Backend driver capable of probing capabilities and launching isolated runs."""

    id: ProviderId
    label: str

    def discover(self, path_env: str) -> ProviderInfo: ...
    def launch(self, spec: RunSpec) -> RunHandle: ...
