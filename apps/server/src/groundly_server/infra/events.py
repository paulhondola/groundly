"""What /api/events tells the page. One bounded queue per listener, in memory: publishing never
waits and never fails, so no listener can hold up a job or a run. Nothing is replayed."""

import asyncio
import logging
from collections.abc import AsyncGenerator

from pydantic import BaseModel

log = logging.getLogger(__name__)

QUEUE_LIMIT = 256

_Queue = asyncio.Queue[tuple[str, str] | None]


class EventHub:
    def __init__(self) -> None:
        self._queues: set[_Queue] = set()

    @property
    def listeners(self) -> int:
        return len(self._queues)

    def publish(self, name: str, data: BaseModel) -> None:
        """A listener with a full queue is ended, and reads the state when it reconnects."""
        try:
            event = name, data.model_dump_json()
        except ValueError as exc:  # the data may quote an agent, so only the type is logged
            log.warning("a %s event was not sent: %s", name, type(exc).__name__)
            return
        for queue in list(self._queues):
            if not queue.full():
                queue.put_nowait(event)
                continue
            self._queues.discard(queue)
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait(None)

    async def subscribe(self) -> AsyncGenerator[tuple[str, str] | None, None]:
        """None once listening, then each event as (name, JSON)."""
        queue: _Queue = asyncio.Queue(QUEUE_LIMIT)
        self._queues.add(queue)
        try:
            yield None
            while event := await queue.get():
                yield event
        finally:
            self._queues.discard(queue)
