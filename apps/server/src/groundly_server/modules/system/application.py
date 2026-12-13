"""System status and worker lifecycle commands."""

import asyncio
import os
from dataclasses import dataclass

from groundly_contracts.api import CoreStatus, JobCounts, ModelList, RagStatus, Status
from groundly_contracts.runtime import VERSION
from mediary.cqrs import Command, Query, command, query

from groundly_server.infra.workers import WorkerBusy
from groundly_server.modules.system.ports import (
    JobActivity,
    ModelAdmin,
    ProcessMemory,
    WorkerControl,
)

_MAX_CAUSE = 200
_HEALTH_DEADLINE = 1.0


def _cap_cause(cause: str | None) -> str | None:
    if cause is None or len(cause) <= _MAX_CAUSE:
        return cause
    return cause[: _MAX_CAUSE - 1] + "…"


@query
@dataclass(frozen=True)
class GetStatus(Query[Status]):
    pass


class GetStatusHandler:
    def __init__(self, worker: WorkerControl, jobs: JobActivity, memory: ProcessMemory) -> None:
        self._worker = worker
        self._jobs = jobs
        self._memory = memory

    def _read_memories(self, rag_pid: int | None) -> tuple[int | None, int | None, int | None]:
        core_mb = self._memory.memory_mb(os.getpid())
        if rag_pid is None:
            return core_mb, None, None
        return core_mb, self._memory.memory_mb(rag_pid), self._memory.children_mb(rag_pid)

    async def handle(self, _query: GetStatus) -> Status:
        ws = self._worker.state
        rag_pid = ws.pid if ws.state in ("starting", "running") else None
        core_mb, rag_mb, child_mb = await asyncio.to_thread(self._read_memories, rag_pid)

        if ws.state == "stopped":
            rag = RagStatus(
                state="stopped",
                cause=_cap_cause(ws.cause),
                memory_mb=None,
                children_mb=None,
                models=[],
            )
        elif ws.state == "starting":
            rag = RagStatus(
                state="starting",
                cause=None,
                memory_mb=rag_mb,
                children_mb=child_mb,
                models=[],
            )
        else:
            try:
                health = await asyncio.wait_for(self._worker.health(), timeout=_HEALTH_DEADLINE)
            except TimeoutError:
                health = None
            if health is not None:
                rag = RagStatus(
                    state="running",
                    cause=None,
                    memory_mb=rag_mb,
                    children_mb=child_mb,
                    models=list(health.loaded),
                )
            else:
                # Re-read state so a crash during the probe reports its exit cause rather than
                # "not_answering".
                after = self._worker.state
                if after.state == "stopped":
                    rag = RagStatus(
                        state="stopped",
                        cause=_cap_cause(after.cause),
                        memory_mb=None,
                        children_mb=None,
                        models=[],
                    )
                else:
                    rag = RagStatus(
                        state="not_answering",
                        cause=None,
                        memory_mb=rag_mb,
                        children_mb=child_mb,
                        models=[],
                    )

        return Status(
            version=VERSION,
            core=CoreStatus(memory_mb=core_mb),
            rag=rag,
            jobs=JobCounts(
                running=1 if self._jobs.running() is not None else 0,
                queued=self._jobs.queued(),
            ),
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


@query
@dataclass(frozen=True)
class ListModels(Query[ModelList]):
    pass


class ListModelsHandler:
    def __init__(self, models: ModelAdmin) -> None:
        self._models = models

    async def handle(self, _query: ListModels) -> ModelList:
        return await self._models.models()


@command
@dataclass(frozen=True)
class InstallModels(Command[ModelList]):
    pass


class InstallModelsHandler:
    def __init__(self, models: ModelAdmin) -> None:
        self._models = models

    async def handle(self, _cmd: InstallModels) -> ModelList:
        return await self._models.install()


@command
@dataclass(frozen=True)
class UninstallModels(Command[int]):
    pass


class UninstallModelsHandler:
    def __init__(self, models: ModelAdmin, jobs: JobActivity) -> None:
        self._models = models
        self._jobs = jobs

    async def handle(self, _cmd: UninstallModels) -> int:
        running = self._jobs.running()
        if running is not None:
            job_id, subject = running
            raise WorkerBusy([f"job {job_id} is indexing {subject}"])
        return await self._models.uninstall()
