from pathlib import Path

import pytest
from groundly_cli.app import app
from groundly_contracts.runtime import NOT_RUNNING, start_path
from typer.testing import CliRunner

from tests.cli.conftest import free_port

PDF = Path(__file__).parents[1] / "fixtures/corpus/Lectures/01-processes.pdf"


def test_every_verb_names_the_missing_server(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    for argv in (["status"], ["stop"], ["search", "demo", "q"], ["index", "demo", str(tmp_path)]):
        r = CliRunner().invoke(app, argv)
        assert r.exit_code == 1 and NOT_RUNNING in r.output, argv


@pytest.mark.slow
def test_index_and_search_print_files_and_cited_hits(core_url):
    r = CliRunner().invoke(app, ["index", "demo", str(PDF)])
    assert r.exit_code == 0, r.output
    assert "indexed  01-processes.pdf  (3 pages," in r.output
    r = CliRunner().invoke(app, ["search", "demo", "circular wait deadlock conditions"])
    assert r.exit_code == 0, r.output
    assert "groundly://demo/01-processes.pdf#page=3" in r.output.splitlines()[0]


@pytest.mark.slow
def test_start_twice_reports_the_running_server(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    monkeypatch.setenv("GROUNDLY_PORT", str(free_port()))
    monkeypatch.setenv("GROUNDLY_RAG_EMBEDDER", "hash")
    try:
        r = CliRunner().invoke(app, ["start"])
        assert r.exit_code == 0, r.output
        r = CliRunner().invoke(app, ["start"])
        assert r.exit_code == 0 and "already running" in r.output
    finally:
        r = CliRunner().invoke(app, ["stop"])
    assert r.exit_code == 0, r.output
    assert not start_path().exists()
