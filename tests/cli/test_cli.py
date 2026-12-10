from pathlib import Path
from typing import ClassVar

import pytest
from groundly_cli import app as cli
from groundly_cli.app import app
from groundly_contracts.api import (
    BrokenSubject,
    FileOutcome,
    IndexResult,
    Removed,
    SourceInfo,
    SubjectInfo,
    SubjectList,
)
from groundly_contracts.runtime import NOT_RUNNING, start_path
from typer.testing import CliRunner

from tests.cli.conftest import free_port

CORPUS = Path(__file__).parents[1] / "fixtures/corpus"


def test_every_verb_names_the_missing_server(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    for argv in (
        ["status"],
        ["stop"],
        ["search", "demo", "q"],
        ["index", "demo", str(tmp_path)],
        ["subjects"],
        ["title", "demo", "OS"],
        ["remove", "demo", "-y"],
    ):
        r = CliRunner().invoke(app, argv)
        assert r.exit_code == 1 and NOT_RUNNING in r.output, argv


def _outcome(path, status, error=None):
    return FileOutcome(
        source="corpus", relative_path=path, status=status, pages=2, chunks=5, error=error
    )


class FakeClient:
    calls: ClassVar[list] = []
    result = IndexResult(
        subject="os",
        linked="corpus",
        files=[
            _outcome("a.md", "unchanged"),
            _outcome("b.md", "indexed"),
            _outcome("c.md", "missing"),
            _outcome("d.md", "failed", "cannot read: denied"),
        ],
        unavailable_sources=[],
    )

    def index(self, subject, path=None, name=None):
        self.calls.append((subject, path, name))
        return self.result


def test_index_links_prints_outcomes_and_a_summary(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "Client", FakeClient)
    r = CliRunner().invoke(app, ["index", "os", str(tmp_path), "--name", "corpus"])
    assert FakeClient.calls[-1] == ("os", tmp_path, "corpus")
    assert r.exit_code == 1  # a file failed
    lines = r.output.splitlines()
    assert lines[0] == f"linked corpus → {tmp_path.resolve()}"
    assert "indexed  corpus/b.md  (2 pages, 5 chunks)" in lines
    assert "missing  corpus/c.md" in lines
    assert "failed   corpus/d.md  — cannot read: denied" in lines
    assert not any("a.md" in line for line in lines)
    assert lines[-1] == "1 indexed, 1 unchanged, 1 missing, 1 failed"
    r = CliRunner().invoke(app, ["index", "os", "-v"])
    assert FakeClient.calls[-1] == ("os", None, None)
    assert "unchanged corpus/a.md" in r.output.splitlines()
    r = CliRunner().invoke(app, ["index", "os", "--name", "labs"])
    assert r.exit_code == 1 and "pass the FOLDER" in r.output


class FakeSubjects:
    calls: ClassVar[list] = []

    def subjects(self):
        return SubjectList(
            subjects=[
                SubjectInfo(
                    name="os",
                    title="Operating Systems",
                    materials=4,
                    sources=[
                        SourceInfo(name="corpus", available=False),
                        SourceInfo(name="labs", available=True),
                    ],
                ),
                SubjectInfo(name="db", title=None, materials=0, sources=[]),
            ],
            broken=[BrokenSubject(name="ml", error="sources.toml: file: bad")],
        )

    def title(self, subject, title):
        self.calls.append(("title", subject, title))
        return SubjectInfo(name=subject, title=title, materials=0, sources=[])

    def remove(self, subject):
        self.calls.append(("remove", subject))
        return Removed(subject=subject)


def test_subjects_lists_titles_and_unavailable_sources(monkeypatch):
    monkeypatch.setattr(cli, "Client", FakeSubjects)
    r = CliRunner().invoke(app, ["subjects"])
    assert r.exit_code == 0, r.output
    assert r.stdout.splitlines() == [
        "os  Operating Systems  4 materials  unavailable: corpus",
        "db  0 materials",
    ]
    assert r.stderr.splitlines() == ["ml: sources.toml: file: bad"]


def test_title_and_remove_ask_before_deleting(monkeypatch):
    monkeypatch.setattr(cli, "Client", FakeSubjects)
    r = CliRunner().invoke(app, ["title", "os", "Operating Systems"])
    assert r.exit_code == 0 and FakeSubjects.calls[-1] == ("title", "os", "Operating Systems")
    FakeSubjects.calls.clear()
    r = CliRunner().invoke(app, ["remove", "os"], input="n\n")
    prompt = (
        "Remove os? Its index, questions and progress are deleted; "
        "linked folders are not touched. [y/N]"
    )
    assert prompt in r.output and r.exit_code == 1 and FakeSubjects.calls == []
    r = CliRunner().invoke(app, ["remove", "os"], input="y\n")
    assert r.exit_code == 0 and FakeSubjects.calls == [("remove", "os")]
    r = CliRunner().invoke(app, ["remove", "os", "-y"])
    assert r.exit_code == 0 and prompt not in r.output and "removed os" in r.output


@pytest.mark.slow
def test_index_and_search_print_files_and_cited_hits(core_url):
    r = CliRunner().invoke(app, ["index", "demo", str(CORPUS)])
    assert r.exit_code == 0, r.output
    assert "indexed  corpus/Lectures/01-processes.pdf  (3 pages," in r.output
    r = CliRunner().invoke(app, ["search", "demo", "circular wait deadlock conditions"])
    assert r.exit_code == 0, r.output
    assert "groundly://demo/corpus/Lectures/01-processes.pdf#page=3" in r.output.splitlines()[0]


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
