"""Parent-lifeline helper: exit the worker and its descendants when stdin hits EOF."""

import os
import queue
import threading
from collections.abc import Iterator
from typing import TextIO

from groundly_telemetry.service import exit_at_eof, kill_descendants

__all__ = ["exit_at_eof", "parent_requests"]


def parent_requests(stream: TextIO) -> Iterator[str]:
    """Drain the extractor's request pipe even while the parser is busy.

    The parent sends one request at a time and keeps stdin open until the last reply.
    Normal shutdown consumes the sentinel. A stuck parser cannot consume it.
    """
    lines: queue.SimpleQueue[str | None] = queue.SimpleQueue()
    stopped = threading.Event()

    def read() -> None:
        try:
            for line in stream:
                lines.put(line)
        finally:
            lines.put(None)
            if not stopped.wait(1):
                kill_descendants()
                os._exit(1)

    threading.Thread(target=read, name="extraction-lifeline", daemon=True).start()
    try:
        while (line := lines.get()) is not None:
            yield line
    finally:
        stopped.set()
