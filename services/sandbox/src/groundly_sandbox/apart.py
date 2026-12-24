"""Blocking work in a thread of its own, with a limit. A path on a network folder that has gone
can block for ever, and the loop's default pool, which Stop needs, would fill with such calls."""

import asyncio
import contextlib
import threading
from collections.abc import Callable
from functools import partial
from typing import TypeVar

T = TypeVar("T")


async def apart(work: Callable[[], T], seconds: float) -> T:
    """Run `work` in a new daemon thread, and raise TimeoutError after `seconds`. The thread is
    then left behind, and whatever it brings later is dropped."""
    loop = asyncio.get_running_loop()
    answer: asyncio.Future[T] = loop.create_future()

    def deliver(settle: Callable[[], None]) -> None:
        if not answer.done():
            settle()

    def run() -> None:
        try:
            settle = partial(answer.set_result, work())
        except BaseException as exc:  # noqa: BLE001 - raised again where it is awaited
            settle = partial(answer.set_exception, exc)
        with contextlib.suppress(RuntimeError):  # the loop has closed
            loop.call_soon_threadsafe(deliver, settle)

    threading.Thread(target=run, daemon=True).start()
    async with asyncio.timeout(seconds):
        return await answer
