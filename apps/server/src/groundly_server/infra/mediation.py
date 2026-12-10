"""The mediator every host dispatches through, with Groundly's own cross-cutting behaviors."""

import logging
from collections.abc import Callable, Sequence

from mediary import Mediator, Next, NotificationCall
from opentelemetry import trace

logger = logging.getLogger(__name__)


class TracingBehavior:
    """One span per operation, named by its message type. Message fields and exception messages
    never enter the span: an error records only the exception's class name."""

    async def handle(self, message: object, next: Next[object]) -> object:
        tracer = trace.get_tracer("groundly")
        with tracer.start_as_current_span(
            type(message).__name__, record_exception=False, set_status_on_exception=False
        ) as span:
            try:
                return await next()
            except BaseException as exc:
                span.set_status(trace.Status(trace.StatusCode.ERROR, type(exc).__name__))
                raise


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
