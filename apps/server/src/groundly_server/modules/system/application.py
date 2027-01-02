"""System status and worker lifecycle commands."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, aclosing
from dataclasses import dataclass
from typing import Literal

from groundly_contracts.api import (
    Activity,
    CacheClearResult,
    CacheListing,
    CoreStatus,
    Ended,
    JobCounts,
    ModelList,
    RagStatus,
    ServiceStatus,
    Status,
    TimeTree,
)
from groundly_contracts.rag import WorkerHealth
from groundly_contracts.runtime import VERSION
from groundly_contracts.sandbox import SandboxHealth, platform_support
from mediary.cqrs import (
    Command,
    Query,
    StreamQuery,
    command,
    query,
    stream_query,
)

from groundly_server.infra.workers import WorkerBusy
from groundly_server.modules.subjects import SubjectBusy, SubjectName, SubjectNotFound
from groundly_server.modules.system.domain import InvalidCacheClearTarget, UnknownCall
from groundly_server.modules.system.ports import (
    BridgeControl,
    CacheAdmin,
    CacheSubjects,
    CallRecord,
    EventFeed,
    JobActivity,
    ModelAdmin,
    ProcessMemory,
    SandboxControl,
    ServiceControl,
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


@dataclass(frozen=True)
class _Seen:
    """A service as it is found, without starting it."""

    state: Literal["stopped", "starting", "running", "not_answering"]
    cause: str | None
    memory_mb: int | None
    children_mb: int | None
    health: object | None = None
    ended: Ended | None = None


class GetStatusHandler:
    def __init__(
        self,
        worker: WorkerControl,
        bridge: BridgeControl,
        sandbox: SandboxControl,
        jobs: JobActivity,
        memory: ProcessMemory,
    ) -> None:
        self._worker = worker
        self._bridge = bridge
        self._sandbox = sandbox
        self._jobs = jobs
        self._memory = memory

    def _read_memories(self, pid: int) -> tuple[int | None, int | None]:
        return self._memory.memory_mb(pid), self._memory.children_mb(pid)

    async def _see(self, service: ServiceControl) -> _Seen:
        state = service.state
        if state.state == "stopped":
            return _Seen("stopped", _cap_cause(state.cause), None, None, ended=state.ended)
        memory, children = (
            (None, None)
            if state.pid is None
            else await asyncio.to_thread(self._read_memories, state.pid)
        )
        if state.state == "starting":
            return _Seen("starting", None, memory, children)
        try:
            health = await asyncio.wait_for(service.health(), timeout=_HEALTH_DEADLINE)
        except TimeoutError:
            health = None
        if health is not None:
            return _Seen("running", None, memory, children, health)
        # Re-read state so a crash during the probe reports its exit cause rather than
        # "not_answering".
        after = service.state
        if after.state == "stopped":
            return _Seen("stopped", _cap_cause(after.cause), None, None, ended=after.ended)
        return _Seen("not_answering", None, memory, children)

    async def _service(
        self, service: ServiceControl, unavailable: str | None = None
    ) -> ServiceStatus:
        """`unavailable` says why this computer can't run the service at all, so it never ended."""
        seen = await self._see(service)
        # The Sandbox service tries its sandbox out, and knows more than the quick check.
        if unavailable is None and isinstance(seen.health, SandboxHealth):
            unavailable = seen.health.support.cause
        return ServiceStatus(
            state=seen.state,
            cause=unavailable or seen.cause,
            memory_mb=seen.memory_mb,
            children_mb=seen.children_mb,
            ended=None if unavailable else seen.ended,
        )

    async def handle(self, _query: GetStatus) -> Status:
        core_mb = await asyncio.to_thread(self._memory.memory_mb, os.getpid())
        # Together, so three silent services cost one health deadline and not three.
        rag, bridge, sandbox = await asyncio.gather(
            self._see(self._worker),
            self._service(self._bridge),
            self._service(self._sandbox, platform_support().cause),
        )
        return Status(
            version=VERSION,
            core=CoreStatus(memory_mb=core_mb),
            rag=RagStatus(
                state=rag.state,
                cause=rag.cause,
                memory_mb=rag.memory_mb,
                children_mb=rag.children_mb,
                models=list(rag.health.loaded) if isinstance(rag.health, WorkerHealth) else [],
                ended=rag.ended,
            ),
            jobs=JobCounts(running=self._jobs.working(), queued=self._jobs.queued()),
            bridge=bridge,
            sandbox=sandbox,
        )


@stream_query
@dataclass(frozen=True)
class FollowEvents(StreamQuery[tuple[str, str] | None]):
    """What changes from now on: None once listening, then (name, JSON) per event."""


class FollowEventsHandler:
    def __init__(self, feed: EventFeed) -> None:
        self._feed = feed

    async def handle(self, _query: FollowEvents) -> AsyncIterator[tuple[str, str] | None]:
        async with aclosing(self._feed.subscribe()) as events:
            async for event in events:
                yield event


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
    service: Literal["rag", "bridge", "sandbox"] = "rag"


class StopIdleWorkerHandler:
    def __init__(
        self, worker: WorkerControl, bridge: BridgeControl, sandbox: SandboxControl
    ) -> None:
        self._services: dict[str, ServiceControl] = {
            "rag": worker,
            "bridge": bridge,
            "sandbox": sandbox,
        }

    async def handle(self, cmd: StopIdleWorker) -> None:
        await self._services[cmd.service].stop_if_idle()


@query
@dataclass(frozen=True)
class GetActivity(Query[Activity]):
    pass


class GetActivityHandler:
    def __init__(self, record: CallRecord) -> None:
        self._record = record

    async def handle(self, _query: GetActivity) -> Activity:
        return await asyncio.to_thread(self._record.activity)


@query
@dataclass(frozen=True)
class GetCallTimes(Query[TimeTree]):
    call: str


class GetCallTimesHandler:
    def __init__(self, record: CallRecord) -> None:
        self._record = record

    async def handle(self, query: GetCallTimes) -> TimeTree:
        found = await asyncio.to_thread(self._record.call_times, query.call)
        if found is None:
            raise UnknownCall()
        return TimeTree(trace=found)


@query
@dataclass(frozen=True)
class GetJobTimes(Query[TimeTree]):
    """The tree of a job; whether the job exists is for the jobs module to say."""

    job_id: int


class GetJobTimesHandler:
    def __init__(self, record: CallRecord) -> None:
        self._record = record

    async def handle(self, query: GetJobTimes) -> TimeTree:
        return TimeTree(trace=await asyncio.to_thread(self._record.job_times, query.job_id))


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
    name: str | None = None  # an optional model; without one, every model Groundly needs


class InstallModelsHandler:
    def __init__(self, models: ModelAdmin) -> None:
        self._models = models

    async def handle(self, cmd: InstallModels) -> ModelList:
        return await self._models.install(cmd.name)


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
                    raise SubjectBusy(*active)
                if not await asyncio.to_thread(self._subjects.exists, subject):
                    raise SubjectNotFound(subject)
                return await self._cache.clear_cache([subject])
        while True:
            targets = sorted(await asyncio.to_thread(self._subjects.names))
            async with AsyncExitStack() as stack:
                # Two spellings can share a lock, which must not be taken twice.
                for lock in dict.fromkeys(self._jobs.admission(t) for t in targets):
                    await stack.enter_async_context(lock)
                latest = sorted(await asyncio.to_thread(self._subjects.names))
                if latest != targets:
                    continue
                for target in targets:
                    if (active := self._jobs.active(target)) is not None:
                        raise SubjectBusy(*active)
                return await self._cache.clear_cache(targets)
