"""Outbound ports of the system module."""

from typing import Protocol

from groundly_contracts.api import ModelList
from groundly_contracts.rag import WorkerHealth

from groundly_server.modules.system.domain import WorkerState


class ModelAdmin(Protocol):
    async def models(self) -> ModelList: ...

    async def install(self) -> ModelList: ...

    async def uninstall(self) -> int: ...


class WorkerControl(Protocol):
    @property
    def state(self) -> WorkerState: ...

    async def health(self) -> WorkerHealth | None: ...

    async def stop_if_idle(self) -> bool: ...

    async def unload(self) -> bool: ...


class JobActivity(Protocol):
    def running(self) -> tuple[int, str] | None: ...

    def queued(self) -> int: ...


class ProcessMemory(Protocol):
    def memory_mb(self, pid: int) -> int | None: ...

    def children_mb(self, pid: int) -> int | None: ...
