"""`python -m groundly_rag`: the RAG service, spawned by Core on a private loopback port."""

import contextlib
import os
import signal
import socket
import sys
from pathlib import Path

import uvicorn
from groundly_telemetry import setup_logging, setup_tracing, shutdown_tracing
from groundly_telemetry.service import write_port

from groundly_rag.app import create_app
from groundly_rag.embedder import Embedder, HashEmbedder
from groundly_rag.lifeline import exit_at_eof
from groundly_rag.models.store import default_store
from groundly_rag.pins import home
from groundly_rag.reranker import OverlapReranker, Reranker


def _on_signal(_signum, _frame) -> None:
    """uvicorn re-raises the signal that stopped it once it has shut down; with the default
    handler that kills the service before it flushes its last span batch."""
    raise SystemExit(0)


def main() -> None:
    out = os.dup(1)
    os.dup2(2, 1)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    port = sock.getsockname()[1]

    try:
        write_port(out, port)
        token = os.environ.pop("GROUNDLY_RAG_TOKEN")  # children (the extractor) never inherit it
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        # Disable transformers' threaded safetensors loader (Python 3.14 GIL deadlock).
        os.environ.setdefault("HF_DEACTIVATE_ASYNC_LOAD", "1")
        root: Path = home()
        models = default_store(root)
        # GROUNDLY_RAG_EMBEDDER=hash is for tests only: no models, deterministic stub scorers.
        use_hash = os.environ.get("GROUNDLY_RAG_EMBEDDER") == "hash"
        embedder: Embedder | None = HashEmbedder() if use_hash else None
        reranker: Reranker | None = OverlapReranker() if use_hash else None
        # GROUNDLY_RAG_EXTRACTOR=<script> replaces the extraction worker; for tests only.
        stub = os.environ.get("GROUNDLY_RAG_EXTRACTOR")
        extractor_argv = [sys.executable, stub] if stub else None
        embedder_idle = int(os.environ.get("GROUNDLY_RAG_EMBEDDER_IDLE") or 600)
        reranker_idle = int(os.environ.get("GROUNDLY_RAG_RERANKER_IDLE") or 300)

        setup_logging()
        setup_tracing("groundly-rag", root / "traces.db")
        try:
            signal.signal(signal.SIGTERM, _on_signal)
            exit_at_eof(sys.stdin.buffer)
            config = uvicorn.Config(
                create_app(
                    token=token,
                    home=root,
                    embedder=embedder,
                    reranker=reranker,
                    extractor_argv=extractor_argv,
                    embedder_idle=embedder_idle,
                    reranker_idle=reranker_idle,
                    models=models,
                    # For benchmarks: also offer the presets students don't get.
                    all_presets=os.environ.get("GROUNDLY_RAG_ALL_PRESETS") == "1",
                ),
                log_level="warning",
                log_config=None,
                timeout_graceful_shutdown=5,
                proxy_headers=False,
            )
            uvicorn.Server(config).run(sockets=[sock])
        finally:
            shutdown_tracing()
    finally:
        with contextlib.suppress(OSError):
            sock.close()


if __name__ == "__main__":
    main()
