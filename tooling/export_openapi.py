"""Write Core's /api OpenAPI document to apps/web/openapi.json, the page's type source.
Builds the app with a dummy RAG client and starts nothing."""

import json
import sys
from pathlib import Path

import httpx
from groundly_server.app import build_app, openapi_document
from groundly_server.settings import Settings


def main(out: Path = Path("apps/web/openapi.json")) -> None:
    app = build_app(Settings(home=Path("/nonexistent")), httpx.AsyncClient())
    out.write_text(json.dumps(openapi_document(app), indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main(*[Path(a) for a in sys.argv[1:]])
