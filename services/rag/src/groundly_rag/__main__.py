"""`python -m groundly_rag`: the RAG service, spawned by Core on a private loopback port."""

import os
import signal
import sys
import threading
import time
from pathlib import Path

import uvicorn
from groundly_telemetry import setup_tracing, shutdown_tracing

from groundly_rag.app import create_app
from groundly_rag.embedder import Embedder, HashEmbedder
from groundly_rag.pins import home
from groundly_rag.reranker import OverlapReranker, Reranker


def _on_signal(_signum, _frame) -> None:
    """uvicorn re-raises the signal that stopped it once it has shut down; with the default
    handler that kills the service before it flushes its last span batch."""
    raise SystemExit(0)


def _exit_with_parent() -> None:
    """Core may die without stopping the service (SIGKILL, crash); an orphan would keep bge-m3
    loaded. Once the parent is gone, stop as if Core had sent SIGTERM."""
    parent = os.getppid()

    def watch() -> None:
        while os.getppid() == parent:
            time.sleep(1)
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=watch, daemon=True).start()


def main() -> None:
    port = int(os.environ["GROUNDLY_RAG_PORT"])
    token = os.environ.pop("GROUNDLY_RAG_TOKEN")  # children (the extractor) never inherit it
    root: Path = home()
    # GROUNDLY_RAG_EMBEDDER=hash is for tests only: no models, deterministic stub scorers.
    use_hash = os.environ.get("GROUNDLY_RAG_EMBEDDER") == "hash"
    embedder: Embedder | None = HashEmbedder() if use_hash else None
    reranker: Reranker | None = OverlapReranker() if use_hash else None
    # GROUNDLY_RAG_EXTRACTOR=<script> replaces the extraction worker; for tests only.
    stub = os.environ.get("GROUNDLY_RAG_EXTRACTOR")
    extractor_argv = [sys.executable, stub] if stub else None
    setup_tracing("groundly-rag", root / "traces.db")
    signal.signal(signal.SIGTERM, _on_signal)
    _exit_with_parent()
    try:
        uvicorn.run(
            create_app(
                token=token,
                home=root,
                embedder=embedder,
                reranker=reranker,
                extractor_argv=extractor_argv,
            ),
            host="127.0.0.1",
            port=port,
            log_level="warning",
            timeout_graceful_shutdown=5,
        )
    finally:
        shutdown_tracing()


if __name__ == "__main__":
    main()
