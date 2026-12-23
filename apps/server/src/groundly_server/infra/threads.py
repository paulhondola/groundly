"""Blocking work whose thread must not outlive the caller's cleanup."""

import asyncio
import contextlib
from collections.abc import Callable
from typing import TypeVar

_T = TypeVar("_T")


async def run_to_end(fn: Callable[..., _T], *args: object) -> _T:
    """Run blocking `fn` in a thread. A cancelled caller waits for the thread to end before the
    cancellation goes on, so nothing runs under its cleanup."""
    # An executor future, not a task: loop teardown cancels every task.
    future = asyncio.get_running_loop().run_in_executor(None, fn, *args)
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        while not future.done():  # a second cancel must not let the cleanup start either
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait([future])
        future.exception()  # retrieved: the cancellation is what is reported
        raise
