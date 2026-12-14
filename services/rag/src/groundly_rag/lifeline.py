"""Parent-lifeline helper: exit the worker and its descendants when stdin hits EOF."""

import os
import queue
import signal
import threading
import time
from collections.abc import Iterator
from typing import BinaryIO, TextIO

import psutil


def _kill_descendants() -> None:
    try:
        children = psutil.Process(os.getpid()).children(recursive=True)
    except psutil.Error:
        children = []
    for child in children:
        try:
            child.kill()
        except psutil.Error:
            pass
    if children:
        psutil.wait_procs(children, timeout=1.0)


def exit_at_eof(stream: BinaryIO, grace: float = 5) -> None:
    """Watch `stream` in a daemon thread; on EOF, send SIGTERM, wait `grace` seconds, then
    force-kill descendants and exit if the process is still running."""

    def _watch() -> None:
        while True:
            try:
                if not stream.read(4096):
                    break
            except (OSError, ValueError):
                break
        # SIGTERM on Windows terminates immediately, skipping descendant cleanup.
        if grace > 0 and os.name != "nt":
            try:
                os.kill(os.getpid(), signal.SIGTERM)
            except OSError:
                pass
            time.sleep(grace)
        _kill_descendants()
        os._exit(1)

    threading.Thread(target=_watch, name="lifeline", daemon=True).start()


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
                _kill_descendants()
                os._exit(1)

    threading.Thread(target=read, name="extraction-lifeline", daemon=True).start()
    try:
        while (line := lines.get()) is not None:
            yield line
    finally:
        stopped.set()
