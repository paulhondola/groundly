"""`python -m groundly_rag`: the RAG service, spawned by Core on a private loopback port."""

import os
from pathlib import Path

import uvicorn
from groundly_telemetry import setup_tracing, shutdown_tracing

from groundly_rag.app import create_app
from groundly_rag.embedder import Embedder, HashEmbedder
from groundly_rag.pins import home


def main() -> None:
    port = int(os.environ["GROUNDLY_RAG_PORT"])
    token = os.environ["GROUNDLY_RAG_TOKEN"]
    root: Path = home()
    # GROUNDLY_RAG_EMBEDDER=hash is for tests only: no model, deterministic vectors.
    embedder: Embedder | None = (
        HashEmbedder() if os.environ.get("GROUNDLY_RAG_EMBEDDER") == "hash" else None
    )
    setup_tracing("groundly-rag", root / "traces.db")
    try:
        uvicorn.run(
            create_app(token=token, home=root, embedder=embedder),
            host="127.0.0.1",
            port=port,
            log_level="warning",
        )
    finally:
        shutdown_tracing()


if __name__ == "__main__":
    main()
