"""System status and worker lifecycle commands."""

import asyncio
import os
from contextlib import AsyncExitStack
from dataclasses import dataclass

from groundly_contracts.api import (
    CacheClearResult,
    CacheListing,
    CoreStatus,
    JobCounts,
    ModelList,
    RagStatus,
    ServiceStatus,
    Status,
)
from groundly_contracts.runtime import VERSION
from mediary.cqrs import Command, Query, command, query

from groundly_server.infra.workers import WorkerBusy
from groundly_server.modules.subjects import SubjectBusy, SubjectName, SubjectNotFound
from groundly_server.modules.system.domain import InvalidCacheClearTarget
from groundly_server.modules.system.ports import (
    CacheAdmin,
    CacheSubjects,
    JobActivity,
    ModelAdmin,
    ProcessMemory,
    SubjectJobs,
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

        stopped = ServiceStatus(state="stopped", cause=None, memory_mb=None, children_mb=None)
        return Status(
            version=VERSION,
            core=CoreStatus(memory_mb=core_mb),
            rag=rag,
            jobs=JobCounts(
                running=1 if self._jobs.running() is not None else 0,
                queued=self._jobs.queued(),
            ),
            bridge=stopped,
            sandbox=stopped,
        )


@command
@dataclass(frozen=True)
class UnloadModels(Command[bool]):
    pass


def _require_idle_jobs(jobs: JobActivity) -> None:
    running = jobs.running()
    if running is not None:
        job_id, subject = running
        raise WorkerBusy([f"job {job_id} is indexing {subject}"])


class UnloadModelsHandler:
    def __init__(self, worker: WorkerControl, jobs: JobActivity) -> None:
        self._worker = worker
        self._jobs = jobs

    async def handle(self, _cmd: UnloadModels) -> bool:
        _require_idle_jobs(self._jobs)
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
        _require_idle_jobs(self._jobs)
        return await self._models.uninstall()


@query
@dataclass(frozen=True)
class ListCache(Query[CacheListing]):
    subject: str | None = None


class ListCacheHandler:
    def __init__(self, cache: CacheAdmin, subjects: CacheSubjects) -> None:
        self._cache = cache
        self._subjects = subjects

    async def handle(self, query: ListCache) -> CacheListing:
        if query.subject is not None:
            subject = SubjectName.parse(query.subject)
            if not await asyncio.to_thread(self._subjects.exists, subject):
                raise SubjectNotFound(subject)
            targets = [subject]
        else:
            targets = await asyncio.to_thread(self._subjects.names)
        return await self._cache.list_cache(targets)


@command
@dataclass(frozen=True)
class ClearCache(Command[CacheClearResult]):
    subject: str | None = None
    all_subjects: bool = False


class ClearCacheHandler:
    def __init__(self, cache: CacheAdmin, subjects: CacheSubjects, jobs: SubjectJobs) -> None:
        self._cache = cache
        self._subjects = subjects
        self._jobs = jobs

    async def handle(self, cmd: ClearCache) -> CacheClearResult:
        if (cmd.subject is not None) == cmd.all_subjects:
            raise InvalidCacheClearTarget()
        if cmd.subject is not None:
            subject = SubjectName.parse(cmd.subject)
            async with self._jobs.admission(subject):
                if (active := self._jobs.active(subject)) is not None:
                    raise SubjectBusy(subject, *active)
                if not await asyncio.to_thread(self._subjects.exists, subject):
                    raise SubjectNotFound(subject)
                return await self._cache.clear_cache([subject])
        while True:
            targets = sorted(await asyncio.to_thread(self._subjects.names))
            async with AsyncExitStack() as stack:
                for target in targets:
                    await stack.enter_async_context(self._jobs.admission(target))
                latest = sorted(await asyncio.to_thread(self._subjects.names))
                if latest != targets:
                    continue
                for target in targets:
                    if (active := self._jobs.active(target)) is not None:
                        raise SubjectBusy(target, *active)
                return await self._cache.clear_cache(targets)
