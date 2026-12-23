"""The mediator every host dispatches through, with Groundly's own cross-cutting behaviors."""

import logging
from collections.abc import AsyncIterator, Callable, Sequence

from groundly_telemetry import traced
from mediary import Mediator, Next, NextStream, NotificationCall

logger = logging.getLogger(__name__)
_ENDED = object()


class TracingBehavior:
    """One span per operation, named by its message type. Message fields and exception messages
    never enter the span: an error records only the exception's class name."""

    async def handle(self, message: object, next: Next[object]) -> object:
        with traced(type(message).__name__):
            return await next()

    async def handle_stream(
        self, message: object, next: NextStream[object]
    ) -> AsyncIterator[object]:
        """The span covers opening the stream: a span can't stay current across a yield."""
        items = aiter(next())
        with traced(type(message).__name__):
            first = await anext(items, _ENDED)
        if first is _ENDED:
            return
        yield first
        async for item in items:
            yield item


class IsolatedPublish:
    """Runs each subscriber in turn; a raising subscriber is logged and never fails the
    publisher. Consumers reconcile from state, so a missed notification corrupts nothing."""

    async def publish(self, calls: Sequence[NotificationCall], /) -> None:
        for call in calls:
            try:
                await call()
            except Exception as exc:  # noqa: BLE001 - isolation is the point
                logger.warning(
                    "notification subscriber %s failed: %s", call.handler, type(exc).__name__
                )


def build_mediator(register: Callable[[Mediator], None]) -> Mediator:
    """Registration is explicit (no scan): the composition root names every handler."""
    mediator = Mediator(publish_strategy=IsolatedPublish())
    mediator.use(TracingBehavior(), order=-1000)
    register(mediator)
    return mediator
