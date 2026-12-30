"""The agents' lists: one shared reading per agent, held until a refresh or a new adapter."""

import asyncio
import gc
import logging

import pytest
from groundly_contracts.acp import AgentOptions, ModelOption, Provider
from groundly_server.modules.runs.application import OptionLists

CLAUDE = Provider(
    id="claude",
    label="Claude",
    available=True,
    cause=None,
    install_command=None,
    install="adapter-1",
)


def _list(model: str) -> AgentOptions:
    return AgentOptions(efforts=[], models=[ModelOption(id=model, label=model, efforts=[])])


class Reads:
    """A counting `read`, held until `go` is set."""

    def __init__(self) -> None:
        self.count = 0
        self.go = asyncio.Event()
        self.go.set()
        self.error: Exception | None = None

    async def __call__(self) -> AgentOptions:
        self.count += 1
        number = self.count
        await self.go.wait()
        if self.error:
            raise self.error
        return _list(f"model-{number}")


async def _turns() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_a_list_is_read_once():
    lists, read = OptionLists(), Reads()
    assert await lists.get(CLAUDE, read) == _list("model-1")
    assert await lists.get(CLAUDE, read) == _list("model-1")
    assert read.count == 1
    lists.drop("claude")
    assert await lists.get(CLAUDE, read) == _list("model-2")


async def test_callers_at_once_share_one_reading():
    lists, read = OptionLists(), Reads()
    read.go.clear()
    callers = [asyncio.create_task(lists.get(CLAUDE, read, refresh=r)) for r in (False, True)]
    await _turns()
    read.go.set()
    assert await asyncio.gather(*callers) == [_list("model-1")] * 2
    assert read.count == 1


async def test_a_refresh_and_a_changed_install_read_again():
    lists, read = OptionLists(), Reads()
    await lists.get(CLAUDE, read)
    assert await lists.get(CLAUDE, read, refresh=True) == _list("model-2")
    newer = CLAUDE.model_copy(update={"install": "adapter-2"})
    assert await lists.get(newer, read) == _list("model-3")
    assert await lists.get(newer, read) == _list("model-3")


async def test_a_failure_reaches_everyone_and_is_not_kept():
    lists, read = OptionLists(), Reads()
    read.go.clear()
    read.error = RuntimeError("no list")
    callers = [asyncio.create_task(lists.get(CLAUDE, read)) for _ in range(2)]
    await _turns()
    read.go.set()
    failed = await asyncio.gather(*callers, return_exceptions=True)
    assert failed == [read.error, read.error]
    read.error = None
    assert await lists.get(CLAUDE, read) == _list("model-2")


async def test_a_refresh_that_fails_keeps_no_old_list():
    lists, read = OptionLists(), Reads()
    await lists.get(CLAUDE, read)
    read.error = RuntimeError("no list")
    with pytest.raises(RuntimeError):
        await lists.get(CLAUDE, read, refresh=True)
    read.error = None
    assert await lists.get(CLAUDE, read) == _list("model-3")


async def test_a_caller_who_leaves_cancels_nothing(caplog):
    caplog.set_level(logging.DEBUG)
    logged: list[dict] = []
    asyncio.get_running_loop().set_exception_handler(lambda _loop, context: logged.append(context))

    lists, read = OptionLists(), Reads()
    read.go.clear()
    first, second = (asyncio.create_task(lists.get(CLAUDE, read)) for _ in range(2))
    await _turns()
    first.cancel()
    read.go.set()
    assert await second == _list("model-1")
    assert await lists.get(CLAUDE, read) == _list("model-1") and read.count == 1

    read.go.clear()
    read.error = RuntimeError("SECRET-AGENT-TEXT")
    both = [asyncio.create_task(lists.get(CLAUDE, read, refresh=True)) for _ in range(2)]
    await _turns()
    for caller in both:
        caller.cancel()
    await asyncio.gather(*both, return_exceptions=True)
    read.go.set()
    await _turns()
    gc.collect()  # an exception nobody retrieved is logged when its task goes
    assert logged == [] and "SECRET-AGENT-TEXT" not in caplog.text


async def test_changed_install_starts_a_new_reading_and_ignores_the_old_one():
    lists = OptionLists()
    gates = [asyncio.Event(), asyncio.Event()]
    reads = 0

    async def read() -> AgentOptions:
        nonlocal reads
        reads += 1
        number = reads
        await gates[number - 1].wait()
        return _list(f"model-{number}")

    older = asyncio.create_task(lists.get(CLAUDE, read))
    await _turns()

    newer_provider = CLAUDE.model_copy(update={"install": "adapter-2"})
    gates[1].set()
    newer_result = await asyncio.wait_for(lists.get(newer_provider, read, refresh=True), timeout=1)
    assert newer_result == _list("model-2")
    assert reads == 2

    gates[0].set()
    assert await older == _list("model-1")
    assert await lists.get(newer_provider, read) == _list("model-2")
    assert reads == 2


async def test_an_older_reading_finishing_first_does_not_clear_the_newer_reading():
    lists = OptionLists()
    gates = [asyncio.Event(), asyncio.Event()]
    reads = 0

    async def read() -> AgentOptions:
        nonlocal reads
        reads += 1
        number = reads
        await gates[number - 1].wait()
        return _list(f"model-{number}")

    older = asyncio.create_task(lists.get(CLAUDE, read))
    await _turns()

    newer_provider = CLAUDE.model_copy(update={"install": "adapter-2"})
    newer = asyncio.create_task(lists.get(newer_provider, read, refresh=True))
    await _turns()

    gates[0].set()
    assert await older == _list("model-1")

    shared = asyncio.create_task(lists.get(newer_provider, read))
    await _turns()
    gates[1].set()
    assert await asyncio.gather(newer, shared) == [_list("model-2")] * 2
    assert reads == 2
    assert await lists.get(newer_provider, read) == _list("model-2")
    assert reads == 2
