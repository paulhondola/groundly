import json
from pathlib import Path

from tooling.export_openapi import main


def test_committed_openapi_matches_the_app(tmp_path):
    main(tmp_path / "openapi.json")
    committed = Path(__file__).parents[2] / "apps/web/openapi.json"
    assert json.loads((tmp_path / "openapi.json").read_text()) == json.loads(committed.read_text())


def test_the_page_never_inserts_html():
    src = Path(__file__).parents[2] / "apps/web/src"
    assert not [p for p in src.rglob("*.svelte") if "{@html" in p.read_text()]
