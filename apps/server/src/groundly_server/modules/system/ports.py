"""Outbound ports of the system module."""

from collections.abc import AsyncGenerator
from contextlib import AbstractAsyncContextManager
from typing import Protocol

from groundly_contracts.api import (
    Activity,
    CacheClearResult,
    CacheListing,
    ModelList,
    TimeStep,
)
from groundly_contracts.rag import WorkerHealth

from groundly_server.modules.system.domain import WorkerState


class CacheAdmin(Protocol):
    async def list_cache(self, subjects: list[str]) -> CacheListing: ...

    async def clear_cache(self, subjects: list[str]) -> CacheClearResult: ...


class EventFeed(Protocol):
    def subscribe(self) -> AsyncGenerator[tuple[str, str] | None, None]:
        """None once listening, then each event as (name, JSON). It ends for a listener that
        falls behind."""
        ...


class CacheSubjects(Protocol):
    def exists(self, subject: str) -> bool: ...

    def names(self) -> list[str]: ...


class SubjectJobs(Protocol):
    def active(self, subject: str) -> tuple[str, int, str] | None: ...

    def admission(self, subject: str) -> AbstractAsyncContextManager[object]: ...


class ModelAdmin(Protocol):
    async def models(self) -> ModelList: ...

    async def install(self, name: str | None = None) -> ModelList: ...

    async def uninstall(self) -> int: ...


class WorkerControl(Protocol):
    @property
    def state(self) -> WorkerState: ...

    async def health(self) -> WorkerHealth | None: ...

    async def stop_if_idle(self) -> bool: ...

    async def unload(self) -> bool: ...


class ServiceControl(Protocol):
    """A private service Core can look at and stop when idle, without ever starting it."""

    @property
    def state(self) -> WorkerState: ...

    async def health(self) -> object | None: ...

    async def stop_if_idle(self) -> bool: ...


class BridgeControl(ServiceControl, Protocol):
    pass


class SandboxControl(ServiceControl, Protocol):
    pass


class JobActivity(Protocol):
    def running(self) -> tuple[int, str] | None:
        """The running index job."""
        ...

    def working(self) -> int:
        """Jobs running in both lanes."""
        ...

    def queued(self) -> int: ...


class ProcessMemory(Protocol):
    def memory_mb(self, pid: int) -> int | None: ...

    def children_mb(self, pid: int) -> int | None: ...


class CallRecord(Protocol):
    """What was recorded of agent calls and of where time went. Every method blocks."""

    def activity(self) -> Activity: ...

    def call_times(self, call: str) -> TimeStep | None: ...

    def job_times(self, job_id: int) -> TimeStep | None: ...
