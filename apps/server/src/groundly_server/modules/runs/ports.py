"""What runs needs from the outside."""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Protocol

from groundly_contracts.acp import BridgeEvent, Provider, ToolState

from groundly_server.modules.jobs import Job
from groundly_server.modules.runs.domain import RunScope, RunTopic


class RunJobs(Protocol):
    async def enqueue_run(
        self,
        subject: str,
        flow: str,
        topic_id: int | None,
        agent: str,
        *,
        model: str | None = None,
        model_label: str | None = None,
        effort: str | None = None,
    ) -> Job: ...

    def admission(self, subject: str) -> AbstractAsyncContextManager[object]: ...


class SubjectFacts(Protocol):
    """Asked while a run request holds the subject's admission, which is not reentrant: an
    implementation must not take it again."""

    def exists(self, subject: str) -> bool: ...

    async def indexed(self, subject: str) -> bool:
        """At least one material is indexed."""
        ...

    async def mapped(self, subject: str) -> bool: ...

    async def topic(self, subject: str, topic_id: int) -> RunTopic | None:
        """None for an unknown topic."""
        ...

    async def awaiting_review(self, subject: str) -> int: ...

    def closed_paths(self) -> list[str]:
        """The Groundly home and every linked folder of every subject."""
        ...


@dataclass(frozen=True)
class RunSpec:
    scope: RunScope
    agent: str
    skill: str
    prompt: str
    tools: tuple[str, ...]
    token: str = field(repr=False)
    deny: tuple[str, ...]


class AgentRun(Protocol):
    def events(self) -> AsyncIterator[BridgeEvent]:
        """Ends after `ended`; raises, never hangs, once the agent service stops answering."""
        ...

    async def stop(self) -> None: ...


class Agents(Protocol):
    async def providers(self) -> list[Provider]: ...

    def run(self, spec: RunSpec) -> AbstractAsyncContextManager[AgentRun]: ...


class SandboxSupport(Protocol):
    async def support(self) -> tuple[bool, str | None, str | None]:
        """Whether this computer has a sandbox; if not, the cause and, where one command fixes
        it, that command."""
        ...


class RunFeed(Protocol):
    async def step(self, job_id: int, tool: str, state: ToolState) -> None: ...

    async def summary(self, job_id: int, text: str) -> None: ...
