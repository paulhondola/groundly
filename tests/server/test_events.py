"""The hub behind /api/events, and the two things Core publishes to it. A listener, however it
behaves, never holds up or fails a job or a run."""

from collections.abc import AsyncIterator
from dataclasses import dataclass

from dishka import make_async_container
from groundly_contracts.api import JobEvent, RunEvent
from groundly_server.container import PublishedJobEvents, PublishedRunFeed
from groundly_server.infra.events import EventHub
from groundly_server.infra.mediation import build_mediator
from groundly_server.modules.jobs import JobChanged
from groundly_server.modules.jobs.application import JobRunner
from groundly_server.modules.runs.application import RunLog
from mediary import Mediator
from mediary.cqrs import StreamQuery, stream_query
from mediary.ext.dishka import MediaryProvider

from tests.server.fakes import InMemoryJobStore
from tests.server.test_run_lane import FakeIndex, FakeRuns, done


def _job(number: int) -> JobEvent:
    return JobEvent(id=number, kind="run", subject="demo", state="running")


async def _listen(hub: EventHub):
    """A subscriber that is listening."""
    events = hub.subscribe()
    assert await anext(events) is None
    return events


async def test_every_subscriber_gets_every_event_in_order():
    hub = EventHub()
    both = [await _listen(hub), await _listen(hub)]
    hub.publish("job", _job(1))
    hub.publish("run", RunEvent(id=1, tool="search", state="started"))
    for events in both:
        first, second = await anext(events), await anext(events)
        assert first == ("job", _job(1).model_dump_json())
        assert second[0] == "run" and '"tool":"search"' in second[1]
        await events.aclose()
    assert hub.listeners == 0


async def test_a_subscriber_that_falls_256_behind_is_ended_and_others_are_not():
    hub = EventHub()
    slow, quick = await _listen(hub), await _listen(hub)
    for number in range(256):
        hub.publish("job", _job(number))
        assert await anext(quick)
    assert hub.listeners == 2
    hub.publish("job", _job(256))
    assert hub.listeners == 1
    assert [event async for event in slow] == []
    hub.publish("job", _job(257))
    assert await anext(quick) == ("job", _job(256).model_dump_json())
    assert await anext(quick) == ("job", _job(257).model_dump_json())
    await quick.aclose()


async def test_publishing_with_no_subscriber_does_nothing():
    hub = EventHub()
    hub.publish("job", _job(1))
    events = await _listen(hub)
    hub.publish("job", _job(2))
    assert await anext(events) == ("job", _job(2).model_dump_json())
    await events.aclose()


async def test_publishing_never_raises():
    hub = EventHub()
    events = await _listen(hub)
    hub.publish("run", RunEvent(id=1, summary="\ud800"))  # text that can't be written as JSON
    hub.publish("job", _job(2))
    assert await anext(events) == ("job", _job(2).model_dump_json())
    await events.aclose()


class _Failing:
    async def handle(self, _notification: JobChanged) -> None:
        raise RuntimeError("the listener broke")


async def test_a_failing_subscriber_never_fails_a_job():
    mediator = build_mediator(lambda m: m.register(JobChanged, _Failing))
    container = make_async_container(MediaryProvider(mediator))
    store, index = InMemoryJobStore(), FakeIndex()
    runner = JobRunner(store, index, runs=FakeRuns(), events=PublishedJobEvents(container))
    await runner.start()
    job = await runner.enqueue_index("demo", None, "default")
    assert await index.next() == "demo"
    index.done("demo")
    assert job.id is not None
    assert (await done(store, job.id)).state == "succeeded"
    await runner.shutdown()
    await container.close()


async def test_a_feed_that_cannot_publish_never_fails_its_run():
    container = make_async_container()  # holds no mediator, so every publish raises
    log = RunLog()
    feed = PublishedRunFeed(log, container)
    await feed.step(1, "search", "started")
    await feed.summary(1, "Done.")
    assert log.get(1) == ([("search", "started")], "Done.")
    await container.close()


@stream_query
@dataclass(frozen=True)
class _Count(StreamQuery[int]):
    up_to: int


class _CountHandler:
    async def handle(self, query: _Count) -> AsyncIterator[int]:
        for number in range(query.up_to):
            yield number


async def test_a_streamed_query_passes_through_the_tracing_behavior_whole():
    mediator: Mediator = build_mediator(lambda m: m.register(_Count, _CountHandler))
    container = make_async_container(MediaryProvider(mediator))
    async with container() as scope:
        scoped = await scope.get(Mediator)
        assert [n async for n in scoped.stream(_Count(3))] == [0, 1, 2]
        assert [n async for n in scoped.stream(_Count(0))] == []
    await container.close()
