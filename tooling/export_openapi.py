"""Write Core's /api OpenAPI document to apps/web/openapi.json, the page's type source.
Builds the app with an idle RAG supervisor and starts nothing."""

import json
import sys
from pathlib import Path

from groundly_server.app import build_app, openapi_document
from groundly_server.infra.bridge import bridge_supervisor
from groundly_server.infra.rag import rag_supervisor
from groundly_server.infra.sandbox import sandbox_supervisor
from groundly_server.settings import Settings


def main(out: Path = Path("apps/web/openapi.json")) -> None:
    settings = Settings(home=Path("/nonexistent"))
    app = build_app(
        settings,
        rag_supervisor(settings),
        bridge_supervisor(settings),
        sandbox_supervisor(settings),
    )
    out.write_text(json.dumps(openapi_document(app), indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main(*[Path(a) for a in sys.argv[1:]])
