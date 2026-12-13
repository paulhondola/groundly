"""Outbound ports of the system module."""

from typing import Protocol

from groundly_contracts.rag import WorkerHealth

from groundly_server.modules.system.domain import WorkerState


class WorkerControl(Protocol):
    @property
    def state(self) -> WorkerState: ...

    async def health(self) -> WorkerHealth | None: ...

    async def stop_if_idle(self) -> bool: ...

    async def unload(self) -> bool: ...


class JobActivity(Protocol):
    def running(self) -> tuple[int, str] | None: ...

    def queued(self) -> int: ...
