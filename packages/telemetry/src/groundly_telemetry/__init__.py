"""Local tracing for Core and its private services. Spans carry operation names, HTTP methods, route
templates and status codes only: never course text, query text, paths or exception messages."""

import logging
import sys
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

from opentelemetry import context, propagate, trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_ON

from groundly_telemetry.reading import TraceReader, TracesUnreadable
from groundly_telemetry.sqlite import ATTRIBUTES, SQLiteSpanExporter, prune_spans

__all__ = [
    "ATTRIBUTES",
    "FASTAPI_TELEMETRY_OFF",
    "SQLiteSpanExporter",
    "TraceReader",
    "TracesUnreadable",
    "TracingMiddleware",
    "flush_tracing",
    "inject_headers",
    "prune_spans",
    "setup_logging",
    "setup_tracing",
    "shutdown_tracing",
    "traced",
]

_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s trace=%(trace_id)s span=%(span_id)s %(message)s"


# FastAPI's native telemetry records url.path, url.query and exception messages; every Groundly
# FastAPI app passes this as `FastAPI(telemetry=...)` so TracingMiddleware is the only HTTP span.
FASTAPI_TELEMETRY_OFF = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "operation_spans": False,
    "auto_configure": False,
}


class _Swappable(SpanProcessor):
    """The global provider is set once per process; setup/shutdown swap the processor inside."""

    def __init__(self) -> None:
        self.inner: BatchSpanProcessor | None = None

    def on_start(self, span, parent_context=None) -> None:
        if self.inner:
            self.inner.on_start(span, parent_context)

    def on_end(self, span) -> None:
        if self.inner:
            self.inner.on_end(span)

    def shutdown(self) -> None:
        if self.inner:
            self.inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self.inner.force_flush(timeout_millis) if self.inner else True


_processor = _Swappable()
_provider: TracerProvider | None = None
_flush_lock = threading.Lock()
_flusher: threading.Thread | None = None


def setup_tracing(service: str, db_path: Path) -> TracerProvider:
    global _provider
    if _provider is None:
        # Given here, the sampler overrides both OTEL_TRACES_SAMPLER and a caller's
        # "not sampled" traceparent: every span is recorded.
        _provider = TracerProvider(sampler=ALWAYS_ON, resource=Resource({"service.name": service}))
        _provider.add_span_processor(_processor)
        trace.set_tracer_provider(_provider)
    shutdown_tracing()
    _processor.inner = BatchSpanProcessor(SQLiteSpanExporter(db_path))
    return _provider


def shutdown_tracing() -> None:
    inner, _processor.inner = _processor.inner, None
    if inner:
        inner.force_flush()
        inner.shutdown()


def flush_tracing(seconds: float = 1.0) -> None:
    """Write the spans this process still holds, waiting at most `seconds`. It blocks, so async
    code calls it through `asyncio.to_thread`."""
    global _flusher
    inner = _processor.inner
    if inner is None:
        return
    deadline = time.monotonic() + seconds
    # The SDK's force_flush ignores its timeout and exports on the calling thread, so it runs on
    # a thread of its own, one at a time. A flush already running may have read the queue before
    # this caller's span was in it: wait for it, then flush again. One that another caller
    # started meanwhile is new enough.
    with _flush_lock:
        running = _flusher
    if running:
        running.join(max(0, deadline - time.monotonic()))
    with _flush_lock:
        if _flusher is None or not _flusher.is_alive():
            thread = threading.Thread(target=inner.force_flush, name="groundly-flush", daemon=True)
            try:
                thread.start()
            except RuntimeError:  # no thread to be had: the background write still happens
                return
            _flusher = thread
        current = _flusher
    current.join(max(0, deadline - time.monotonic()))


def inject_headers(headers: dict[str, str]) -> dict[str, str]:
    propagate.inject(headers)
    return headers


@contextmanager
def traced(
    name: str,
    *,
    links: Sequence[trace.SpanContext] = (),
    root: bool = False,
    **attributes: str | int | None,
) -> Iterator[trace.Span]:
    """Run a block inside a span with `groundly.<key>` attributes and safe error recording."""
    tracer = trace.get_tracer("groundly")
    attrs = {f"groundly.{k}": v for k, v in attributes.items() if v is not None}
    span_links = [trace.Link(ctx) for ctx in links if ctx.is_valid] or None
    parent_ctx = context.Context() if root else None
    with tracer.start_as_current_span(
        name,
        context=parent_ctx,
        attributes=attrs or None,
        links=span_links,
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield span
        except BaseException as exc:
            span.set_status(trace.StatusCode.ERROR, type(exc).__name__)
            raise


class _TraceFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        ctx = trace.get_current_span().get_span_context()
        if ctx.is_valid:
            record.trace_id = f"{ctx.trace_id:032x}"
            record.span_id = f"{ctx.span_id:016x}"
        else:
            record.trace_id = "-"
            record.span_id = "-"
        return True


class _GroundlyHandler(logging.StreamHandler[TextIO]):
    pass


def setup_logging() -> None:
    """Install the stderr root handler carrying trace and span ids."""
    root = logging.getLogger()
    for existing in list(root.handlers):
        if isinstance(existing, _GroundlyHandler):
            root.removeHandler(existing)
    handler = _GroundlyHandler(sys.stderr)
    handler.setFormatter(logging.Formatter(_LOG_FORMAT))
    handler.addFilter(_TraceFilter())
    root.addHandler(handler)
    if root.level == logging.NOTSET or root.level > logging.INFO:
        root.setLevel(logging.INFO)
    # httpx writes a line for every request, and a run reads its agent's output all along.
    logging.getLogger("httpx").setLevel(logging.WARNING)


class TracingMiddleware:
    """One SERVER span per HTTP request, named by method and matched route template."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        carrier = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        method = scope["method"]
        tracer = trace.get_tracer("groundly")
        token = context.attach(propagate.extract(carrier))
        try:
            with tracer.start_as_current_span(
                f"{method} unmatched",
                kind=trace.SpanKind.SERVER,
                record_exception=False,
                set_status_on_exception=False,
            ) as span:
                span.set_attribute("http.request.method", method)

                async def traced_send(message) -> None:
                    if message["type"] == "http.response.start":
                        span.set_attribute("http.response.status_code", message["status"])
                    await send(message)

                try:
                    await self.app(scope, receive, traced_send)
                except Exception as exc:
                    span.set_status(trace.StatusCode.ERROR, type(exc).__name__)
                    raise
                finally:
                    route = scope.get("route")
                    path = getattr(route, "path", None)
                    span.update_name(f"{method} {path or 'unmatched'}")
        finally:
            context.detach(token)
