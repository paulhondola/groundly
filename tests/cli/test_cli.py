import asyncio
import re
import shutil
import threading
from typing import ClassVar

import httpx
import pytest
from groundly_cli import app as cli
from groundly_cli.app import app
from groundly_client import Client, NotRunning
from groundly_contracts.api import (
    BrokenSubject,
    FileOutcome,
    HitExplain,
    JobDetail,
    JobInfo,
    JobList,
    Removed,
    SearchHit,
    SearchResult,
    SourceInfo,
    SubjectInfo,
    SubjectList,
    Unloaded,
)
from groundly_contracts.runtime import NOT_RUNNING, StartInfo, start_path
from groundly_contracts.sandbox import SandboxSupport
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.modules.system import application as system_application
from groundly_server.settings import Settings
from typer.testing import CliRunner

from tests.cli.conftest import free_port
from tests.conftest import running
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
        ["title", "demo", "OS"],
        ["remove", "demo", "-y"],
        ["jobs"],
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

    def index(self, subject, path=None, name=None):
        self.calls.append(("index", subject, path, name))
        return _job(linked="corpus" if path is not None else None)

    def job(self, job_id):
        self.calls.append(("job", job_id))
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step

    def subjects(self):
        return SubjectList(subjects=[], broken=[])

    def jobs(self):
        return JobList(jobs=[_job(8, "running"), _job(7, "failed", error="RAG down")])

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
    return FakeClient


def test_index_prints_each_item_once_then_the_summary_and_the_state(tmp_path, fake):
    fake.script += [
        _job(state="running", items=[A, B]),
        _job(state="succeeded", items=[A, B, C, D]),
    ]
    r = CliRunner().invoke(app, ["index", "os", str(tmp_path), "--name", "corpus"])
    assert fake.calls == [("index", "os", tmp_path, "corpus"), ("job", 7), ("job", 7)]
    assert r.exit_code == 1  # a file failed
    assert r.output.splitlines() == [
        "job 7 queued",
        f"linked corpus → {tmp_path.resolve()}",
        "indexed  corpus/b.md  (2 pages, 5 chunks)",
        "missing  corpus/c.md",
        "failed   corpus/d.md  — cannot read: denied",
        "1 indexed, 1 unchanged, 1 missing, 1 failed",
        "job 7 succeeded",
    ]
    fake.script += [_job(state="succeeded", items=[A, B])]
    r = CliRunner().invoke(app, ["index", "os", "-v"])
    assert r.exit_code == 0 and fake.calls[-2] == ("index", "os", None, None)
    assert "unchanged corpus/a.md" in r.output.splitlines()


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
        "8  os  running  1 indexed, 0 unchanged, 0 missing, 0 failed",
        "7  os  failed  1 indexed, 0 unchanged, 0 missing, 1 failed  — RAG down",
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
    assert lines[-2:] == ["1 indexed, 0 unchanged, 0 missing, 0 failed", "job 1 succeeded"]
    (notes / "locked.md").write_text("secret")
    (notes / "locked.md").chmod(0)
    try:
        r = CliRunner().invoke(app, ["index", "demo"])
    finally:
        (notes / "locked.md").chmod(0o600)
    assert r.exit_code == 1, r.output
    assert r.output.splitlines()[-2:] == [
        "0 indexed, 1 unchanged, 0 missing, 1 failed",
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
    assert lines[-2:] == ["0 indexed, 1 unchanged, 0 missing, 0 failed", "job 3 succeeded"]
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


def test_search_explain_formats_absent_channels_and_optional_rerank(monkeypatch):
    calls = []

    class FakeSearchClient:
        def search(self, subject, query, k=8, *, explain=False, rerank=True):
            calls.append((subject, query, k, explain, rerank))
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
                        stale=False,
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
                        stale=False,
                    ),
                ],
                explain=[
                    HitExplain(
                        channels={"dense": 3, "sparse": 1, "bm25": None},
                        fused_score=0.0489,
                        fused_rank=1,
                        rerank_score=0.91 if rerank else None,
                    ),
                    HitExplain(
                        channels={"dense": 1},
                        fused_score=1 / 61,
                        fused_rank=2,
                        rerank_score=None,
                    ),
                ],
            )

    monkeypatch.setattr(cli, "Client", FakeSearchClient)
    r = CliRunner().invoke(app, ["search", "demo", "q", "--explain"])
    assert r.exit_code == 0, r.output
    assert calls == [("demo", "q", 8, True, True)]
    lines = r.output.splitlines()
    assert "   dense #3   sparse #1   bm25 \u2014   rrf 0.0489 (#1)   rerank 0.91" in lines
    assert "   dense #1   rrf 0.0164 (#2)" in lines
    assert not any("rerank" in line for line in lines if "dense #1" in line)

    calls.clear()
    r_no = CliRunner().invoke(app, ["search", "demo", "q", "--no-rerank", "--explain"])
    assert r_no.exit_code == 0, r_no.output
    assert calls == [("demo", "q", 8, True, False)]
    assert "rerank" not in r_no.output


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
                    sources=[
                        SourceInfo(name="corpus", available=False),
                        SourceInfo(name="labs", available=True),
                    ],
                ),
                SubjectInfo(
                    name="db", title=None, materials=0, sources=[], indexed=False, mapped=False
                ),
            ],
            broken=[BrokenSubject(name="ml", error="sources.toml: file: bad")],
        )

    def title(self, subject, title):
        self.calls.append(("title", subject, title))
        return SubjectInfo(
            name=subject, title=title, materials=0, sources=[], indexed=False, mapped=False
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
        "Remove os? Its index, topic map, questions and test history are deleted; "
        "linked folders are not touched. [y/N]"
    )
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
        "deleted 2.8 GB — the next index or search downloads the models again"
    )

    fake.calls.clear()
    forced = CliRunner().invoke(app, ["models", "uninstall", "-y"])
    assert forced.exit_code == 0, forced.output
    assert "[y/N]" not in forced.output
    assert fake.calls == [("uninstall_models",)]
    assert forced.output.splitlines()[-1] == (
        "deleted 2.8 GB — the next index or search downloads the models again"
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
        lambda self: (_ for _ in ()).throw(AssertionError("should not install")),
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

    def _slow_install(self):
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
    monkeypatch.setattr(fake, "install_models", lambda self: hold_ctrl.wait(1), raising=False)
    interrupted = CliRunner().invoke(app, ["models", "install"])
    hold_ctrl.set()
    assert interrupted.exit_code == 130
    assert interrupted.output.splitlines() == ["still downloading — see `groundly models`"]

    # 4. Install failure -> prints error and exits 1
    monkeypatch.setattr(fake, "models", lambda self: _m("missing"), raising=False)
    monkeypatch.setattr(
        fake,
        "install_models",
        lambda self: (_ for _ in ()).throw(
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
        lambda self: (_ for _ in ()).throw(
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
        lambda self, subject, path=None, name=None: JobInfo(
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
    monkeypatch.setattr(fake, "jobs", lambda self: JobList(jobs=listed))
    r = CliRunner().invoke(app, ["jobs"])
    assert r.exit_code == 0, r.output
    assert r.output.splitlines() == [
        "9  os  queued  map run",
        "8  os  running  write run  topic 3",
        "7  os  succeeded  write run  topic 3  8 questions, 2 rejected",
        "6  os  succeeded  map run  1 map",
        "5  os  succeeded  grade run  5 reviews",
        "4  os  cancelled  grade run  1 review",
        (
            "3  os  failed  write run  topic 3  1 question, 0 rejected  — the agent left its sandbox"
            " rules; the agent reached outside the run's subject or tools"
        ),
        (
            "2  os  failed  map run  0 maps  — the agent left its sandbox rules; the agent used a"
            " tool outside the run's list"
        ),
        "1  os  interrupted  map run  — Core exited unexpectedly",
        (
            "11  os  interrupted  map run  0 maps  — server stopped; the agent used a tool outside the"
            " run's list"
        ),
        (
            "10  os  failed  map run  0 maps  — stopped after 20 minutes; the agent reached outside the"
            " run's subject or tools"
        ),
    ]
    assert fake.calls == [], "a run needs no request of its own"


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
        left = "demo  failed  map run  0 maps  — the agent left its sandbox rules; the agent "
        assert lines[foreign] == f"{foreign}  {left}used a tool outside the run's list"
        assert lines[outside] == f"{outside}  {left}reached outside the run's subject or tools"
        failed = "demo  failed  map run  0 maps  — "
        assert lines[crashed] == f"{crashed}  {failed}the agent stopped unexpectedly"
        assert lines[refused] == f"{refused}  {failed}the agent refused the task"
        assert lines[working] == f"{working}  demo  cancelled  map run  0 maps"
        assert lines[done] == f"{done}  demo  succeeded  map run  0 maps"
