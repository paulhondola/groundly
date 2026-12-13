"""Parent-lifeline helper: exit the worker and its descendants when stdin hits EOF."""

import os
import signal
import threading
import time
from typing import BinaryIO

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
        if grace > 0:
            try:
                os.kill(os.getpid(), signal.SIGTERM)
            except OSError:
                pass
            time.sleep(grace)
        _kill_descendants()
        os._exit(1)

    threading.Thread(target=_watch, name="lifeline", daemon=True).start()
