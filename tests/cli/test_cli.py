import asyncio
import os
import re
import shutil
import threading
from pathlib import Path
from typing import ClassVar

import httpx
import pytest
import typer
from groundly_cli import app as cli
from groundly_cli.app import app
from groundly_client import (
    Client,
    ExportCounts,
    GroundlyError,
    NotRunning,
)
from groundly_contracts.api import (
    BrokenSubject,
    ExportInfo,
    ExportPart,
    FileOutcome,
    FusedPlace,
    HitExplain,
    ImportInfo,
    IndexInfo,
    IndexList,
    JobDetail,
    JobInfo,
    JobList,
    Removed,
    SearchHit,
    SearchResult,
    SearchSettings,
    SourceInfo,
    SubjectInfo,
    SubjectList,
    Unloaded,
)
from groundly_contracts.runtime import NOT_RUNNING, StartInfo, start_path
from groundly_contracts.sandbox import SandboxSupport
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.fusion import METHODS
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.modules.system import application as system_application
from groundly_server.settings import Settings
from typer.testing import CliRunner

from tests.cli.conftest import free_port
from tests.conftest import running
from tests.rag.test_retrieval import reversed_rrf
from tests.runs import run_core
from tests.worker import FixedWorker, no_agents


def test_every_verb_names_the_missing_server(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    for argv in (
        ["status"],
        ["stop"],
        ["search", "demo", "q"],
        ["index", "demo", str(tmp_path)],
        ["subjects"],
        ["export", "demo"],
        ["title", "demo", "OS"],
        ["remove", "demo", "-y"],
        ["jobs"],
        ["backup", "--to", "bk"],
        ["restore", "bk"],
        ["jobs", "cancel", "1"],
        ["jobs", "retry", "1"],
        ["models"],
        ["models", "install"],
        ["models", "uninstall", "-y"],
        ["models", "unload"],
        ["cache"],
        ["cache", "demo"],
        ["cache", "--subject", "clear"],
        ["cache", "clear", "demo", "-y"],
        ["cache", "clear", "--all", "-y"],
        ["indexes", "demo"],
        ["indexes", "use", "demo", "fixed"],
        ["indexes", "delete", "demo", "fixed", "-y"],
    ):
        r = CliRunner().invoke(app, argv)
        assert r.exit_code == 1 and NOT_RUNNING in r.output, argv


def _outcome(path, status, error=None):
    return FileOutcome(
        source="corpus", relative_path=path, status=status, pages=2, chunks=5, error=error
    )


A, B, C, D = (
    _outcome("a.md", "unchanged"),
    _outcome("b.md", "indexed"),
    _outcome("c.md", "missing"),
    _outcome("d.md", "failed", "cannot read: denied"),
)


def _job(job_id=7, state="queued", items=None, **fields):
    base = {
        "id": job_id,
        "kind": "index",
        "subject": "os",
        "sources": None,
        "state": state,
        "created_at": "t",
        "started_at": None,
        "finished_at": None,
        "retry_of": None,
        "error": None,
        "reason": None,
        **fields,
    }
    return JobInfo(**base) if items is None else JobDetail(**base, items=items)


class FakeClient:
    """Each job() poll returns the next scripted step, or raises it."""

    calls: ClassVar[list] = []
    script: ClassVar[list] = []

    def __init__(self, base_url: str | None = None) -> None:
        self.base_url = base_url

    def index(self, subject, path=None, name=None, copy=False, index=None):
        extra = [*(["copy"] if copy else []), *([index] if index else [])]
        self.calls.append(("index", subject, path, name, *extra))
        return _job(linked="corpus" if path is not None else None)

    def job(self, job_id):
        self.calls.append(("job", job_id))
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step

    def subjects(self):
        return SubjectList(subjects=[], broken=[])

    listed: ClassVar[list] = []  # what indexes() answers, or raises

    def indexes(self, subject):
        self.calls.append(("indexes", subject))
        if isinstance(self.listed, BaseException):
            raise self.listed
        return IndexList(items=list(self.listed))

    def use_index(self, subject, index):
        self.calls.append(("use_index", subject, index))
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step

    def delete_index(self, subject, index):
        self.calls.append(("delete_index", subject, index))
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step

    def jobs(self, backups=False):
        return JobList(
            jobs=[_job(8, "running", kind="import"), _job(7, "failed", error="RAG down")]
        )

    def cancel_job(self, job_id):
        self.calls.append(("cancel", job_id))
        return _job(job_id, "cancelling")

    def retry_job(self, job_id):
        self.calls.append(("retry", job_id))
        return _job(9, retry_of=job_id)

    def unload_models(self):
        self.calls.append(("unload_models",))
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(cli, "Client", FakeClient)
    monkeypatch.setattr(cli, "POLL_SECONDS", 0)
    FakeClient.calls.clear()
    FakeClient.script.clear()
    monkeypatch.setattr(FakeClient, "listed", [])
    return FakeClient


def test_index_prints_each_item_once_then_the_summary_and_the_state(tmp_path, fake):
    fake.script += [
        _job(state="running", items=[A, B]),
        _job(state="succeeded", items=[A, B, C, D]),
    ]
    r = CliRunner().invoke(app, ["index", "os", str(tmp_path), "--name", "corpus"])
    assert fake.calls == [
        ("index", "os", tmp_path, "corpus"),
        ("job", 7),
        ("job", 7),
        ("indexes", "os"),
    ]
    assert r.exit_code == 1  # a file failed
    assert r.output.splitlines() == [
        "job 7 queued",
        f"linked corpus → {tmp_path.resolve()}",
        "indexed  corpus/b.md  (2 pages, 5 chunks)",
        "missing  corpus/c.md",
        "failed   corpus/d.md  — cannot read: denied",
        "1 indexed, 1 unchanged, 0 ignored, 1 missing, 1 failed",
        "job 7 succeeded",
    ]
    fake.script += [_job(state="succeeded", items=[A, B])]
    r = CliRunner().invoke(app, ["index", "os", "-v"])
    assert r.exit_code == 0 and fake.calls[-3] == ("index", "os", None, None)
    assert "unchanged corpus/a.md" in r.output.splitlines()


def test_index_copy_says_what_it_copies(tmp_path, fake):
    fake.script += [_job(state="succeeded", items=[A])]
    r = CliRunner().invoke(app, ["index", "os", str(tmp_path), "--copy"])
    assert r.exit_code == 0, r.output
    assert fake.calls[0] == ("index", "os", tmp_path, None, "copy")
    assert r.output.splitlines()[:2] == ["job 7 queued", f"copying {tmp_path.resolve()} into os"]
    assert "linked" not in r.output


def test_a_job_that_did_not_succeed_exits_non_zero_with_its_cause(fake):
    fake.script += [_job(state="failed", items=[B], error="the RAG service is not running")]
    r = CliRunner().invoke(app, ["index", "os"])
    assert r.exit_code == 1
    assert r.output.splitlines()[-1] == "job 7 failed — the RAG service is not running"
    fake.script += [_job(state="interrupted", items=[], reason="server stopped")]
    r = CliRunner().invoke(app, ["index", "os"])
    assert r.exit_code == 1 and r.output.splitlines()[-1] == "job 7 interrupted — server stopped"


def test_ctrl_c_stops_following_and_names_the_cancel_command(fake):
    fake.script += [_job(state="running", items=[B]), KeyboardInterrupt()]
    r = CliRunner().invoke(app, ["index", "os"])
    assert r.exit_code == 130
    assert r.output.splitlines() == [
        "job 7 queued",
        "indexed  corpus/b.md  (2 pages, 5 chunks)",
        "still running — groundly jobs cancel 7",
    ]
    assert ("cancel", 7) not in fake.calls


def test_a_server_that_goes_away_mid_follow_is_named(fake):
    fake.script += [_job(state="running", items=[]), NotRunning()]
    r = CliRunner().invoke(app, ["index", "os"])
    assert r.exit_code == 1 and r.output.splitlines()[-1] == NOT_RUNNING


def test_jobs_lists_cancels_and_retries(fake):
    fake.script += [_job(8, "running", items=[B]), _job(7, "failed", items=[B, D])]
    r = CliRunner().invoke(app, ["jobs"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines() == [
        "8  import  os  running  1 indexed, 0 unchanged, 0 ignored, 0 missing, 0 failed",
        "7  index  os  failed  1 indexed, 0 unchanged, 0 ignored, 0 missing, 1 failed  — RAG down",
    ]
    r = CliRunner().invoke(app, ["jobs", "cancel", "8"])
    assert r.exit_code == 0 and r.output.splitlines() == ["job 8 cancelling"]
    fake.script += [_job(9, "succeeded", items=[B])]
    r = CliRunner().invoke(app, ["jobs", "retry", "7"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines()[0] == "job 9 queued (retry of 7)"
    assert r.output.splitlines()[-1] == "job 9 succeeded"


class LoopTransport(httpx.BaseTransport):
    """A sync transport onto an ASGI app served by an event loop on another thread."""

    def __init__(self, app, loop: asyncio.AbstractEventLoop) -> None:
        self._inner = httpx.ASGITransport(app)
        self._loop = loop

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        async def send():
            r = await self._inner.handle_async_request(request)
            return r.status_code, r.headers, await r.aread()

        status, headers, body = asyncio.run_coroutine_threadsafe(send(), self._loop).result()
        return httpx.Response(status, headers=headers, content=body)


@pytest.fixture
def inprocess(tmp_path, monkeypatch, cached_models):
    """The CLI's client against an in-process Core (stub embedder) whose lifespan and job worker
    run on a loop of their own."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(rag_app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    core = build_app(
        Settings(home=tmp_path / "home", port=8765), FixedWorker(rag_client), *no_agents()
    )
    lifespan = running(core)
    asyncio.run_coroutine_threadsafe(lifespan.__aenter__(), loop).result()
    transport = LoopTransport(core, loop)
    monkeypatch.setattr(
        cli, "Client", lambda base_url=None: Client("http://127.0.0.1:8765", transport)
    )
    monkeypatch.setattr(cli, "POLL_SECONDS", 0.05)
    try:
        yield tmp_path
    finally:
        asyncio.run_coroutine_threadsafe(lifespan.__aexit__(None, None, None), loop).result()
        loop.call_soon_threadsafe(loop.stop)
        thread.join()
        loop.close()


def test_index_follows_the_job_and_exits_with_its_outcome(inprocess):
    notes = inprocess / "notes"
    notes.mkdir()
    (notes / "faults.md").write_text("# Faults\n\nA page fault occurs on a missing page.")
    r = CliRunner().invoke(app, ["index", "demo", str(notes)])
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    assert lines[:2] == ["job 1 queued", f"linked notes → {notes.resolve()}"]
    assert lines[2].startswith("indexed  notes/faults.md  (")
    assert lines[-2:] == [
        "1 indexed, 0 unchanged, 0 ignored, 0 missing, 0 failed",
        "job 1 succeeded",
    ]
    (notes / "locked.md").write_text("secret")
    (notes / "locked.md").chmod(0)
    try:
        r = CliRunner().invoke(app, ["index", "demo"])
    finally:
        (notes / "locked.md").chmod(0o600)
    assert r.exit_code == 1, r.output
    assert r.output.splitlines()[-2:] == [
        "0 indexed, 1 unchanged, 0 ignored, 0 missing, 1 failed",
        "job 2 succeeded",
    ]
    r = CliRunner().invoke(app, ["index", "demo", "--name", "labs"])
    assert r.exit_code == 1 and "pass the folder" in r.output


def test_a_source_whose_folder_is_gone_is_reported(inprocess):
    for name in ("notes", "labs"):
        (inprocess / name).mkdir()
        (inprocess / name / "a.md").write_text(f"# {name}\n\nA page fault occurs.")
        assert CliRunner().invoke(app, ["index", "demo", str(inprocess / name)]).exit_code == 0
    shutil.rmtree(inprocess / "labs")
    r = CliRunner().invoke(app, ["index", "demo"])
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    assert (
        "source labs is unavailable — its folder is missing or now leads elsewhere; its files are kept"
        in lines
    )
    assert lines[-2:] == [
        "0 indexed, 1 unchanged, 0 ignored, 0 missing, 0 failed",
        "job 3 succeeded",
    ]
    assert not any("source notes" in line for line in lines)


def test_search_explain_prints_channel_ranks_and_fused_score(inprocess):
    notes = inprocess / "notes"
    notes.mkdir()
    (notes / "faults.md").write_text("# Faults\n\nA page fault occurs on a missing page.")
    assert CliRunner().invoke(app, ["index", "demo", str(notes)]).exit_code == 0

    plain = CliRunner().invoke(app, ["search", "demo", "page fault"])
    assert plain.exit_code == 0, plain.output
    assert "rrf " not in plain.output and "dense #" not in plain.output

    explained = CliRunner().invoke(app, ["search", "demo", "page fault", "--explain"])
    assert explained.exit_code == 0, explained.output
    assert any(
        re.search(
            r"dense #\d+\s+sparse #\d+\s+bm25 #\d+\s+rrf \d\.\d{4} \(#1\)\s+rerank \d+\.\d{2}",
            line,
        )
        for line in explained.output.splitlines()
    ), explained.output

    unreranked = CliRunner().invoke(
        app, ["search", "demo", "page fault", "--no-rerank", "--explain"]
    )
    assert unreranked.exit_code == 0, unreranked.output
    assert any(
        re.search(r"dense #\d+\s+sparse #\d+\s+bm25 #\d+\s+rrf \d\.\d{4} \(#1\)", line)
        for line in unreranked.output.splitlines()
    ), unreranked.output
    assert "rerank" not in unreranked.output


_SETTINGS = SearchSettings(
    profile="rrf",
    channels=["dense", "sparse", "bm25"],
    depth=50,
    fusion="rrf",
    rerank_pool=12,
)


class FakeSearchClient:
    calls: ClassVar[list] = []
    other_methods: ClassVar[dict[str, FusedPlace]] = {}

    def search(self, subject, query, k=8, *, explain=False, rerank=True, profile=None):
        self.calls.append((subject, query, k, explain, rerank))
        return SearchResult(
            subject=subject,
            query=query,
            hits=[
                SearchHit(
                    uri="groundly://demo/corpus/a.pdf#page=1",
                    handle="a" * 16,
                    source="corpus",
                    relative_path="a.pdf",
                    page=1,
                    heading_path="Intro",
                    text="first chunk",
                    score=0.91,
                    available=True,
                ),
                SearchHit(
                    uri="groundly://demo/corpus/b.pdf#page=2",
                    handle="b" * 16,
                    source="corpus",
                    relative_path="b.pdf",
                    page=2,
                    heading_path=None,
                    text="second chunk",
                    score=1 / 61,
                    available=True,
                ),
            ],
            explain=[
                HitExplain(
                    channels={"dense": 3, "sparse": 1, "bm25": None},
                    fused_score=0.0489,
                    fused_rank=1,
                    other_methods=self.other_methods,
                    rerank_score=0.91 if rerank else None,
                ),
                HitExplain(
                    channels={"dense": 1},
                    fused_score=1 / 61,
                    fused_rank=2,
                    other_methods=self.other_methods,
                    rerank_score=None,
                ),
            ],
            waiting=0,
            failed=0,
            settings=_SETTINGS,
        )


def test_search_explain_formats_absent_channels_and_optional_rerank(monkeypatch):
    monkeypatch.setattr(cli, "Client", FakeSearchClient)
    calls = FakeSearchClient.calls
    calls.clear()
    r = CliRunner().invoke(app, ["search", "demo", "q", "--explain"])
    assert r.exit_code == 0, r.output
    assert calls == [("demo", "q", 8, True, True)]
    lines = r.output.splitlines()
    assert "   dense #3   sparse #1   bm25 \u2014   rrf 0.0489 (#1)   rerank 0.91" in lines
    assert "   dense #1   rrf 0.0164 (#2)" in lines
    assert not any(line.startswith("   other methods") for line in lines)
    assert not any("rerank" in line for line in lines if "dense #1" in line)

    calls.clear()
    r_no = CliRunner().invoke(app, ["search", "demo", "q", "--no-rerank", "--explain"])
    assert r_no.exit_code == 0, r_no.output
    assert calls == [("demo", "q", 8, True, False)]
    assert "rerank" not in r_no.output


def test_search_without_explain_prints_what_it_always_did(monkeypatch):
    def hit(name, heading, available):
        return SearchHit(
            uri=f"groundly://demo/corpus/{name}.pdf#page=1",
            handle=name * 16,
            source="corpus",
            relative_path=f"{name}.pdf",
            page=1,
            heading_path=heading,
            text=f"chunk of {name}",
            score=0.5,
            available=available,
        )

    class FakePlainClient:
        def search(self, subject, query, k=8, *, explain=False, rerank=True, profile=None):
            return SearchResult(
                subject=subject,
                query=query,
                hits=[hit("a", "Intro", True), hit("b", None, False)],
                waiting=1,
                failed=0,
                settings=_SETTINGS,
            )

    monkeypatch.setattr(cli, "Client", FakePlainClient)
    r = CliRunner().invoke(app, ["search", "demo", "q"])
    assert r.exit_code == 0, r.output
    assert r.output == (
        "1. groundly://demo/corpus/a.pdf#page=1  (0.500)\n"
        "   Intro\n"
        "   chunk of a\n"
        "2. groundly://demo/corpus/b.pdf#page=1  (0.500)  [unavailable]\n"
        "   chunk of b\n"
        "1 file is waiting to be indexed. Their text is not in these results. "
        "Run `groundly index demo`.\n"
    )


def test_an_explained_search_prints_what_it_did(monkeypatch):
    monkeypatch.setattr(cli, "Client", FakeSearchClient)
    r = CliRunner().invoke(app, ["search", "demo", "q", "--explain"])
    assert r.exit_code == 0, r.output
    assert r.output == (
        "1. groundly://demo/corpus/a.pdf#page=1  (0.910)\n"
        "   dense #3   sparse #1   bm25 \u2014   rrf 0.0489 (#1)   rerank 0.91\n"
        "   Intro\n"
        "   first chunk\n"
        "2. groundly://demo/corpus/b.pdf#page=2  (0.016)\n"
        "   dense #1   rrf 0.0164 (#2)\n"
        "   second chunk\n"
    )


def test_an_explained_search_names_the_other_methods_of_the_reply(monkeypatch):
    monkeypatch.setattr(cli, "Client", FakeSearchClient)
    monkeypatch.setattr(
        FakeSearchClient,
        "other_methods",
        {"a": FusedPlace(score=1.74, rank=1), "b": FusedPlace(score=0.5, rank=4)},
    )
    others = "   other methods: a 1.7400 (#1)   b 0.5000 (#4)\n"
    r = CliRunner().invoke(app, ["search", "demo", "q", "--explain"])
    assert r.exit_code == 0, r.output
    assert r.output == (
        "1. groundly://demo/corpus/a.pdf#page=1  (0.910)\n"
        "   dense #3   sparse #1   bm25 \u2014   rrf 0.0489 (#1)   rerank 0.91\n"
        f"{others}"
        "   Intro\n"
        "   first chunk\n"
        "2. groundly://demo/corpus/b.pdf#page=2  (0.016)\n"
        "   dense #1   rrf 0.0164 (#2)\n"
        f"{others}"
        "   second chunk\n"
    )


def test_an_explained_search_without_hits_prints_nothing(monkeypatch):
    class Nothing:
        def search(self, subject, query, k=8, *, explain=False, rerank=True, profile=None):
            return SearchResult(
                subject=subject,
                query=query,
                hits=[],
                explain=[],
                waiting=0,
                failed=0,
                settings=_SETTINGS,
            )

    monkeypatch.setattr(cli, "Client", Nothing)
    r = CliRunner().invoke(app, ["search", "demo", "q", "--explain"])
    assert (r.exit_code, r.output) == (0, "")


def _index_one_note(folder: Path) -> None:
    notes = folder / "notes"
    notes.mkdir()
    (notes / "faults.md").write_text("# Faults\n\nA page fault occurs on a missing page.")
    assert CliRunner().invoke(app, ["index", "demo", str(notes)]).exit_code == 0


def test_a_method_registered_in_one_place_reaches_the_cli(inprocess, monkeypatch):
    monkeypatch.setitem(METHODS, "reversed", reversed_rrf)
    _index_one_note(inprocess)
    search = ["search", "demo", "page fault", "--explain", "--no-rerank"]

    chosen = CliRunner().invoke(app, [*search, "--profile", "reversed"])
    assert chosen.exit_code == 0, chosen.output
    lines = chosen.output.splitlines()
    assert "reversed 1.0000 (#1)" in lines[1]
    assert lines[2].startswith("   other methods: rrf ")

    default = CliRunner().invoke(app, search)
    assert default.exit_code == 0, default.output
    lines = default.output.splitlines()
    assert "   rrf " in lines[1]
    assert lines[2].startswith("   other methods: ") and "reversed " in lines[2]


@pytest.mark.parametrize("name", ["nope", ""])
def test_search_names_the_profiles_that_exist(inprocess, name):
    _index_one_note(inprocess)
    r = CliRunner().invoke(app, ["search", "demo", "page fault", "--profile", name])
    assert r.exit_code == 1, r.output
    assert "unknown profile \u2014 use one of: " + ", ".join(METHODS) in r.output


class FakeSubjects:
    calls: ClassVar[list] = []

    def subjects(self):
        return SubjectList(
            subjects=[
                SubjectInfo(
                    name="os",
                    title="Operating Systems",
                    materials=4,
                    indexed=True,
                    mapped=True,
                    created_at="t",
                    waiting=0,
                    failed=0,
                    sources=[
                        SourceInfo(name="corpus", available=False),
                        SourceInfo(name="labs", available=True),
                    ],
                ),
                SubjectInfo(
                    name="db",
                    title=None,
                    materials=0,
                    sources=[],
                    indexed=False,
                    mapped=False,
                    created_at="t",
                    waiting=0,
                    failed=0,
                ),
            ],
            broken=[BrokenSubject(name="ml", error="sources.toml: file: bad")],
        )

    def title(self, subject, title):
        self.calls.append(("title", subject, title))
        return SubjectInfo(
            name=subject,
            title=title,
            materials=0,
            sources=[],
            indexed=False,
            mapped=False,
            created_at="t",
            waiting=0,
            failed=0,
        )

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


def test_a_file_without_pages_prints_only_its_chunks(tmp_path, fake):
    md = FileOutcome(
        source="corpus", relative_path="n.md", status="indexed", pages=None, chunks=3, error=None
    )
    fake.script[:] = [_job(state="succeeded", items=[md])]
    r = CliRunner().invoke(app, ["index", "os", str(tmp_path)])
    assert "indexed  corpus/n.md  (3 chunks)" in r.output and "None" not in r.output


def test_title_and_remove_ask_before_deleting(monkeypatch):
    monkeypatch.setattr(cli, "Client", FakeSubjects)
    r = CliRunner().invoke(app, ["title", "os", "Operating Systems"])
    assert r.exit_code == 0 and FakeSubjects.calls[-1] == ("title", "os", "Operating Systems")
    FakeSubjects.calls.clear()
    r = CliRunner().invoke(app, ["remove", "os"], input="n\n")
    prompt = (
        "Remove os? Its index, topic map, questions, test history and copied files are deleted; "
        "linked folders are not touched. [y/N]"
    )
    help_text = " ".join(CliRunner().invoke(app, ["remove", "--help"]).output.split())
    assert "copied files" in help_text and "Linked folders are not touched" in help_text
    assert prompt in r.output and r.exit_code == 1 and FakeSubjects.calls == []
    r = CliRunner().invoke(app, ["remove", "os"], input="y\n")
    assert r.exit_code == 0 and FakeSubjects.calls == [("remove", "os")]
    r = CliRunner().invoke(app, ["remove", "os", "-y"])
    assert r.exit_code == 0 and prompt not in r.output and "removed os" in r.output


@pytest.mark.slow
def test_index_and_search_print_files_and_cited_hits(core_url, corpus):
    r = CliRunner().invoke(app, ["index", "demo", str(corpus)])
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


def test_models_unload_prints_what_happened_or_the_refusal(fake):
    fake.script += [
        Unloaded(stopped=True),
        Unloaded(stopped=False),
        cli.GroundlyError("RAG is working (job 7 is indexing os) — try again when it has finished"),
    ]
    r1 = CliRunner().invoke(app, ["models", "unload"])
    assert r1.exit_code == 0 and r1.output.splitlines() == ["RAG stopped — its memory is free"]

    r2 = CliRunner().invoke(app, ["models", "unload"])
    assert r2.exit_code == 0 and r2.output.splitlines() == ["RAG is not running"]

    r3 = CliRunner().invoke(app, ["models", "unload"])
    assert r3.exit_code == 1
    assert "RAG is working (job 7 is indexing os)" in r3.output


def test_models_prints_one_line_per_model(fake, monkeypatch):
    from groundly_contracts.api import ModelInfo, ModelList

    listing = ModelList(
        models=[
            ModelInfo(
                name="bge-m3",
                revision="5617a9f61b02762f332c7712b83e1f6e20420000",
                state="installed",
                size=1_200_000_000,
                downloaded=2_300_000_000,
                total=2_300_000_000,
            ),
            ModelInfo(
                name="bge-reranker-v2-m3",
                revision="953dc6f6f85a1234567890abcdef",
                state="downloading",
                size=0,
                downloaded=943_000_000,
                total=2_300_000_000,
            ),
            ModelInfo(
                name="docling",
                revision="8f39ad3c0b4c-fc0f2d45e221-5617a9f61b02",
                state="missing",
                size=0,
                downloaded=0,
                total=384_428_176,
            ),
        ],
        disk=1_200_000_000,
    )
    monkeypatch.setattr(fake, "models", lambda self: listing, raising=False)
    r = CliRunner().invoke(app, ["models"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines() == [
        "bge-m3              5617a9f61b02  installed    1.2 GB",
        "bge-reranker-v2-m3  953dc6f6f85a  downloading  41% of 2.3 GB",
        "docling             8f39ad3c0b4c  missing",
    ]


def test_uninstall_asks_and_minus_y_does_not(fake, monkeypatch):
    from groundly_contracts.api import ModelInfo, ModelList, Uninstalled

    installed = ModelList(
        models=[
            ModelInfo(
                name="bge-m3",
                revision="5617a9f61b02",
                state="installed",
                size=1_200_000_000,
                downloaded=2_300_000_000,
                total=2_300_000_000,
            ),
            ModelInfo(
                name="bge-reranker-v2-m3",
                revision="953dc6f6f85a",
                state="installed",
                size=1_200_000_000,
                downloaded=2_300_000_000,
                total=2_300_000_000,
            ),
            ModelInfo(
                name="docling",
                revision="8f39ad3c0b4c",
                state="installed",
                size=400_000_000,
                downloaded=400_000_000,
                total=400_000_000,
            ),
        ],
        disk=2_800_000_000,
    )
    monkeypatch.setattr(fake, "models", lambda self: installed, raising=False)

    def _uninstall(self):
        self.calls.append(("uninstall_models",))
        return Uninstalled(freed=2_800_000_000)

    monkeypatch.setattr(fake, "uninstall_models", _uninstall, raising=False)

    declined = CliRunner().invoke(app, ["models", "uninstall"], input="n\n")
    assert declined.exit_code == 1
    assert "2.8 GB" in declined.output
    assert "[y/N]" in declined.output
    assert fake.calls == []

    accepted = CliRunner().invoke(app, ["models", "uninstall"], input="y\n")
    assert accepted.exit_code == 0, accepted.output
    assert fake.calls == [("uninstall_models",)]
    assert accepted.output.splitlines()[-1] == (
        "deleted 2.8 GB — the next index or search downloads the required models again. Install an optional "
        "model again with `groundly models install <name>`"
    )

    fake.calls.clear()
    forced = CliRunner().invoke(app, ["models", "uninstall", "-y"])
    assert forced.exit_code == 0, forced.output
    assert "[y/N]" not in forced.output
    assert fake.calls == [("uninstall_models",)]
    assert forced.output.splitlines()[-1] == (
        "deleted 2.8 GB — the next index or search downloads the required models again. Install an optional "
        "model again with `groundly models install <name>`"
    )

    empty = ModelList(
        models=[
            ModelInfo(
                name="bge-m3",
                revision="5617a9f61b02",
                state="missing",
                size=0,
                downloaded=0,
                total=2_300_000_000,
            )
        ],
        disk=0,
    )
    monkeypatch.setattr(fake, "models", lambda self: empty, raising=False)
    fake.calls.clear()
    nothing = CliRunner().invoke(app, ["models", "uninstall"])
    assert nothing.exit_code == 0, nothing.output
    assert nothing.output.splitlines() == ["no models are installed"]
    assert fake.calls == []


def test_models_install_prints_progress_handles_noop_ctrl_c_and_errors(fake, monkeypatch):
    from groundly_contracts.api import ModelInfo, ModelList

    def _m(state, downloaded=0, size=0):
        return ModelList(
            models=[
                ModelInfo(
                    name="bge-m3",
                    revision="5617a9f61b02",
                    state=state,
                    size=size,
                    downloaded=downloaded,
                    total=1_000_000_000,
                )
            ],
            disk=size,
        )

    # 1. Nothing missing -> exits 0 without calling install_models
    monkeypatch.setattr(
        fake,
        "models",
        lambda self: _m("installed", downloaded=1_000_000_000, size=1_200_000_000),
        raising=False,
    )
    monkeypatch.setattr(
        fake,
        "install_models",
        lambda self, name=None: (_ for _ in ()).throw(AssertionError("should not install")),
        raising=False,
    )
    noop = CliRunner().invoke(app, ["models", "install"])
    assert noop.exit_code == 0 and noop.output.splitlines() == ["all models are installed"]

    # 2. Polls progress every 10% and state changes
    steps = [
        _m("missing"),
        _m("downloading", downloaded=50_000_000),  # 5% -> prints 5%
        _m("downloading", downloaded=80_000_000),  # 8% -> same 0..9% bucket, suppressed
        _m("downloading", downloaded=150_000_000),  # 15% -> new 10% bucket, prints
        _m("installed", downloaded=1_000_000_000, size=1_200_000_000),
    ]
    release = threading.Event()

    def _next_step(self):
        val = steps.pop(0) if len(steps) > 1 else steps[0]
        if len(steps) == 1:
            release.set()
        return val

    def _slow_install(self, name=None):
        release.wait(2)
        return steps[-1]

    monkeypatch.setattr(fake, "models", _next_step, raising=False)
    monkeypatch.setattr(fake, "install_models", _slow_install, raising=False)
    prog = CliRunner().invoke(app, ["models", "install"])
    assert prog.exit_code == 0, prog.output
    assert prog.output.splitlines() == [
        "bge-m3  5617a9f61b02  downloading  5% of 1.0 GB",
        "bge-m3  5617a9f61b02  downloading  15% of 1.0 GB",
        "bge-m3  5617a9f61b02  installed    1.2 GB",
    ]

    # 3. Ctrl-C during polling -> exit 130
    ctrl_steps = [_m("missing"), KeyboardInterrupt()]

    def _ctrl_models(self):
        item = ctrl_steps.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    hold_ctrl = threading.Event()
    monkeypatch.setattr(fake, "models", _ctrl_models, raising=False)
    monkeypatch.setattr(
        fake, "install_models", lambda self, name=None: hold_ctrl.wait(1), raising=False
    )
    interrupted = CliRunner().invoke(app, ["models", "install"])
    hold_ctrl.set()
    assert interrupted.exit_code == 130
    assert interrupted.output.splitlines() == ["still downloading — see `groundly models`"]

    # 4. Install failure -> prints error and exits 1
    monkeypatch.setattr(fake, "models", lambda self: _m("missing"), raising=False)
    monkeypatch.setattr(
        fake,
        "install_models",
        lambda self, name=None: (_ for _ in ()).throw(
            cli.GroundlyError("could not install bge-m3: no network")
        ),
        raising=False,
    )
    failed = CliRunner().invoke(app, ["models", "install"])
    assert failed.exit_code == 1
    assert "could not install bge-m3: no network" in failed.output


def test_status_formats_every_rag_state_and_job_counts(fake, monkeypatch):
    from groundly_contracts.api import CoreStatus, JobCounts, RagStatus, ServiceStatus, Status
    from groundly_contracts.runtime import StartInfo

    monkeypatch.setattr(cli, "read_start", lambda: StartInfo(1, 8765, "2.0.0"))
    monkeypatch.setattr(fake, "status", lambda self: self.script.pop(0), raising=False)
    idle = ServiceStatus(state="stopped", cause=None, memory_mb=None, children_mb=None)
    fake.script += [
        Status(
            version="2.0.0",
            core=CoreStatus(memory_mb=124),
            rag=RagStatus(state="stopped", cause=None, memory_mb=None, children_mb=None, models=[]),
            jobs=JobCounts(running=0, queued=0),
            bridge=idle,
            sandbox=idle,
        ),
        Status(
            version="2.0.0",
            core=CoreStatus(memory_mb=124),
            rag=RagStatus(
                state="stopped",
                cause="idle for 15 minutes",
                memory_mb=None,
                children_mb=None,
                models=[],
            ),
            jobs=JobCounts(running=0, queued=0),
            bridge=idle,
            sandbox=idle,
        ),
        Status(
            version="2.0.0",
            core=CoreStatus(memory_mb=124),
            rag=RagStatus(
                state="running",
                cause=None,
                memory_mb=1180,
                children_mb=812,
                models=["bge-m3"],
            ),
            jobs=JobCounts(running=1, queued=2),
            bridge=idle,
            sandbox=idle,
        ),
        Status(
            version="2.0.0",
            core=CoreStatus(memory_mb=124),
            rag=RagStatus(
                state="not_answering",
                cause=None,
                memory_mb=1180,
                children_mb=None,
                models=[],
            ),
            jobs=JobCounts(running=0, queued=0),
            bridge=idle,
            sandbox=idle,
        ),
        Status(
            version="2.0.0",
            core=CoreStatus(memory_mb=None),
            rag=RagStatus(
                state="starting",
                cause=None,
                memory_mb=None,
                children_mb=None,
                models=[],
            ),
            jobs=JobCounts(running=0, queued=1),
            bridge=idle,
            sandbox=idle,
        ),
    ]

    r1 = CliRunner().invoke(app, ["status"])
    assert r1.exit_code == 0, r1.output
    assert r1.output.splitlines() == [
        "Groundly 2.0.0 at http://127.0.0.1:8765",
        "Core    running   124 MB",
        "RAG     stopped",
        "Bridge  stopped",
        "Sandbox stopped",
        "Jobs    0 running, 0 queued",
    ]

    r2 = CliRunner().invoke(app, ["status"])
    assert r2.exit_code == 0, r2.output
    assert r2.output.splitlines() == [
        "Groundly 2.0.0 at http://127.0.0.1:8765",
        "Core    running   124 MB",
        "RAG     stopped   idle for 15 minutes",
        "Bridge  stopped",
        "Sandbox stopped",
        "Jobs    0 running, 0 queued",
    ]

    r3 = CliRunner().invoke(app, ["status"])
    assert r3.exit_code == 0, r3.output
    assert r3.output.splitlines() == [
        "Groundly 2.0.0 at http://127.0.0.1:8765",
        "Core    running   124 MB",
        "RAG     running   1180 MB, worker processes 812 MB, bge-m3 loaded",
        "Bridge  stopped",
        "Sandbox stopped",
        "Jobs    1 running, 2 queued",
    ]

    r4 = CliRunner().invoke(app, ["status"])
    assert r4.exit_code == 0, r4.output
    assert r4.output.splitlines() == [
        "Groundly 2.0.0 at http://127.0.0.1:8765",
        "Core    running   124 MB",
        "RAG     not answering — run `groundly stop`, then `groundly start`",
        "Bridge  stopped",
        "Sandbox stopped",
        "Jobs    0 running, 0 queued",
    ]

    r5 = CliRunner().invoke(app, ["status"])
    assert r5.exit_code == 0, r5.output
    assert r5.output.splitlines() == [
        "Groundly 2.0.0 at http://127.0.0.1:8765",
        "Core    running",
        "RAG     starting",
        "Bridge  stopped",
        "Sandbox stopped",
        "Jobs    0 running, 1 queued",
    ]


def test_status_reads_start_once_and_passes_url_to_client(monkeypatch):
    import groundly_client as client_mod
    from groundly_contracts.runtime import StartInfo

    reads = 0

    def _cli_read_start() -> StartInfo:
        nonlocal reads
        reads += 1
        return StartInfo(1, 8765, "2.0.0")

    payload = {
        "version": "2.0.0",
        "core": {"memory_mb": 124},
        "rag": {
            "state": "stopped",
            "cause": None,
            "memory_mb": None,
            "children_mb": None,
            "models": [],
        },
        "jobs": {"running": 0, "queued": 0},
        "bridge": {"state": "stopped", "cause": None, "memory_mb": None, "children_mb": None},
        "sandbox": {"state": "stopped", "cause": None, "memory_mb": None, "children_mb": None},
    }
    transport = httpx.MockTransport(lambda _req: httpx.Response(200, json=payload))
    monkeypatch.setattr(cli, "read_start", _cli_read_start)
    monkeypatch.setattr(
        client_mod,
        "read_start",
        lambda: (_ for _ in ()).throw(AssertionError("Client should not re-read start.json")),
    )
    monkeypatch.setattr(cli, "Client", lambda base_url=None: Client(base_url, transport=transport))

    r = CliRunner().invoke(app, ["status"])
    assert r.exit_code == 0, r.output
    assert reads == 1
    assert r.output.splitlines()[0] == "Groundly 2.0.0 at http://127.0.0.1:8765"


def test_models_install_reads_start_once_handles_initial_ctrl_c_and_skips_poll_after_error(
    fake, monkeypatch
):
    import groundly_client as client_mod
    from groundly_contracts.api import ModelInfo, ModelList
    from groundly_contracts.runtime import StartInfo

    # 1. Single read_start() shared across initial models() and background install_models()
    reads = 0

    def _client_read_start() -> StartInfo:
        nonlocal reads
        reads += 1
        return StartInfo(1, 8765, "2.0.0")

    installed_once = False

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal installed_once
        if request.url.path == "/api/models/install":
            installed_once = True
        state = "installed" if installed_once else "missing"
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "name": "bge-m3",
                        "revision": "5617a9f61b02",
                        "state": state,
                        "size": 100 if installed_once else 0,
                        "downloaded": 100 if installed_once else 0,
                        "total": 100,
                    }
                ],
                "disk": 100 if installed_once else 0,
            },
        )

    transport = httpx.MockTransport(_handler)
    monkeypatch.setattr(client_mod, "read_start", _client_read_start)
    monkeypatch.setattr(cli, "Client", lambda base_url=None: Client(base_url, transport=transport))
    monkeypatch.setattr(cli, "POLL_SECONDS", 0.01)

    ok = CliRunner().invoke(app, ["models", "install"])
    assert ok.exit_code == 0, ok.output
    assert reads == 1
    assert "installed" in ok.output

    # 2. Ctrl-C during initial client.models() exits cleanly with 130 (no traceback)
    monkeypatch.setattr(cli, "Client", fake)
    monkeypatch.setattr(
        fake,
        "models",
        lambda self: (_ for _ in ()).throw(KeyboardInterrupt()),
        raising=False,
    )
    ctrl = CliRunner().invoke(app, ["models", "install"])
    assert ctrl.exit_code == 130
    assert "Traceback" not in ctrl.output

    # 3. Install failure -> no trailing client.models() poll after POST /models/install fails
    model_calls = 0

    def _count_models(self):
        nonlocal model_calls
        model_calls += 1
        return ModelList(
            models=[
                ModelInfo(
                    name="bge-m3",
                    revision="5617a9f61b02",
                    state="missing",
                    size=0,
                    downloaded=0,
                    total=100,
                )
            ],
            disk=0,
        )

    monkeypatch.setattr(cli, "POLL_SECONDS", 0.2)
    monkeypatch.setattr(fake, "models", _count_models, raising=False)
    monkeypatch.setattr(
        fake,
        "install_models",
        lambda self, name=None: (_ for _ in ()).throw(
            cli.GroundlyError("the RAG service stopped unexpectedly (exit code 7) — try again")
        ),
        raising=False,
    )
    failed = CliRunner().invoke(app, ["models", "install"])
    assert failed.exit_code == 1
    assert "exit code 7" in failed.output
    assert model_calls == 1


def test_cache_clear_is_explicit(fake, monkeypatch):
    from groundly_contracts.api import CacheClearResult, CacheListing, CacheUsage

    deletions = []
    inspected = []

    def _cache(self, subject=None):
        inspected.append(subject)
        items = [
            CacheUsage(subject="apd", entries=2, bytes=2048),
            CacheUsage(subject="clear", entries=1, bytes=512),
        ]
        if subject is not None:
            items = [i for i in items if i.subject == subject]
        return CacheListing(items=items)

    def _clear_cache(self, *, subject=None, all_subjects=False):
        deletions.append((subject, all_subjects))
        if all_subjects:
            return CacheClearResult(
                cleared=[
                    CacheUsage(subject="apd", entries=2, bytes=2048),
                    CacheUsage(subject="clear", entries=1, bytes=512),
                ],
                failures={},
            )
        return CacheClearResult(
            cleared=[CacheUsage(subject=subject, entries=2, bytes=2048)],
            failures={},
        )

    monkeypatch.setattr(fake, "cache", _cache, raising=False)
    monkeypatch.setattr(fake, "clear_cache", _clear_cache, raising=False)

    # Inspection commands never delete anything
    r_all = CliRunner().invoke(app, ["cache"])
    assert r_all.exit_code == 0, r_all.output
    assert "apd" in r_all.output and "2" in r_all.output and "2.0 KB" in r_all.output
    assert "total" in r_all.output.lower()

    r_pos = CliRunner().invoke(app, ["cache", "apd"])
    assert r_pos.exit_code == 0, r_pos.output

    r_opt = CliRunner().invoke(app, ["cache", "--subject", "apd"])
    assert r_opt.exit_code == 0, r_opt.output

    r_lit = CliRunner().invoke(app, ["cache", "--subject", "clear"])
    assert r_lit.exit_code == 0, r_lit.output
    assert "clear" in r_lit.output and "512 B" in r_lit.output
    assert inspected == [None, "apd", "apd", "clear"]
    assert deletions == []

    # Bare `cache clear -y` and conflicting targets refuse without deleting
    r_bare = CliRunner().invoke(app, ["cache", "clear", "-y"])
    assert r_bare.exit_code != 0
    assert deletions == []

    r_conflict = CliRunner().invoke(app, ["cache", "clear", "apd", "--all", "-y"])
    assert r_conflict.exit_code != 0
    assert deletions == []

    # Declined prompt refuses without deleting
    r_declined = CliRunner().invoke(app, ["cache", "clear", "apd"], input="n\n")
    assert r_declined.exit_code != 0
    assert deletions == []

    # Confirmed prompt and -y perform the requested clear
    r_confirm = CliRunner().invoke(app, ["cache", "clear", "apd"], input="y\n")
    assert r_confirm.exit_code == 0, r_confirm.output
    r_yes = CliRunner().invoke(app, ["cache", "clear", "--all", "-y"])
    assert r_yes.exit_code == 0, r_yes.output
    assert deletions == [("apd", False), (None, True)]


def test_cache_clear_reports_failures_and_exits_nonzero(fake, monkeypatch):
    from groundly_contracts.api import CacheClearResult, CacheUsage

    monkeypatch.setattr(
        fake,
        "clear_cache",
        lambda self, *, subject=None, all_subjects=False: CacheClearResult(
            cleared=[CacheUsage(subject="apd", entries=1, bytes=500)],
            failures={"os": "permission denied"},
        ),
        raising=False,
    )
    r = CliRunner().invoke(app, ["cache", "clear", "--all", "-y"])
    assert r.exit_code == 1
    assert "apd" in r.output
    assert "os" in r.output and "permission denied" in r.output


def test_index_prints_job_cache_warnings(fake, monkeypatch):
    from groundly_contracts.api import FileOutcome, JobDetail, JobInfo

    monkeypatch.setattr(
        fake,
        "index",
        lambda self, subject, path=None, name=None, copy=False, index=None: JobInfo(
            id=1,
            kind="index",
            subject=subject,
            sources=None,
            state="queued",
            created_at="2026-01-01T00:00:00Z",
            started_at=None,
            finished_at=None,
            retry_of=None,
            error=None,
            reason=None,
        ),
        raising=False,
    )
    monkeypatch.setattr(
        fake,
        "job",
        lambda self, job_id: JobDetail(
            id=job_id,
            kind="index",
            subject="apd",
            sources=None,
            state="succeeded",
            created_at="2026-01-01T00:00:00Z",
            started_at="2026-01-01T00:00:01Z",
            finished_at="2026-01-01T00:00:02Z",
            retry_of=None,
            error=None,
            reason=None,
            items=[
                FileOutcome(
                    source="s",
                    relative_path="a.pdf",
                    status="indexed",
                    pages=1,
                    chunks=1,
                    error=None,
                )
            ],
            cache_warnings=["cache_corrupt"],
        ),
        raising=False,
    )
    r = CliRunner().invoke(app, ["index", "apd"])
    assert r.exit_code == 0, r.output
    assert "cache_corrupt" in r.output


def _run(job_id, state, flow, writes=None, isolation=None, topic_id=None, **fields):
    run = {"flow": flow, "topic_id": topic_id, "agent": "claude"}
    run |= {"gate_writes": writes, "isolation": isolation}
    return _job(job_id, state, kind="run", run=run, **fields)


def _writes(**counts):
    return {"maps": 0, "questions": 0, "rejected": 0, "reviews": 0} | counts


def test_jobs_lists_a_run_with_its_flow_and_counts(fake, monkeypatch):
    listed = [
        _run(9, "queued", "map"),
        _run(8, "running", "write", topic_id=3),
        _run(7, "succeeded", "write", _writes(questions=8, rejected=2), "held", topic_id=3),
        _run(6, "succeeded", "map", _writes(maps=1), "held"),
        _run(5, "succeeded", "grade", _writes(reviews=5), "held"),
        _run(4, "cancelled", "grade", _writes(reviews=1), "held"),
        _run(
            3,
            "failed",
            "write",
            _writes(questions=1),
            "outside_scope",
            topic_id=3,
            error="the agent left its sandbox rules",
        ),
        _run(
            2, "failed", "map", _writes(), "foreign_tool", error="the agent left its sandbox rules"
        ),
        _run(1, "interrupted", "map", reason="Core exited unexpectedly"),
        # Core keeps the violation beside a cause of its own.
        _run(11, "interrupted", "map", _writes(), "foreign_tool", reason="server stopped"),
        _run(10, "failed", "map", _writes(), "outside_scope", error="stopped after 20 minutes"),
    ]
    monkeypatch.setattr(fake, "jobs", lambda self, backups=False: JobList(jobs=listed))
    r = CliRunner().invoke(app, ["jobs"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines() == [
        "9  run  os  queued  map run",
        "8  run  os  running  write run  topic 3",
        "7  run  os  succeeded  write run  topic 3  8 questions, 2 rejected",
        "6  run  os  succeeded  map run  1 map",
        "5  run  os  succeeded  grade run  5 reviews",
        "4  run  os  cancelled  grade run  1 review",
        (
            "3  run  os  failed  write run  topic 3  1 question, 0 rejected  — the agent left its sandbox"
            " rules; the agent reached outside the run's subject or tools"
        ),
        (
            "2  run  os  failed  map run  0 maps  — the agent left its sandbox rules; the agent used a"
            " tool outside the run's list"
        ),
        "1  run  os  interrupted  map run  — Core exited unexpectedly",
        (
            "11  run  os  interrupted  map run  0 maps  — server stopped; the agent used a tool outside the"
            " run's list"
        ),
        (
            "10  run  os  failed  map run  0 maps  — stopped after 20 minutes; the agent reached outside the"
            " run's subject or tools"
        ),
    ]
    assert fake.calls == [], "a run needs no request of its own"


def test_a_working_run_that_stored_nothing_shows_no_counts(fake, monkeypatch):
    listed = [
        _run(3, "running", "write", _writes(rejected=3), topic_id=3),
        _run(2, "cancelling", "map", _writes()),
        _run(1, "running", "grade", _writes(reviews=2)),
    ]
    monkeypatch.setattr(fake, "jobs", lambda self, backups=False: JobList(jobs=listed))
    r = CliRunner().invoke(app, ["jobs"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines() == [
        "3  run  os  running  write run  topic 3",
        "2  run  os  cancelling  map run",
        "1  run  os  running  grade run  2 reviews",
    ]


def test_retrying_a_run_prints_the_refusal_and_exits_1(fake, monkeypatch):
    refusal = "job 7 is an agent run — start it again from the page"

    def refuse(self, job_id):
        raise cli.GroundlyError(refusal)

    monkeypatch.setattr(fake, "retry_job", refuse)
    r = CliRunner().invoke(app, ["jobs", "retry", "7"])
    assert r.exit_code == 1 and r.output.splitlines() == [refusal]


def test_cancelling_a_working_run_says_cancelling(fake, monkeypatch):
    monkeypatch.setattr(fake, "cancel_job", lambda self, i: _run(i, "cancelling", "map"))
    r = CliRunner().invoke(app, ["jobs", "cancel", "7"])
    assert r.exit_code == 0 and r.output.splitlines() == ["job 7 cancelling"]


def test_status_shows_the_bridge_and_the_sandbox(fake, monkeypatch):
    from groundly_contracts.api import CoreStatus, JobCounts, RagStatus, ServiceStatus, Status

    def service(state, cause=None, memory_mb=None, children_mb=None):
        return ServiceStatus(state=state, cause=cause, memory_mb=memory_mb, children_mb=children_mb)

    def status(bridge, sandbox):
        return Status(
            version="2.0.0",
            core=CoreStatus(memory_mb=124),
            rag=RagStatus(state="stopped", cause=None, memory_mb=None, children_mb=None, models=[]),
            jobs=JobCounts(running=0, queued=0),
            bridge=bridge,
            sandbox=sandbox,
        )

    none = "agent runs need macOS; there is no sandbox for this platform yet"
    monkeypatch.setattr(cli, "read_start", lambda: StartInfo(1, 8765, "2.0.0"))
    monkeypatch.setattr(fake, "status", lambda self: self.script.pop(0), raising=False)
    fake.script += [
        status(service("running", memory_mb=80), service("running", None, 40, 539)),
        status(service("stopped", "idle for 5 minutes"), service("stopped", none)),
        status(service("starting"), service("running", none, 40)),
        status(service("not_answering", memory_mb=80), service("not_answering", none)),
    ]
    restart = "not answering — run `groundly stop`, then `groundly start`"
    for bridge, sandbox in (
        ("running   80 MB", "running   40 MB, agents 539 MB"),
        ("stopped   idle for 5 minutes", f"stopped   {none}"),
        ("starting", f"running   {none}, 40 MB"),
        (restart, f"{restart} ({none})"),
    ):
        r = CliRunner().invoke(app, ["status"])
        assert r.exit_code == 0, r.output
        assert r.output.splitlines()[3:5] == [f"Bridge  {bridge}", f"Sandbox {sandbox}"]


async def test_a_real_core_names_how_each_run_ended(tmp_path, monkeypatch, cached_models):
    """What the commands print for what a served Core really answers."""
    none = "there is no sandbox here"
    monkeypatch.setattr(
        system_application,
        "platform_support",
        lambda: SandboxSupport(supported=False, cause=none),
    )
    async with run_core(tmp_path, cached_models) as rc:
        monkeypatch.setattr(cli, "Client", lambda base_url=None: Client(rc.url))
        monkeypatch.setattr(cli, "read_start", lambda: StartInfo(1, 1, "2.0.0"))

        async def run(*argv):
            # The CLI blocks, and Core serves on this loop.
            return await asyncio.to_thread(CliRunner().invoke, app, list(argv))

        async def ended(*steps):
            rc.script(*steps)
            job_id = await rc.start("map")
            await rc.finished(job_id)
            return job_id

        r = await run("status")
        assert r.output.splitlines()[3:5] == ["Bridge  stopped", f"Sandbox stopped   {none}"]

        await rc.course()
        foreign = await ended({"tool_update": "Bash"}, {"sleep": 60})
        outside = await ended({"call": "search", "arguments": {"subject": "x", "query": "q"}})
        crashed = await ended({"exit": 3})
        rc.script(stop_reason="refusal")
        refused = await rc.start("map")
        await rc.finished(refused)
        rc.script({"sleep": 60})
        (rc.agent / "seen.json").unlink()  # an earlier run's
        working = await rc.start("map")
        async with asyncio.timeout(60):
            while not rc.seen.get("prompts"):
                await asyncio.sleep(0.05)

        r = await run("remove", "demo", "-y")
        assert r.exit_code == 1 and f"demo has job {working} running" in r.output, r.output
        r = await run("jobs", "cancel", str(working))
        assert r.output.splitlines() == [f"job {working} cancelling"]
        await rc.finished(working)
        done = await ended()
        r = await run("jobs", "retry", str(done))
        assert r.exit_code == 1
        assert r.output.splitlines() == [
            f"job {done} is an agent run — start it again from the page"
        ]

        r = await run("jobs")
        lines = {int(line.split()[0]): line for line in r.output.splitlines()}
        left = "run  demo  failed  map run  0 maps  — the agent left its sandbox rules; the agent "
        assert lines[foreign] == f"{foreign}  {left}used a tool outside the run's list"
        assert lines[outside] == f"{outside}  {left}reached outside the run's subject or tools"
        failed = "run  demo  failed  map run  0 maps  — "
        assert lines[crashed] == f"{crashed}  {failed}the agent stopped unexpectedly"
        assert lines[refused] == f"{refused}  {failed}the agent refused the task"
        assert lines[working] == f"{working}  run  demo  cancelled  map run  0 maps"
        assert lines[done] == f"{done}  run  demo  succeeded  map run  0 maps"


class FakeExporter:
    calls: ClassVar[list] = []
    refusal: ClassVar[str | None] = None
    counts: ClassVar[tuple[int, int]] = (0, 0)
    citations: ClassVar[tuple[int, int]] = (0, 0)

    def __init__(self, base_url: str | None = None) -> None:
        pass

    def export_info(self, subject, parts=None):
        if self.refusal:
            raise GroundlyError(self.refusal)
        return ExportInfo(
            file_name=f"{subject}.groundly",
            subject=subject,
            parts=[
                ExportPart(name="materials", size=2_500_000, count=12),
                ExportPart(name="index", size=None, count=340),
            ],
            sentence=f"this bundle contains only the files indexed in {subject}",
            waiting=self.counts[0],
            failed=self.counts[1],
        )

    def export(self, subject, to, parts=None, replace=False, on_progress=None):
        self.calls.append((subject, to, parts, replace))
        for done in (1_000_000, 1_500_000, 1_900_000, 10_000_000):
            on_progress(done, 10_000_000)
        to.write_bytes(b"new")
        return ExportCounts(*self.citations)


@pytest.fixture
def exporter(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "Client", FakeExporter)
    monkeypatch.chdir(tmp_path)
    FakeExporter.calls.clear()
    FakeExporter.refusal = None
    FakeExporter.counts = (0, 0)
    FakeExporter.citations = (0, 0)
    return FakeExporter


def test_export_prints_what_the_bundle_holds_and_writes_it_here(exporter):
    r = CliRunner().invoke(app, ["export", "apd", "--parts", "materials"])
    assert r.exit_code == 0, r.output
    assert "this bundle contains only the files indexed in apd" in r.output
    assert re.search(r"materials\s+2\.5 MB\s+12 files", r.output)
    assert re.search(r"index\s+340 passages", r.output)
    assert exporter.calls == [("apd", Path("apd.groundly"), "materials", False)]


def test_export_says_it_is_preparing_and_then_how_much_has_arrived(exporter):
    r = CliRunner().invoke(app, ["export", "apd"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines()[-4:] == [
        "preparing the bundle",
        "received 10% of 10.0 MB",
        "received 100% of 10.0 MB",
        "wrote apd.groundly",
    ]


def test_an_existing_file_is_replaced_only_after_a_yes(exporter, tmp_path):
    target = tmp_path / "apd.groundly"
    target.write_bytes(b"old")
    r = CliRunner().invoke(app, ["export", "apd"], input="n\n")
    assert r.exit_code == 1 and target.read_bytes() == b"old" and exporter.calls == []
    r = CliRunner().invoke(app, ["export", "apd"], input="y\n")
    assert r.exit_code == 0 and target.read_bytes() == b"new"
    assert exporter.calls[-1][3] is True
    target.write_bytes(b"old")
    r = CliRunner().invoke(app, ["export", "apd", "-y"])
    assert r.exit_code == 0 and "[y/N]" not in r.output and target.read_bytes() == b"new"
    assert exporter.calls[-1][3] is True
    target.unlink()
    r = CliRunner().invoke(app, ["export", "apd", "-y"])
    assert r.exit_code == 0 and exporter.calls[-1][3] is True


def test_to_a_folder_writes_the_bundle_inside_it(exporter, tmp_path):
    folder = tmp_path / "out"
    folder.mkdir()
    r = CliRunner().invoke(app, ["export", "apd", "--to", str(folder)])
    assert r.exit_code == 0 and exporter.calls == [("apd", folder / "apd.groundly", None, False)]
    r = CliRunner().invoke(app, ["export", "apd", "--to", str(folder)], input="n\n")
    assert r.exit_code == 1 and len(exporter.calls) == 1


def test_a_refused_export_writes_nothing_and_says_why(exporter, tmp_path):
    exporter.refusal = "apd has a queued job (3)"
    r = CliRunner().invoke(app, ["export", "apd"])
    assert r.exit_code == 1 and "apd has a queued job (3)" in r.output
    assert list(tmp_path.iterdir()) == []


class FakeImporter(FakeClient):
    """What the bundle holds, and a job that follows the script."""

    found: ClassVar[dict] = {}
    refusal: ClassVar[str | None] = None

    def import_info(self, path, name=None):
        self.calls.append(("info", path, name))
        fields = {
            "subject": "apd",
            "title": "Algorithms",
            "target": name or "apd",
            "parts": ["materials", "index", "map", "questions"],
            "files": 12,
            "passages": 30,
            "topics": 4,
            "questions": 5,
            "written_at": "2026-12-01T10:00:00+00:00",
            "groundly_version": "2.0.0",
            "exists": False,
            "existing_questions": 0,
        }
        return ImportInfo(**fields | self.found)

    def import_bundle(self, path, name=None, replace=False):
        self.calls.append(("import", path, name, replace))
        if self.refusal and not replace:
            raise GroundlyError(self.refusal)
        return _job(kind="import")


@pytest.fixture
def importer(monkeypatch, fake, tmp_path):
    monkeypatch.setattr(cli, "Client", FakeImporter)
    monkeypatch.chdir(tmp_path)
    FakeImporter.found, FakeImporter.refusal = {}, None
    return FakeImporter


def test_import_prints_what_the_bundle_holds_and_follows_the_job(importer, tmp_path):
    importer.script += [_job(state="succeeded", items=[A])]
    r = CliRunner().invoke(app, ["import", "apd.groundly"])
    assert r.exit_code == 0, r.output
    path = tmp_path.resolve() / "apd.groundly"
    assert importer.calls[:2] == [("info", path, None), ("import", path, "apd", False)]
    for text in ("apd", "Algorithms", "12 files", "30 passages", "4 topics", "5 questions"):
        assert text in r.output
    assert "job 7 queued" in r.output and r.output.splitlines()[-1] == "job 7 succeeded"
    assert "groundly index" not in r.output


def test_import_shows_how_much_is_unpacked(importer):
    def at(done):
        return _job(state="running", items=[], progress={"done": done, "total": 2_000_000})

    importer.script += [_job(state="running", items=[]), at(0), at(500_000), at(500_001)]
    importer.script += [at(2_000_000), _job(state="succeeded", items=[A])]
    r = CliRunner().invoke(app, ["import", "apd.groundly"])
    assert r.exit_code == 0, r.output
    assert [line for line in r.output.splitlines() if line.startswith("unpacked")] == [
        "unpacked 0% of 2.0 MB",
        "unpacked 20% of 2.0 MB",
        "unpacked 100% of 2.0 MB",
    ]


def test_a_materials_only_import_ends_by_naming_the_index_command(importer):
    importer.found = {"parts": ["materials"]}
    importer.script += [_job(state="succeeded", items=[A])]
    r = CliRunner().invoke(app, ["import", "apd.groundly", "--as", "apd2"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines()[-1] == "run `groundly index apd2` to index its 12 files"
    assert importer.calls[1][2] == "apd2"


def test_replace_asks_first_and_minus_y_does_not(importer):
    importer.found = {"exists": True, "existing_questions": 42}
    question = (
        "replace apd? Its 42 questions, its test history and any copied files on this computer "
        "are deleted"
    )
    r = CliRunner().invoke(app, ["import", "apd.groundly", "--replace"], input="n\n")
    assert r.exit_code == 1 and question in r.output
    assert [c[0] for c in importer.calls] == ["info"]
    importer.script += [_job(kind="import", state="succeeded", items=[A])]
    r = CliRunner().invoke(app, ["import", "apd.groundly", "--replace", "-y"])
    assert r.exit_code == 0 and question not in r.output
    assert importer.calls[-2][3] is True


def test_replace_of_a_subject_that_was_not_there_is_sent_without_replace(importer, tmp_path):
    """Nothing was asked, so a subject made meanwhile must be refused."""
    importer.script += [_job(state="succeeded", items=[A])]
    r = CliRunner().invoke(app, ["import", "apd.groundly", "--replace"])
    assert r.exit_code == 0, r.output
    assert importer.calls[1] == ("import", tmp_path.resolve() / "apd.groundly", "apd", False)


def test_without_replace_an_existing_name_prints_the_refusal(importer):
    importer.found = {"exists": True}
    importer.refusal = "apd already exists — import it under another name"
    r = CliRunner().invoke(app, ["import", "apd.groundly"])
    assert r.exit_code == 1 and r.output.splitlines()[-1] == importer.refusal


HOSTILE = "bad\x1b[31m\rnews\nhere"
INERT = "bad[31m news here"


def test_text_from_the_server_is_printed_without_control_characters(importer, monkeypatch):
    def clean(result):
        assert result.output.count(INERT) >= 1, result.output
        assert "\x1b" not in result.output and "\r" not in result.output

    importer.found = {"title": HOSTILE}
    importer.script += [_job(state="failed", items=[], error=HOSTILE)]
    r = CliRunner().invoke(app, ["import", "apd.groundly"])
    clean(r)
    assert r.output.splitlines()[-1] == f"job 7 failed — {INERT}"

    monkeypatch.setattr(
        FakeImporter,
        "subjects",
        lambda self: SubjectList(
            subjects=[
                SubjectInfo(
                    name="apd",
                    title=HOSTILE,
                    materials=1,
                    sources=[],
                    indexed=True,
                    mapped=False,
                    created_at="t",
                    waiting=0,
                    failed=0,
                )
            ],
            broken=[],
        ),
    )
    clean(CliRunner().invoke(app, ["subjects"]))

    hit = SearchHit(
        uri="groundly://apd/lectures/a.pdf#page=1",
        source="lectures",
        relative_path="a.pdf",
        page=1,
        heading_path=HOSTILE,
        text=HOSTILE,
        score=1.0,
        available=True,
        handle="0" * 16,
    )
    monkeypatch.setattr(
        FakeImporter,
        "search",
        lambda self, *a, **k: SearchResult(
            subject="apd", query="q", hits=[hit], waiting=0, failed=0, settings=_SETTINGS
        ),
        raising=False,
    )
    r = CliRunner().invoke(app, ["search", "apd", "q"])
    clean(r)
    assert r.output.count(INERT) == 2

    monkeypatch.setattr(
        FakeImporter,
        "jobs",
        lambda self, backups=False: JobList(jobs=[_job(7, "failed", error=HOSTILE)]),
    )
    importer.script += [_job(7, "failed", items=[])]
    clean(CliRunner().invoke(app, ["jobs"]))


def test_no_direction_override_reaches_the_terminal():
    """Joiners are part of ordinary text and stay."""
    overrides = "".join(map(chr, [*range(0x202A, 0x202F), *range(0x2066, 0x206A)]))
    assert cli._inert(f"a{overrides}b\u200c\u200dc") == "ab\u200c\u200dc"


def test_export_to_a_folder_that_is_not_there_is_refused_before_core_is_asked(
    exporter, monkeypatch, tmp_path
):
    asked = []
    monkeypatch.setattr(exporter, "export_info", lambda *a: asked.append(a))
    r = CliRunner().invoke(app, ["export", "apd", "--to", str(tmp_path / "gone" / "x.groundly")])
    assert r.exit_code == 1 and f"no folder at {tmp_path / 'gone'}" in r.output, r.output
    assert asked == [] and exporter.calls == []


@pytest.mark.parametrize(
    ("to", "folder"),
    [("backups/", "backups"), ("backups/.", "backups"), ("gone/apd.groundly", "gone")],
)
def test_to_a_folder_that_is_not_there_is_refused(exporter, monkeypatch, tmp_path, to, folder):
    asked, export_info = [], exporter.export_info
    monkeypatch.setattr(exporter, "export_info", lambda *a: asked.append(a) or export_info(*a))
    r = CliRunner().invoke(app, ["export", "apd", "--to", to])
    assert r.exit_code == 1 and f"no folder at {folder} — check the path" in r.output, r.output
    assert asked == [] and exporter.calls == [] and list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="a mode locks no folder here")
def test_a_target_below_a_locked_folder_is_refused(exporter, tmp_path):
    locked = tmp_path / "locked"
    (locked / "in").mkdir(parents=True)
    locked.chmod(0)
    try:
        to = str(locked / "in" / "apd.groundly")
        r = CliRunner().invoke(app, ["export", "apd", "--to", to])
    finally:
        locked.chmod(0o755)
    assert r.exit_code == 1, r.output
    assert f"no folder at {locked / 'in'} — check the path" in r.output, r.output
    assert exporter.calls == []


def test_a_broken_link_at_the_target_is_asked_about(exporter, tmp_path):
    target = tmp_path / "apd.groundly"
    target.symlink_to("gone")
    r = CliRunner().invoke(app, ["export", "apd"], input="n\n")
    assert r.exit_code == 1 and "Replace apd.groundly?" in r.output, r.output
    assert exporter.calls == [] and target.is_symlink()


@pytest.mark.parametrize("verb", ["cancel", "retry"])
def test_job_help_covers_import_jobs(verb):
    help_text = " ".join(CliRunner().invoke(app, ["jobs", verb, "--help"]).output.split())
    assert "import" in help_text


@pytest.mark.parametrize(
    ("waiting", "failed", "said"),
    [
        (0, 0, None),
        (1, 0, "1 file is waiting to be indexed."),
        (12, 0, "12 files are waiting to be indexed."),
        (0, 1, "1 file failed to be indexed."),
        (0, 12, "12 files failed to be indexed."),
        (1, 1, "1 file is waiting to be indexed and 1 failed."),
        (1, 12, "1 file is waiting to be indexed and 12 failed."),
        (12, 1, "12 files are waiting to be indexed and 1 failed."),
        (12, 12, "12 files are waiting to be indexed and 12 failed."),
    ],
)
def test_the_counts_read_as_a_sentence(waiting, failed, said):
    assert cli._left_out(waiting, failed) == said


@pytest.mark.parametrize("found", [True, False])
def test_search_says_what_its_results_lack(monkeypatch, found):
    hit = SearchHit(
        uri="groundly://apd/course/a.pdf#page=1",
        text="words",
        score=1.0,
        heading_path="",
        page=1,
        handle="h",
        source="course",
        relative_path="a.pdf",
        available=True,
    )
    counts = {"waiting": 12, "failed": 1}

    class Searching:
        def search(self, subject, query, k, **_):
            hits = [hit] if found else []
            return SearchResult(
                subject=subject, query=query, hits=hits, settings=_SETTINGS, **counts
            )

    monkeypatch.setattr(cli, "Client", Searching)
    note = (
        "12 files are waiting to be indexed and 1 failed. Their text is not in these results. "
        "Run `groundly index apd`."
    )
    r = CliRunner().invoke(app, ["search", "apd", "q"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines()[-1] == note
    assert r.output.count(note) == 1 and (len(r.output.splitlines()) > 1) is found

    counts.update(waiting=0, failed=0)
    assert "groundly index" not in CliRunner().invoke(app, ["search", "apd", "q"]).output


def test_subjects_shows_waiting_and_failed(monkeypatch):
    def info(name, waiting, failed):
        return SubjectInfo(
            name=name,
            title=None,
            materials=20,
            sources=[SourceInfo(name="corpus", available=False)],
            indexed=True,
            mapped=False,
            created_at="t",
            waiting=waiting,
            failed=failed,
        )

    class Listing:
        def subjects(self):
            infos = [info("a", 12, 1), info("b", 1, 0), info("c", 0, 2)]
            return SubjectList(subjects=infos, broken=[])

    monkeypatch.setattr(cli, "Client", Listing)
    r = CliRunner().invoke(app, ["subjects"])
    assert r.exit_code == 0, r.output
    start = "20 materials  unavailable: corpus"
    assert r.stdout.splitlines() == [
        f"a  {start}  12 waiting  1 failed",
        f"b  {start}  1 waiting",
        f"c  {start}  2 failed",
    ]


@pytest.mark.parametrize("flags", [[], ["-y"]], ids=["asked", "yes"])
def test_export_says_what_the_bundle_lacks(exporter, tmp_path, flags):
    exporter.counts = (12, 1)
    (tmp_path / "apd.groundly").write_bytes(b"old")
    r = CliRunner().invoke(app, ["export", "apd", *flags], input="y\n")
    assert r.exit_code == 0, r.output
    note = (
        "12 files are waiting to be indexed and 1 failed. They are not in this bundle. "
        "Run `groundly index apd`."
    )
    assert r.output.index("12 files\n") < r.output.index(note) < r.output.index("wrote ")
    if not flags:
        assert r.output.index(note) < r.output.index("Replace ")

    exporter.counts = (0, 0)
    assert "groundly index" not in CliRunner().invoke(app, ["export", "apd", "-y"]).output


def _commands(command, path: tuple[str, ...] = ()):
    yield path
    for name, sub in getattr(command, "commands", {}).items():
        yield from _commands(sub, (*path, name))


def test_no_command_mentions_stale():
    paths = list(_commands(typer.main.get_command(app)))
    assert ("search",) in paths
    for path in paths:
        r = CliRunner().invoke(app, [*path, "--help"])
        assert r.exit_code == 0, r.output
        assert "stale" not in r.output.lower(), path
    for source in Path(cli.__file__).parent.glob("*.py"):
        assert "stale" not in source.read_text(encoding="utf-8").lower(), source.name


def test_the_help_states_both_limits():
    output = CliRunner().invoke(app, ["index", "--help"]).output
    # The help wraps inside a box: drop its borders before reading the sentences.
    help_text = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", output).replace("\u2502", " ").split())
    assert "it keeps few of the headings of notes, so a map made from them is coarser" in help_text
    assert (
        "an edit to a file marks a citation changed only when its own window was edited"
        in help_text
    )


def test_the_help_of_index_states_minerus_cost():
    output = CliRunner().invoke(app, ["index", "--help"]).output
    help_text = " ".join(re.sub(r"\x1b\[[0-9;]*m", "", output).replace("\u2502", " ").split())
    for sentence in (
        "`mineru` (experimental) reads PDFs and images with the MinerU model.",
        (
            "It missed checks that the standard index passes: one topic of 47 in one course, "
            "and two more of 80 questions than the standard index."
        ),
        "A first reading took 28 to 35 times as long as the standard one,",
        "and at its peak about 10 GB of memory, on a Mac with 16 GB.",
        (
            "Accuracy on pictures of pages, where 1.00 is perfect: "
            "English 0.93 (Docling 0.97), Romanian 0.96 (Docling 0.94)."
        ),
        "These come from clean pages and don't hold for bad scans, photos or handwriting,",
        "and MinerU's makers don't list Romanian among its languages.",
        (
            "The standard index copies the text of a digital PDF, where MinerU reads a picture "
            "of it and can get a word wrong."
        ),
        "It needs `groundly[research]`; get its model with `groundly models install mineru`.",
    ):
        assert sentence in help_text
    assert "granite" not in help_text.lower()
    assert "\\" not in help_text


def _index_info(name="by-line", title="By line", waiting=1, active=True, searchable=1, failed=1):
    return IndexInfo(
        name=name,
        title=title,
        active=active,
        searchable=searchable,
        waiting=waiting,
        failed=failed,
    )


@pytest.mark.parametrize("active, word", [(True, "active"), (False, "not active")])
def test_indexes_prints_each_index(fake, monkeypatch, active, word):
    monkeypatch.setattr(fake, "listed", [_index_info(active=active)])
    r = CliRunner().invoke(app, ["indexes", "apd"])
    assert r.exit_code == 0, r.output
    assert fake.calls == [("indexes", "apd")]
    assert r.output.splitlines() == [f"by-line  By line  {word}  1 searchable, 1 waiting, 1 failed"]


def test_indexes_subject_option_and_missing_course(fake, monkeypatch):
    monkeypatch.setattr(fake, "listed", [_index_info()])
    for name in ("use", "delete"):
        fake.calls.clear()
        r = CliRunner().invoke(app, ["indexes", "--subject", name])
        assert r.exit_code == 0, r.output
        assert fake.calls == [("indexes", name)]
        assert "by-line  By line  active" in r.output
    fake.calls.clear()
    missing = CliRunner().invoke(app, ["indexes"])
    assert missing.exit_code != 0 and fake.calls == []
    assert "course" in missing.output.lower()


def test_indexes_use_switches_and_reports_waiting_and_refusals(fake):
    fake.script += [_index_info("fixed", "Fixed-size", waiting=0, active=True)]
    ok = CliRunner().invoke(app, ["indexes", "use", "apd", "fixed"])
    assert ok.exit_code == 0, ok.output
    assert fake.calls == [("use_index", "apd", "fixed")]
    assert ok.output.splitlines() == ["Fixed-size now answers searches."]

    fake.script += [_index_info("fixed", "Fixed-size", waiting=3, active=True)]
    waiting = CliRunner().invoke(app, ["indexes", "use", "apd", "fixed"])
    assert waiting.exit_code == 0, waiting.output
    assert waiting.output.splitlines() == [
        "Fixed-size now answers searches.",
        "3 files wait. Run `groundly index apd`.",
    ]

    fake.script += [_index_info("fixed", "Fixed-size", waiting=1, active=True)]
    one = CliRunner().invoke(app, ["indexes", "use", "apd", "fixed"])
    assert one.exit_code == 0, one.output
    assert one.output.splitlines() == [
        "Fixed-size now answers searches.",
        "1 file waits. Run `groundly index apd`.",
    ]

    fake.script += [GroundlyError("the index `fixed` of apd has no file that can be searched")]
    refused = CliRunner().invoke(app, ["indexes", "use", "apd", "fixed"])
    assert refused.exit_code == 1
    assert "no file that can be searched" in refused.output


def test_indexes_delete_asks_skips_with_yes_and_refuses_unknown_or_active(fake, monkeypatch):
    std = _index_info("default", "Standard", waiting=0, active=True)
    fixed = _index_info("fixed", "Fixed-size", waiting=0, active=False)
    monkeypatch.setattr(fake, "listed", [std, fixed])
    question = (
        "Delete the fixed-size index of apd? Building it again takes a new indexing run. "
        "The map, questions and tests stay."
    )

    declined = CliRunner().invoke(app, ["indexes", "delete", "apd", "fixed"], input="n\n")
    assert declined.exit_code != 0 and question in declined.output
    assert fake.calls == [("indexes", "apd")]

    fake.calls.clear()
    fake.script += [IndexList(items=[std])]
    confirmed = CliRunner().invoke(app, ["indexes", "delete", "apd", "fixed"], input="y\n")
    assert confirmed.exit_code == 0, confirmed.output
    assert question in confirmed.output
    assert fake.calls == [("indexes", "apd"), ("delete_index", "apd", "fixed")]

    fake.calls.clear()
    fake.script += [IndexList(items=[std])]
    forced = CliRunner().invoke(app, ["indexes", "delete", "apd", "fixed", "-y"])
    assert forced.exit_code == 0, forced.output
    assert question not in forced.output
    assert fake.calls == [("delete_index", "apd", "fixed")]

    # Unknown index is refused before the question, with and without -y.
    fake.calls.clear()
    missing = CliRunner().invoke(app, ["indexes", "delete", "apd", "nope"], input="y\n")
    assert missing.exit_code == 1 and "Delete the" not in missing.output
    assert "nope" in missing.output and fake.calls == [("indexes", "apd")]

    fake.calls.clear()
    fake.script += [GroundlyError("apd has no index `nope` — it has `default`, `fixed`")]
    missing_y = CliRunner().invoke(app, ["indexes", "delete", "apd", "nope", "-y"])
    assert missing_y.exit_code == 1 and "Delete the" not in missing_y.output
    assert "apd has no index `nope`" in missing_y.output

    # Active index without -y refuses locally without sending delete_index.
    fake.calls.clear()
    active = CliRunner().invoke(app, ["indexes", "delete", "apd", "default"], input="y\n")
    assert active.exit_code == 1 and "Delete the" not in active.output
    assert active.output.splitlines() == ["Standard is active — switch to another index first"]
    assert fake.calls == [("indexes", "apd")]

    # Active index with -y sends delete_index and prints Core's refusal.
    fake.calls.clear()
    fake.script += [GroundlyError("Standard is active — switch to another index first")]
    active_y = CliRunner().invoke(app, ["indexes", "delete", "apd", "default", "-y"])
    assert active_y.exit_code == 1
    assert active_y.output.splitlines() == ["Standard is active — switch to another index first"]
    assert fake.calls == [("delete_index", "apd", "default")]


@pytest.mark.parametrize(
    "argv",
    [
        ["indexes", "passc", "delete", "apd", "fixed", "-y"],
        ["indexes", "--subject", "passc", "delete", "apd", "fixed", "-y"],
    ],
)
def test_indexes_refuses_course_before_subcommand(fake, argv):
    r = CliRunner().invoke(app, argv)
    assert r.exit_code != 0 and fake.calls == []


def test_jobs_names_non_default_index(fake, monkeypatch):
    listed = [
        _job(4, "succeeded", index="fixed"),
        _job(3, "succeeded", index="default"),
        _job(2, "succeeded", index=None),
        _job(1, "succeeded", kind="import"),
    ]
    monkeypatch.setattr(fake, "jobs", lambda self, backups=False: JobList(jobs=listed))
    fake.script += [_job(i, "succeeded", items=[B]) for i in (4, 3, 2, 1)]
    r = CliRunner().invoke(app, ["jobs"])
    assert r.exit_code == 0, r.output
    summary = "1 indexed, 0 unchanged, 0 ignored, 0 missing, 0 failed"
    assert r.output.splitlines() == [
        f"4  index  os  succeeded  fixed  {summary}",
        f"3  index  os  succeeded  {summary}",
        f"2  index  os  succeeded  {summary}",
        f"1  import  os  succeeded  {summary}",
    ]


def test_a_course_without_an_index_says_so(fake):
    r = CliRunner().invoke(app, ["indexes", "apd"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines() == ["apd has no index yet. Run `groundly index apd`."]


def test_index_passes_the_name(tmp_path, fake):
    fake.script += [_job(state="succeeded", items=[A])]
    r = CliRunner().invoke(app, ["index", "os", str(tmp_path), "--index", "by-line"])
    assert r.exit_code == 0, r.output
    assert fake.calls[0] == ("index", "os", tmp_path, None, "by-line")


def test_a_newly_ignored_file_reads_ignored(fake):
    items = [_outcome("b.md", "indexed"), _outcome("e.md", "ignored")]
    fake.script += [_job(state="succeeded", items=items)]
    r = CliRunner().invoke(app, ["index", "os"])
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    assert any(line.startswith("ignored ") and line.endswith("e.md") for line in lines)
    assert "1 indexed, 0 unchanged, 1 ignored, 0 missing, 0 failed" in lines


@pytest.mark.parametrize("state", ["cancelled", "failed"])
@pytest.mark.parametrize(
    "waiting, line",
    [
        (2, "2 files still wait in By line. Run `groundly index apd`."),
        (1, "1 file still waits in By line. Run `groundly index apd`."),
        (0, None),
    ],
)
def test_a_stopped_job_says_how_many_files_wait(fake, monkeypatch, state, waiting, line):
    monkeypatch.setattr(fake, "listed", [_index_info(waiting=waiting)])
    fake.script += [_job(state=state, subject="apd", index="by-line", items=[])]
    r = CliRunner().invoke(app, ["jobs", "retry", "7"])
    assert r.exit_code == 1, r.output
    assert ("indexes", "apd") in fake.calls
    assert [s for s in r.output.splitlines() if "still wait" in s] == ([line] if line else [])


@pytest.mark.parametrize("command", [["index", "apd", "--index", "fixed"], ["jobs", "retry", "7"]])
def test_closing_lines_for_non_active_index(fake, monkeypatch, command):
    std = _index_info("default", "Standard", waiting=3, active=True, searchable=2, failed=0)
    fixed = _index_info("fixed", "Fixed-size", waiting=0, active=False, searchable=2, failed=0)
    monkeypatch.setattr(fake, "listed", [std, fixed])
    fake.script += [_job(state="succeeded", subject="apd", index="fixed", items=[A])]
    r = CliRunner().invoke(app, command)
    assert r.exit_code == 0, r.output
    assert r.output.splitlines()[-2:] == [
        "Standard still answers searches — run `groundly indexes use apd fixed` to use Fixed-size",
        "Standard now has 3 files waiting — run `groundly index apd`",
    ]

    # One waiting file uses singular; built index with 0 searchable omits switch command.
    std_one = _index_info("default", "Standard", waiting=1, active=True, searchable=2, failed=0)
    empty = _index_info("fixed", "Fixed-size", waiting=0, active=False, searchable=0, failed=0)
    monkeypatch.setattr(fake, "listed", [std_one, empty])
    fake.script += [_job(state="succeeded", subject="apd", index="fixed", items=[])]
    r_empty = CliRunner().invoke(app, command)
    assert r_empty.exit_code == 0, r_empty.output
    assert r_empty.output.splitlines()[-2:] == [
        "Standard still answers searches.",
        "Standard now has 1 file waiting — run `groundly index apd`",
    ]

    # Active index job or no active index produces neither line.
    monkeypatch.setattr(fake, "listed", [std, fixed])
    fake.script += [_job(state="succeeded", subject="apd", index="default", items=[A])]
    r_active = CliRunner().invoke(app, command)
    assert "still answers searches" not in r_active.output and "now has" not in r_active.output

    no_active = _index_info("fixed", "Fixed-size", waiting=1, active=False, searchable=0, failed=0)
    monkeypatch.setattr(fake, "listed", [no_active])
    fake.script += [_job(state="succeeded", subject="apd", index="fixed", items=[])]
    r_none = CliRunner().invoke(app, command)
    assert "still answers searches" not in r_none.output and "now has" not in r_none.output


def test_stopped_job_for_non_active_index_names_index_and_active_waiting(fake, monkeypatch):
    std = _index_info("default", "Standard", waiting=3, active=True, searchable=2, failed=0)
    fixed = _index_info("fixed", "Fixed-size", waiting=2, active=False, searchable=1, failed=0)
    monkeypatch.setattr(fake, "listed", [std, fixed])
    fake.script += [_job(state="cancelled", subject="apd", index="fixed", items=[])]
    r = CliRunner().invoke(app, ["index", "apd", "--index", "fixed"])
    assert r.exit_code == 1, r.output
    assert r.output.splitlines()[-2:] == [
        "2 files still wait in Fixed-size. Run `groundly index apd --index fixed`.",
        "Standard now has 3 files waiting — run `groundly index apd`",
    ]

    # Unlisted job index gives no `still wait` line, still reports active waiting.
    monkeypatch.setattr(fake, "listed", [std])
    fake.script += [_job(state="failed", subject="apd", index="fixed", items=[], error="boom")]
    r_unlisted = CliRunner().invoke(app, ["index", "apd", "--index", "fixed"])
    assert r_unlisted.exit_code == 1
    assert "still wait" not in r_unlisted.output
    assert r_unlisted.output.splitlines()[-1] == (
        "Standard now has 3 files waiting — run `groundly index apd`"
    )


@pytest.mark.parametrize(
    "state, kind", [("succeeded", "index"), ("failed", "import"), ("interrupted", "index")]
)
def test_no_other_job_counts_waiting_files(fake, monkeypatch, state, kind):
    monkeypatch.setattr(fake, "listed", [_index_info(waiting=2)])
    fake.script += [_job(state=state, kind=kind, index="by-line", items=[])]
    r = CliRunner().invoke(app, ["jobs", "retry", "7"])
    assert "still wait" not in r.output
    if state != "succeeded" or kind != "index":
        assert not [c for c in fake.calls if c[0] == "indexes"]


def test_a_failed_count_of_waiting_files_is_not_shown(fake, monkeypatch):
    monkeypatch.setattr(fake, "listed", GroundlyError("Groundly isn't running"))
    fake.script += [_job(state="failed", items=[], error="boom")]
    r = CliRunner().invoke(app, ["index", "os"])
    assert r.exit_code == 1 and r.output.splitlines()[-1] == "job 7 failed \u2014 boom", r.output
    fake.script += [_job(state="succeeded", items=[A], index="fixed")]
    r_ok = CliRunner().invoke(app, ["index", "os", "--index", "fixed"])
    assert r_ok.exit_code == 0 and r_ok.output.splitlines()[-1] == "job 7 succeeded", r_ok.output


@pytest.mark.parametrize(
    ("citations", "lines"),
    [
        ((0, 0), []),
        (
            (1, 0),
            [
                "1 citation is marked as changed: this index doesn't hold its text. After an import, a question that rests only on it isn't drawn until an index holds the text again."
            ],
        ),
        (
            (3, 0),
            [
                "3 citations are marked as changed: this index doesn't hold their text. After an import, a question that rests only on such citations isn't drawn until an index holds the text again."
            ],
        ),
        (
            (0, 1),
            [
                "1 citation comes from a file this index could not read. That file isn't in the bundle, so after an import the citation reads as removed."
            ],
        ),
        (
            (0, 3),
            [
                "3 citations come from files this index could not read. Those files aren't in the bundle, so after an import the citations read as removed."
            ],
        ),
        (
            (3, 1),
            [
                "3 citations are marked as changed: this index doesn't hold their text. After an import, a question that rests only on such citations isn't drawn until an index holds the text again.",
                "1 citation comes from a file this index could not read. That file isn't in the bundle, so after an import the citation reads as removed.",
            ],
        ),
    ],
)
def test_export_says_both_counts(exporter, citations, lines):
    exporter.citations = citations
    r = CliRunner().invoke(app, ["export", "apd"])
    assert r.exit_code == 0, r.output
    said = r.output.splitlines()
    assert said[said.index("wrote apd.groundly") + 1 :] == lines


def _listing(**states):
    from groundly_contracts.api import ModelInfo, ModelList

    return ModelList(
        models=[
            ModelInfo(
                name=name,
                revision="5617a9f61b02",
                state=state,
                size=5 if state == "installed" else 0,
                downloaded=0,
                total=1_000_000_000,
            )
            for name, state in ((n.replace("_", "-"), s) for n, s in states.items())
        ],
        disk=0,
    )


def _model_client(monkeypatch, fake, listing, install=None):
    asked: list[str | None] = []

    def _install(self, name=None):
        asked.append(name)
        if install is not None:
            raise cli.GroundlyError(install)
        return listing

    monkeypatch.setattr(fake, "models", lambda self: listing, raising=False)
    monkeypatch.setattr(fake, "install_models", _install, raising=False)
    return asked


def test_install_without_a_name_leaves_an_optional_model_alone(fake, monkeypatch):
    asked = _model_client(monkeypatch, fake, _listing(bge_m3="installed", mineru="optional"))

    said = CliRunner().invoke(app, ["models", "install"])

    assert said.output.splitlines() == ["all models are installed"], said.output
    assert asked == []


@pytest.mark.parametrize("state", ["optional", "installed"])
def test_install_by_name_always_asks_core(fake, monkeypatch, state):
    asked = _model_client(monkeypatch, fake, _listing(bge_m3="installed", mineru=state))

    said = CliRunner().invoke(app, ["models", "install", "mineru"])

    assert said.exit_code == 0, said.output
    assert said.output.splitlines()[-1] == "`mineru` is installed"
    assert "bge-m3" not in said.output
    assert asked == ["mineru"]


def test_install_by_name_shows_only_that_models_progress(fake, monkeypatch):
    listings = [_listing(bge_m3="missing", mineru="optional")]
    listings.append(_listing(bge_m3="installed", mineru="installed"))
    _model_client(monkeypatch, fake, listings[0])
    monkeypatch.setattr(
        fake,
        "models",
        lambda self: listings.pop(0) if len(listings) > 1 else listings[0],
        raising=False,
    )

    said = CliRunner().invoke(app, ["models", "install", "mineru"])

    assert said.output.splitlines() == [
        "mineru  5617a9f61b02  installed    5 B",
        "`mineru` is installed",
    ], said.output


@pytest.mark.parametrize("name", ["bge-m3", "docling"])
def test_an_installed_required_model_is_still_refused_by_name(fake, monkeypatch, name):
    refusal = f"there is no optional model `{name}` — use one of: mineru"
    listing = _listing(bge_m3="installed", docling="installed")
    asked = _model_client(monkeypatch, fake, listing, install=refusal)

    said = CliRunner().invoke(app, ["models", "install", name])

    assert said.exit_code == 1
    assert refusal in said.output and "is installed" not in said.output
    assert asked == [name]


def test_an_optional_model_shows_its_download_size(fake, monkeypatch):
    _model_client(monkeypatch, fake, _listing(mineru="optional"))

    said = CliRunner().invoke(app, ["models"])

    assert said.output.splitlines() == ["mineru  5617a9f61b02  optional     1.0 GB to download"]


def test_uninstall_counts_an_optional_model_as_not_installed(fake, monkeypatch):
    _model_client(monkeypatch, fake, _listing(bge_m3="missing", mineru="optional"))

    said = CliRunner().invoke(app, ["models", "uninstall"])

    assert said.output.splitlines() == ["no models are installed"], said.output


def test_the_uninstall_question_says_an_optional_model_comes_back_by_name(fake, monkeypatch):
    _model_client(monkeypatch, fake, _listing(mineru="installed"))

    said = CliRunner().invoke(app, ["models", "uninstall"], input="n\n")

    assert (
        "The next index or search will download the required models again; "
        "an optional model has to be installed again by name."
    ) in said.output


@pytest.mark.parametrize("name", ["", "x" * 101])
def test_a_name_core_cannot_read_is_refused_without_a_traceback(monkeypatch, name):
    sent = []

    def answer(request):
        sent.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json={"models": [], "disk": 0})
        return httpx.Response(422, json={"detail": [{"msg": "bad name"}]})

    transport = httpx.MockTransport(answer)
    monkeypatch.setattr(
        cli, "Client", lambda base_url=None: Client("http://127.0.0.1:1", transport=transport)
    )
    monkeypatch.setattr(cli, "POLL_SECONDS", 0.01)

    said = CliRunner().invoke(app, ["models", "install", name])

    assert said.exit_code == 1, said.output
    assert isinstance(said.exception, SystemExit), said.exception
    assert ("POST", "/api/models/install") in sent
    assert "is installed" not in said.output
