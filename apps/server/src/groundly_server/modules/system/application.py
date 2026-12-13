"""System status and worker lifecycle commands."""

from dataclasses import dataclass

from groundly_contracts.api import Status
from groundly_contracts.runtime import VERSION
from mediary.cqrs import Command, Query, command, query

from groundly_server.infra.workers import WorkerBusy
from groundly_server.modules.system.ports import JobActivity, WorkerControl


@query
@dataclass(frozen=True)
class GetStatus(Query[Status]):
    pass


class GetStatusHandler:
    def __init__(self, worker: WorkerControl) -> None:
        self._worker = worker

    async def handle(self, _query: GetStatus) -> Status:
        return Status(
            version=VERSION,
            rag="ready" if await self._worker.health() is not None else "down",
        )


@command
@dataclass(frozen=True)
class UnloadModels(Command[bool]):
    pass


class UnloadModelsHandler:
    def __init__(self, worker: WorkerControl, jobs: JobActivity) -> None:
        self._worker = worker
        self._jobs = jobs

    async def handle(self, _cmd: UnloadModels) -> bool:
        running = self._jobs.running()
        if running is not None:
            job_id, subject = running
            raise WorkerBusy([f"job {job_id} is indexing {subject}"])
        return await self._worker.unload()


@command
@dataclass(frozen=True)
class StopIdleWorker(Command[None]):
    pass


class StopIdleWorkerHandler:
    def __init__(self, worker: WorkerControl) -> None:
        self._worker = worker

    async def handle(self, _cmd: StopIdleWorker) -> None:
        await self._worker.stop_if_idle()
