import asyncio
import hashlib
import json
from pathlib import Path

import httpx
import pytest
from groundly_contracts.rag import (
    RagBatchSearchRequest,
    RagCitation,
    RagCitationsRequest,
    RagFile,
    RagFileOutcome,
    RagHeadingsRequest,
    RagIndexDone,
    RagIndexedFile,
    RagIndexedResponse,
    RagIndexRequest,
    RagPageRequest,
    RagPassagesRequest,
    RagSearchRequest,
    RagTransferBuildRequest,
    RagTransferExportRequest,
    RelativeFile,
)
from groundly_rag.app import create_app
from groundly_rag.embedder import HashEmbedder
from groundly_rag.embedding.embeddings import ModelDownloadError, ModelOutputError
from groundly_rag.reranker import OverlapReranker
from groundly_server.infra.rag import SEARCH_TIMEOUT, HttpRag
from groundly_server.infra.workers import (
    IndexNotBuilt,
    IndexRefused,
    RagFailed,
    RagTimedOut,
    RagUnavailable,
    UnknownProfile,
)
from groundly_server.modules.subjects import SubjectBeingIndexed
from groundly_server.modules.system import WorkerState

from tests.worker import FixedWorker


def _rag(client: httpx.AsyncClient) -> HttpRag:
    return HttpRag(FixedWorker(client))


_SETTINGS = {
    "profile": "rrf",
    "channels": ["dense", "sparse", "bm25"],
    "depth": 50,
    "fusion": "rrf",
    "rerank_pool": 12,
}


def _answering(status: int, body: dict) -> HttpRag:
    """A service that gives every request this reply."""

    def handler(request):
        return httpx.Response(status, json=body)

    return _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))


def _batch(queries, k, leave_out=()) -> RagBatchSearchRequest:
    """A batch search, with the settings every batch request has to name."""
    return RagBatchSearchRequest(
        representation="default",
        subject="s",
        queries=queries,
        k=k,
        channels=["dense", "sparse", "bm25"],
        depth=50,
        fusion="rrf",
        rerank=True,
        leave_out=list(leave_out),
    )


async def test_a_reply_that_breaks_the_contract_is_refused():
    def handler(request):
        hit = {"relative_path": "a", "page": "x"}
        return httpx.Response(200, json={"hits": [hit], "settings": _SETTINGS})

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    with pytest.raises(RagFailed, match="validation"):
        await rag.search(RagSearchRequest(representation="default", subject="s", query="q"))


async def test_the_files_to_leave_out_reach_the_service():
    received = []

    def handler(request):
        received.append(json.loads(request.content)["leave_out"])
        batch = request.url.path == "/search/batch"
        single = {"hits": [], "settings": _SETTINGS}
        return httpx.Response(200, json={"results": [[]]} if batch else single)

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    files = [RelativeFile(source="src", relative_path="a.md")]
    await rag.search(
        RagSearchRequest(representation="default", subject="s", query="q", leave_out=files)
    )
    await rag.search_batch(_batch(["q"], 1, files))
    assert received == [[{"source": "src", "relative_path": "a.md"}]] * 2


async def test_cache_clear_receipt_covers_every_target_and_allows_partial_success():
    def handler(request):
        assert request.url.path == "/cache/clear"
        return httpx.Response(
            200,
            json={
                "cleared": [{"subject": "a", "entries": 1, "bytes": 12}],
                "failures": {"a": "cache file is busy"},
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://rag"
    ) as client:
        rag = _rag(client)
        with pytest.raises(RagFailed, match="omitted a subject during cache clear"):
            await rag.clear_cache(["a", "b"])

        result = await rag.clear_cache(["a"])
        assert [(entry.subject, entry.entries) for entry in result.cleared] == [("a", 1)]
        assert result.failures == {"a": "cache file is busy"}


async def test_a_cancel_the_service_does_not_know_is_logged(caplog):
    def handler(request):
        return httpx.Response(200, json={"found": False})

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    await rag.cancel("op-00001")
    assert "op-00001" in caplog.text and "no running operation" in caplog.text


async def test_the_adapter_round_trips_against_the_rag_app(tmp_path, cached_models):
    pdf = Path(__file__).parents[1] / "fixtures/corpus/Lectures/02-memory.pdf"
    app = create_app(
        models=cached_models,
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag = _rag(
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://rag",
            headers={"Authorization": "Bearer t"},
        )
    )
    sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
    request = RagIndexRequest(
        representation="default",
        subject="s",
        operation="op-00001",
        files=[RagFile(source="src", path=str(pdf), relative_path="m.pdf", sha256=sha)],
    )
    assert await rag.indexed("s", "default") == RagIndexedResponse(title="Standard", files=[])
    outcome, done = [event async for event in rag.index(request)]
    assert isinstance(outcome, RagFileOutcome) and outcome.status == "indexed"
    assert outcome.sha256 == sha
    assert [(f.relative_path, f.sha256) for f in (await rag.indexed("s", "default")).files] == [
        ("m.pdf", sha)
    ]
    assert done == RagIndexDone(done=True, cancelled=False)
    await rag.cancel("op-00001")  # a finished operation is no longer known: not an error
    hits = (
        await rag.search(
            RagSearchRequest(representation="default", subject="s", query="page fault not resident")
        )
    ).hits
    assert (hits[0].source, hits[0].relative_path, hits[0].page) == ("src", "m.pdf", 1)
    assert await rag.health()


async def test_an_unreachable_service_is_a_named_error():
    def handler(request):
        raise httpx.ConnectError("refused")

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    with pytest.raises(RagUnavailable, match="isn't answering"):
        await rag.search(RagSearchRequest(representation="default", subject="s", query="q"))


async def test_drop_names_a_subject_being_indexed_and_validates_the_reply():
    def handler(request):
        assert request.url.path == "/subjects/demo/drop"
        if request.headers.get("x-busy"):
            return httpx.Response(409, json={"detail": "subject demo is being indexed"})
        return httpx.Response(200, json={"subject": "demo", "removed": "maybe"})

    transport = httpx.MockTransport(handler)
    busy = _rag(
        httpx.AsyncClient(transport=transport, base_url="http://rag", headers={"x-busy": "1"})
    )
    with pytest.raises(SubjectBeingIndexed, match="subject demo is being indexed"):
        await busy.drop("demo")
    rag = _rag(httpx.AsyncClient(transport=transport, base_url="http://rag"))
    with pytest.raises(RagFailed, match="validation"):
        await rag.drop("demo")


async def test_drop_removes_the_representations_in_the_rag_app(tmp_path):
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder(), reranker=OverlapReranker())
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    (tmp_path / "subjects/s/representations").mkdir(parents=True)
    await _rag(client).drop("s")
    assert not (tmp_path / "subjects/s/representations").exists()


_OUTCOME = (
    '{"source": "s", "relative_path": "a.pdf", "status": "indexed", "pages": 1, "chunks": 1,'
    ' "error": null}\n'
)


async def test_core_names_a_stream_that_ends_early():
    def handler(request):
        return httpx.Response(
            200, content=_OUTCOME, headers={"content-type": "application/x-ndjson"}
        )

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    request = RagIndexRequest(representation="default", subject="s", operation="op-00001", files=[])
    events = []
    with pytest.raises(RagFailed, match="the RAG service stopped before finishing the run"):
        async for event in rag.index(request):
            events.append(event)
    assert [type(e) for e in events] == [RagFileOutcome]


async def test_a_stream_line_that_breaks_the_contract_is_refused():
    def handler(request):
        return httpx.Response(200, content='{"done": true, "cancelled": "maybe"}\n')

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    request = RagIndexRequest(representation="default", subject="s", operation="op-00001", files=[])
    with pytest.raises(RagFailed, match="validation"):
        [event async for event in rag.index(request)]


async def test_index_names_the_cause_of_a_refused_run():
    def handler(request):
        return httpx.Response(409, json={"detail": "operation op-00001 is already running"})

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    request = RagIndexRequest(representation="default", subject="s", operation="op-00001", files=[])
    with pytest.raises(RagFailed, match="operation op-00001 is already running"):
        [event async for event in rag.index(request)]


async def test_a_line_after_the_done_line_is_refused():
    def handler(request):
        done = '{"done": true, "cancelled": false}\n'
        return httpx.Response(200, content=_OUTCOME + done + _OUTCOME)

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    request = RagIndexRequest(representation="default", subject="s", operation="op-00001", files=[])
    events = []
    with pytest.raises(RagFailed, match="the RAG service sent more after the end of the run"):
        async for event in rag.index(request):
            events.append(event)
    assert [type(e) for e in events] == [RagFileOutcome]  # done is yielded only at the end


async def test_index_signals_acceptance_once_the_headers_arrive():
    def handler(request):
        if request.headers.get("x-busy"):
            return httpx.Response(409, json={"detail": "operation op-00001 is already running"})
        return httpx.Response(200, content=_OUTCOME + '{"done": true, "cancelled": false}\n')

    transport = httpx.MockTransport(handler)
    request = RagIndexRequest(representation="default", subject="s", operation="op-00001", files=[])
    accepted = asyncio.Event()
    rag = _rag(httpx.AsyncClient(transport=transport, base_url="http://rag"))
    async for _ in rag.index(request, accepted):
        assert accepted.is_set()  # set before the first line is read
        break
    refused = asyncio.Event()
    busy = _rag(
        httpx.AsyncClient(transport=transport, base_url="http://rag", headers={"x-busy": "1"})
    )
    with pytest.raises(RagFailed):
        [event async for event in busy.index(request, refused)]
    assert not refused.is_set()


async def test_a_subject_with_no_index_is_named_so_not_as_missing(tmp_path):
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder(), reranker=OverlapReranker())
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    with pytest.raises(IndexNotBuilt, match="no usable index yet — index it with"):
        await _rag(client).search(
            RagSearchRequest(representation="default", subject="s", query="q")
        )
    with pytest.raises(IndexNotBuilt, match="no usable index yet — index it with"):
        await _rag(client).page(
            RagPageRequest(
                representation="default", subject="s", source="src", relative_path="a.pdf", page=1
            )
        )


async def test_page_validates_against_the_contract_and_round_trips(tmp_path, cached_models):
    def bad_reply(request):
        return httpx.Response(200, json={"chunks": [{"page": "one"}]})

    bad = _rag(httpx.AsyncClient(transport=httpx.MockTransport(bad_reply), base_url="http://rag"))
    with pytest.raises(RagFailed, match="validation"):
        await bad.page(
            RagPageRequest(
                representation="default", subject="s", source="src", relative_path="a.pdf", page=1
            )
        )

    pdf = Path(__file__).parents[1] / "fixtures/corpus/Lectures/02-memory.pdf"
    app = create_app(
        models=cached_models,
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag = _rag(
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://rag",
            headers={"Authorization": "Bearer t"},
        )
    )
    sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
    request = RagIndexRequest(
        representation="default",
        subject="s",
        operation="op-00002",
        files=[RagFile(source="src", path=str(pdf), relative_path="m.pdf", sha256=sha)],
    )
    [event async for event in rag.index(request)]
    res = await rag.page(
        RagPageRequest(
            representation="default", subject="s", source="src", relative_path="m.pdf", page=1
        )
    )
    assert res.chunks and all(c.page == 1 and c.sha256 == sha for c in res.chunks)


@pytest.mark.parametrize(
    ("stage", "exc", "expected_message"),
    [
        (
            "encode",
            ModelDownloadError("failed to download BAAI/bge-m3: offline"),
            "failed to download BAAI/bge-m3: offline",
        ),
        (
            "rerank",
            ModelOutputError("reranker returned non-finite score"),
            "reranker returned non-finite score",
        ),
    ],
)
async def test_http_rag_search_surfaces_model_errors_with_exact_cause(
    tmp_path, cached_models, stage, exc, expected_message
):
    class _SwitchEmbedder(HashEmbedder):
        def __init__(self) -> None:
            super().__init__()
            self.exc: Exception | None = None

        def encode(self, texts):
            if self.exc is not None:
                raise self.exc
            return super().encode(texts)

    class _SwitchReranker(OverlapReranker):
        def __init__(self) -> None:
            self.exc: Exception | None = None

        def compute_score(self, pairs):
            if self.exc is not None:
                raise self.exc
            return super().compute_score(pairs)

    note = tmp_path / "note.md"
    note.write_text("# Deadlock\n\ncircular wait")
    sha = hashlib.sha256(note.read_bytes()).hexdigest()
    emb = _SwitchEmbedder()
    rer = _SwitchReranker()
    app = create_app(models=cached_models, token="t", home=tmp_path, embedder=emb, reranker=rer)
    rag = _rag(
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app, raise_app_exceptions=False),
            base_url="http://rag",
            headers={"Authorization": "Bearer t"},
        )
    )
    request = RagIndexRequest(
        representation="default",
        subject="s",
        operation="op-00003",
        files=[RagFile(source="src", path=str(note), relative_path="note.md", sha256=sha)],
    )
    [event async for event in rag.index(request)]
    if stage == "encode":
        emb.exc = exc
    else:
        rer.exc = exc
    with pytest.raises(RagFailed) as exc_info:
        await rag.search(
            RagSearchRequest(representation="default", subject="s", query="circular wait")
        )
    assert str(exc_info.value) == expected_message


@pytest.mark.parametrize(
    ("page", "chunks"),
    [
        (2, [(3, "a")]),
        (2, [(None, "a")]),
        (None, [(2, "a"), (1, "a")]),
        (None, [(1, "a"), (2, "b")]),
    ],
)
async def test_core_refuses_inconsistent_page_replies(page, chunks):
    def handler(request):
        return httpx.Response(
            200,
            json={
                "chunks": [
                    {
                        "page": number,
                        "sha256": revision * 64,
                        "heading_path": None,
                        "text": "passage",
                        "handle": "a1" * 8,
                    }
                    for number, revision in chunks
                ]
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://rag"
    ) as client:
        with pytest.raises(RagFailed, match="page|revision"):
            await _rag(client).page(
                RagPageRequest(
                    representation="default",
                    subject="s",
                    source="src",
                    relative_path="a.pdf",
                    page=page,
                )
            )


def _explain(place: int) -> dict:
    """An explanation without a rerank score, its dense place as given."""
    channels = {"dense": place}
    return {"channels": channels, "other_methods": {}, "fused_score": 0.1, "fused_rank": 1}


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"sha256": "b" * 64}, "mixed revisions"),
        ({"score": 0.8}, "inconsistent search score"),
        ({"explain": None}, "omitted explain"),
        ({"explain": _explain(1)}, "reranking"),
        ({"explain": _explain(0)}, "validation"),
    ],
)
async def test_search_rejects_bad_evidence_without_echoing_text(change, error):
    hit = {
        "source": "src",
        "relative_path": "a.pdf",
        "page": 1,
        "heading_path": None,
        "text": "private course passage",
        "handle": "a1" * 8,
        "sha256": "a" * 64,
        "score": 0.9,
        "explain": {
            "channels": {"dense": 1},
            "fused_score": 0.1,
            "fused_rank": 1,
            "other_methods": {},
            "rerank_score": 0.9,
        },
    }

    def handler(request):
        return httpx.Response(200, json={"hits": [hit, hit | change], "settings": _SETTINGS})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://rag"
    ) as client:
        with pytest.raises(RagFailed, match=error) as exc:
            await _rag(client).search(
                RagSearchRequest(representation="default", subject="s", query="q", explain=True)
            )
        assert hit["text"] not in str(exc.value)
        with pytest.raises(RagFailed, match="more hits|validation"):
            await _rag(client).search(
                RagSearchRequest(representation="default", subject="s", query="q", k=1)
            )


async def test_drop_must_confirm_the_requested_subject():
    def handler(request):
        return httpx.Response(200, json={"subject": "other", "removed": True})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://rag"
    ) as client:
        with pytest.raises(RagFailed, match="different subject"):
            await _rag(client).drop("demo")


async def test_search_uses_search_timeout_and_reports_timeout_as_rag_failed():
    seen_timeouts: list[dict] = []

    def handler(request):
        seen_timeouts.append(request.extensions["timeout"])
        raise httpx.ReadTimeout("slow", request=request)

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    with pytest.raises(
        RagFailed,
        match=(
            f"did not answer within {SEARCH_TIMEOUT:g} s — "
            "a model may still be downloading, see `groundly models`"
        ),
    ) as info:
        await rag.search(RagSearchRequest(representation="default", subject="s", query="q"))
    assert not isinstance(info.value, RagUnavailable)
    assert seen_timeouts == [
        {
            "connect": SEARCH_TIMEOUT,
            "pool": SEARCH_TIMEOUT,
            "read": SEARCH_TIMEOUT,
            "write": SEARCH_TIMEOUT,
        }
    ]


async def test_inspection_cannot_return_two_revisions_of_the_same_file():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "title": "Standard",
                "files": [
                    {"source": "src", "relative_path": "a.pdf", "sha256": digit * 64}
                    for digit in "ab"
                ],
            },
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://rag"
    ) as client:
        with pytest.raises(RagFailed, match="duplicate"):
            await _rag(client).indexed("demo", "default")


async def test_http_rag_labels_each_use_and_holds_index_until_stream_ends():
    from contextlib import asynccontextmanager

    events_log: list[tuple[str, str]] = []

    def handler(request):
        if request.url.path == "/index":
            return httpx.Response(200, content=_OUTCOME + '{"done": true, "cancelled": false}\n')
        if request.url.path == "/indexed":
            return httpx.Response(200, json={"title": "Standard", "files": []})
        if request.url.path == "/index/op-00001/cancel":
            return httpx.Response(200, json={"found": True})
        if request.url.path == "/search":
            return httpx.Response(200, json={"hits": [], "settings": _SETTINGS})
        if request.url.path == "/page":
            return httpx.Response(200, json={"chunks": []})
        if request.url.path == "/subjects/demo/drop":
            return httpx.Response(200, json={"subject": "demo", "removed": True})
        if request.url.path == "/health":
            return httpx.Response(200, json={"working": [], "loaded": []})
        return httpx.Response(404)

    class RecordingWorker:
        def __init__(self, client: httpx.AsyncClient) -> None:
            self._client = client

        @asynccontextmanager
        async def use(self, work: str):
            events_log.append(("enter", work))
            try:
                yield self._client
            finally:
                events_log.append(("exit", work))

        async def health(self):
            events_log.append(("health", ""))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://rag"
    ) as client:
        rag = HttpRag(RecordingWorker(client))
        await rag.indexed("demo", "default")
        seen_during_stream: list[int] = []
        req = RagIndexRequest(
            representation="default", subject="demo", operation="op-00001", files=[]
        )
        async for _event in rag.index(req):
            seen_during_stream.append(len(events_log))
        await rag.cancel("op-00001")
        await rag.search(RagSearchRequest(representation="default", subject="demo", query="q"))
        await rag.page(
            RagPageRequest(
                representation="default",
                subject="demo",
                source="src",
                relative_path="a.pdf",
                page=1,
            )
        )
        await rag.drop("demo")
        assert await rag.health() is False

    assert events_log == [
        ("enter", "planning an index run"),
        ("exit", "planning an index run"),
        ("enter", "indexing demo"),
        ("exit", "indexing demo"),
        ("enter", "stopping an index run"),
        ("exit", "stopping an index run"),
        ("enter", "a search"),
        ("exit", "a search"),
        ("enter", "reading a page"),
        ("exit", "reading a page"),
        ("enter", "removing a subject"),
        ("exit", "removing a subject"),
        ("health", ""),
    ]
    assert seen_during_stream == [3, 4]


async def test_http_rag_model_routes_and_busy_uninstall():
    from groundly_server.infra.workers import WorkerBusy

    sent: list[tuple[str, str, bytes]] = []
    uninstall_working: list[str] = ["a search"]

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((request.method, request.url.path, request.content))
        if request.url.path == "/models":
            return httpx.Response(200, json={"models": [], "disk": 0})
        if request.url.path == "/models/install":
            return httpx.Response(200, json={"models": [], "disk": 0})
        if request.url.path == "/models/uninstall":
            return httpx.Response(
                200, json={"freed": 0 if uninstall_working else 42, "working": uninstall_working}
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://rag"
    ) as client:
        rag = _rag(client)
        assert (await rag.models()).disk == 0
        await rag.prepare()
        assert (await rag.install()).disk == 0
        with pytest.raises(WorkerBusy, match="a search"):
            await rag.uninstall()
        uninstall_working.clear()
        assert await rag.uninstall() == 42

    assert [(m, p) for m, p, _ in sent] == [
        ("GET", "/models"),
        ("POST", "/models/install"),
        ("POST", "/models/install"),
        ("POST", "/models/uninstall"),
        ("POST", "/models/uninstall"),
    ]
    assert sent[1][2] == b'{"purpose":"index"}'
    assert sent[2][2] == b'{"purpose":"all"}'


async def test_prune_cache_round_trips_and_validates_contract(tmp_path):
    from groundly_contracts.rag import RagIndexedFile, RelativeFile

    def bad_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"warnings": ["not_a_known_warning_code"]})

    bad_rag = _rag(
        httpx.AsyncClient(transport=httpx.MockTransport(bad_handler), base_url="http://rag")
    )
    with pytest.raises(RagFailed, match="validation"):
        await bad_rag.prune_cache("s", [], [])

    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder(), reranker=OverlapReranker())
    unauth = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://rag")
    res = await unauth.post("/cache/prune", json={"subject": "s", "current": [], "removed": []})
    assert res.status_code == 401

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    warnings = await _rag(client).prune_cache(
        "s",
        [RagIndexedFile(source="src", relative_path="a.md", sha256="a" * 64)],
        [RelativeFile(source="src", relative_path="b.md")],
    )
    assert warnings == []


async def test_the_cleanup_waits_as_long_as_it_takes():
    rag, seen = _replying(200, {"warnings": []})
    await rag.prune_cache("s", [], [])
    [(path, _sent, read)] = seen
    assert (path, read) == ("/cache/prune", None)


async def test_drop_removes_extraction_cache_as_well_as_representations(tmp_path):
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder(), reranker=OverlapReranker())
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    (tmp_path / "subjects/s/representations").mkdir(parents=True)
    cache_file = tmp_path / "subjects/s/extraction-cache/ab/cd.jsonl.zst"
    cache_file.parent.mkdir(parents=True)
    cache_file.write_bytes(b"cached")
    await _rag(client).drop("s")
    assert not (tmp_path / "subjects/s/representations").exists()
    assert not (tmp_path / "subjects/s/extraction-cache").exists()


def test_rag_file_outcome_rejects_malformed_cache_counters():
    from groundly_contracts.api import CacheStats
    from pydantic import ValidationError

    for bad in ({"hits": -1}, {"misses": "1"}, {"corrupt": True}, {"write_failures": 1.5}):
        with pytest.raises(ValidationError):
            CacheStats(**bad)
    with pytest.raises(ValidationError):
        RagFileOutcome(
            source="src",
            relative_path="a.md",
            status="indexed",
            pages=1,
            chunks=1,
            error=None,
            cache=CacheStats(hits=0),
            cache_warnings=["unknown_warning"],
        )


def _batch_hit(sha="a"):
    return {
        "source": "src",
        "relative_path": "a.pdf",
        "page": 1,
        "heading_path": None,
        "text": "private course passage",
        "handle": "a1" * 8,
        "sha256": sha * 64,
        "score": 0.9,
    }


@pytest.mark.parametrize(
    ("results", "error"),
    [
        ([[_batch_hit()]], "one result per query"),
        ([[_batch_hit(), _batch_hit()], []], "more hits"),
        ([[_batch_hit()], [_batch_hit("b")]], "mixed revisions"),
    ],
)
async def test_batch_search_rejects_bad_evidence_without_echoing_text(results, error):
    def handler(request):
        return httpx.Response(200, json={"results": results})

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    with pytest.raises(RagFailed, match=error) as exc:
        await rag.search_batch(_batch(["q", "r"], 1))
    assert "private course passage" not in str(exc.value)


async def test_batch_search_of_an_unindexed_subject_is_named():
    def handler(request):
        return httpx.Response(404, json={"detail": "subject s has no index"})

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    with pytest.raises(IndexNotBuilt, match="no usable index yet"):
        await rag.search_batch(_batch(["q"], 1))


async def test_batch_search_round_trips_against_the_rag_app(tmp_path, cached_models):
    note = tmp_path / "note.md"
    note.write_text("# Deadlock\n\ncircular wait")
    sha = hashlib.sha256(note.read_bytes()).hexdigest()
    app = create_app(
        models=cached_models,
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag = _rag(
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://rag",
            headers={"Authorization": "Bearer t"},
        )
    )
    request = RagIndexRequest(
        representation="default",
        subject="s",
        operation="op-00004",
        files=[RagFile(source="src", path=str(note), relative_path="note.md", sha256=sha)],
    )
    [event async for event in rag.index(request)]
    queries = ["circular wait", "deadlock"]
    batch = await rag.search_batch(_batch(queries, 3))
    single = [
        await rag.search(RagSearchRequest(representation="default", subject="s", query=q, k=3))
        for q in queries
    ]
    assert batch.results == [r.hits for r in single] and batch.results[0]


def _file_headings(relative_path):
    return {
        "relative_path": relative_path,
        "sha256": "a" * 64,
        "headings": [{"page": 1, "heading_path": "private heading"}],
    }


@pytest.mark.parametrize(
    ("files", "error"),
    [
        ([_file_headings("week_1/a.md"), _file_headings("week_1/a.md")], "duplicate files"),
        ([_file_headings("weekX1/b.md")], "outside"),
        ([_file_headings("week_1.md")], "outside"),
        ([{"relative_path": "week_1/a.md"}], "validation"),
    ],
)
async def test_headings_reply_that_breaks_the_request_is_refused(files, error):
    def handler(request):
        return httpx.Response(200, json={"files": files})

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    with pytest.raises(RagFailed, match=error) as exc:
        await rag.headings(
            RagHeadingsRequest(representation="default", subject="s", source="src", prefix="week_1")
        )
    assert "private heading" not in str(exc.value) and "week" not in str(exc.value)


async def test_headings_round_trip_against_the_rag_app(tmp_path, cached_models):
    note = tmp_path / "note.md"
    note.write_text("# Deadlock\n\ncircular wait")
    sha = hashlib.sha256(note.read_bytes()).hexdigest()
    app = create_app(
        models=cached_models,
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag = _rag(
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://rag",
            headers={"Authorization": "Bearer t"},
        )
    )
    request = RagHeadingsRequest(
        representation="default", subject="s", source="src", prefix="a #1 100%"
    )
    with pytest.raises(IndexNotBuilt, match="no usable index yet"):
        await rag.headings(request)
    index = RagIndexRequest(
        representation="default",
        subject="s",
        operation="op-00004",
        files=[RagFile(source="src", path=str(note), relative_path="a #1 100%/n.md", sha256=sha)],
    )
    [event async for event in rag.index(index)]
    [file] = (await rag.headings(request)).files
    assert (file.relative_path, file.sha256) == ("a #1 100%/n.md", sha)
    assert [h.heading_path for h in file.headings] == ["Deadlock"]


def _passage(handle="a" * 16, sha="a" * 64):
    return {
        "handle": handle,
        "source": "src",
        "relative_path": "n.md",
        "sha256": sha,
        "page": 1,
        "heading_path": None,
        "text": "private passage",
    }


@pytest.mark.parametrize(
    ("passages", "error"),
    [
        ([_passage("b" * 16)], "not asked for"),
        ([_passage(), _passage()], "twice"),
        ([_passage(), _passage("c" * 16, "b" * 64)], "mixed revisions"),
    ],
)
async def test_passages_reply_that_breaks_the_request_is_refused(passages, error):
    def handler(request):
        return httpx.Response(200, json={"passages": passages})

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    request = RagPassagesRequest(
        representation="default", subject="s", handles=["a" * 16, "c" * 16]
    )
    with pytest.raises(RagFailed, match=error) as exc:
        await rag.passages(request)
    assert "private passage" not in str(exc.value)


async def test_passages_round_trip_against_the_rag_app(tmp_path, cached_models):
    note = tmp_path / "note.md"
    note.write_text("# Deadlock\n\ncircular wait")
    sha = hashlib.sha256(note.read_bytes()).hexdigest()
    app = create_app(
        models=cached_models,
        token="t",
        home=tmp_path,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag = _rag(
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://rag",
            headers={"Authorization": "Bearer t"},
        )
    )
    with pytest.raises(IndexNotBuilt, match="no usable index yet"):
        await rag.passages(
            RagPassagesRequest(representation="default", subject="s", handles=["0" * 16])
        )
    index = RagIndexRequest(
        representation="default",
        subject="s",
        operation="op-00005",
        files=[RagFile(source="src", path=str(note), relative_path="n.md", sha256=sha)],
    )
    [event async for event in rag.index(index)]
    [chunk] = (
        await rag.page(
            RagPageRequest(
                representation="default", subject="s", source="src", relative_path="n.md"
            )
        )
    ).chunks
    asked = RagPassagesRequest(
        representation="default", subject="s", handles=[chunk.handle, "0" * 16]
    )
    [passage] = (await rag.passages(asked)).passages
    assert (passage.handle, passage.sha256, passage.text) == (chunk.handle, sha, chunk.text)
    assert "circular wait" in passage.text


_LISTED = [{"source": "lec", "relative_path": "a.pdf", "sha256": "a" * 64}]
_EXPORTED = {
    "passages": 2,
    "cancelled": False,
    "stale": [],
    "model": "BAAI/bge-m3",
    "revision": "r",
    "dimensions": 1024,
    "representation": "default",
    "kind": "classic-rag",
}
_BUILT = {
    "title": "Standard",
    "cancelled": False,
    "files": [{"source": "lec", "relative_path": "a.pdf", "chunks": 2}],
}
_PASSAGE = {
    "handle": "0" * 16,
    "source": "lec",
    "relative_path": "a.pdf",
    "sha256": "a" * 64,
    "page": 1,
    "heading_path": None,
    "text": "words",
}
_EXPORT = RagTransferExportRequest(
    subject="s", representation="default", folder="/h/transfers/x", files=_LISTED
)
_BUILD = RagTransferBuildRequest(
    operation="op-00001",
    home="/h/transfers/y",
    subject="s",
    representation="default",
    folder="/h/transfers/y/data",
    files=_LISTED,
    model="BAAI/bge-m3",
    revision="r",
    dimensions=1024,
    kind="classic-rag",
)


def _replying(status, body) -> tuple[HttpRag, list]:
    seen = []

    def handler(request):
        seen.append((request.url.path, request.content, request.extensions["timeout"]["read"]))
        return httpx.Response(status, json=body)

    return _rag(
        httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag")
    ), seen


@pytest.mark.parametrize(
    ("call", "request_", "path", "body", "timeout"),
    [
        ("export_passages", _EXPORT, "/transfer/export", _EXPORTED, None),
        ("build_index", _BUILD, "/transfer/build", _BUILT, None),
    ],
)
async def test_a_transfer_sends_its_request_and_validates_the_reply(
    call, request_, path, body, timeout
):
    rag, seen = _replying(200, body)
    reply = await getattr(rag, call)(request_)
    assert reply.model_dump() == body
    [(url, sent, read)] = seen
    assert (url, type(request_).model_validate_json(sent), read) == (path, request_, timeout)

    bad, _ = _replying(200, {"cancelled": "maybe"})
    with pytest.raises(RagFailed, match="validation"):
        await getattr(bad, call)(request_)

    refused, _ = _replying(409, {"detail": "the disk is full"})
    with pytest.raises(RagFailed, match="^the disk is full$"):
        await getattr(refused, call)(request_)


async def test_a_stopped_export_is_read_as_cancelled():
    body = _EXPORTED | {"passages": 0, "cancelled": True}
    rag, seen = _replying(200, body)
    reply = await rag.export_passages(_EXPORT.model_copy(update={"operation": "op-backup1"}))
    assert reply.cancelled is True
    assert json.loads(seen[0][1])["operation"] == "op-backup1"


async def test_a_refused_build_cuts_a_long_subject_name():
    name = "a" * 255
    rag, _ = _replying(409, {"detail": f"subject {name} is busy (importing)"})
    with pytest.raises(RagFailed) as refused:
        await rag.build_index(_BUILD.model_copy(update={"subject": name}))
    assert str(refused.value) == f"subject {'a' * 80}... is busy (importing)"


@pytest.mark.parametrize(
    ("call", "request_", "body"),
    [
        ("export_passages", _EXPORT, _EXPORTED | {"representation": "other"}),
        ("export_passages", _EXPORT, _EXPORTED | {"stale": [_LISTED[0] | {"sha256": "b" * 64}]}),
        ("export_passages", _EXPORT, _EXPORTED | {"stale": _LISTED}),
        ("build_index", _BUILD, _BUILT | {"files": []}),
    ],
)
async def test_a_transfer_reply_that_does_not_answer_its_request_is_refused(call, request_, body):
    rag, _ = _replying(200, body)
    with pytest.raises(RagFailed, match="the RAG service"):
        await getattr(rag, call)(request_)


async def test_a_refused_profile_is_told_apart_from_a_failed_service():
    said = "unknown profile \u2014 use one of: rrf"
    named = RagSearchRequest(representation="default", subject="s", query="q", profile="nope")
    with pytest.raises(UnknownProfile) as refused:
        await _answering(422, {"detail": said}).search(named)
    assert str(refused.value) == said

    unnamed = RagSearchRequest(representation="default", subject="s", query="q")
    with pytest.raises(RagFailed, match="unknown profile"):
        await _answering(422, {"detail": said}).search(unnamed)
    with pytest.raises(RagFailed, match="unknown profile"):
        await _answering(422, {"detail": said}).search_batch(_batch(["q"], 1))
    # A list is how a request the service could not read is answered.
    with pytest.raises(RagFailed, match="HTTP 422"):
        await _answering(422, {"detail": [{"msg": "extra"}]}).search(named)


async def test_a_reply_under_another_profile_is_refused():
    rag = _answering(200, {"hits": [], "settings": _SETTINGS})
    with pytest.raises(RagFailed, match="the RAG service used another profile than requested"):
        await rag.search(
            RagSearchRequest(representation="default", subject="s", query="q", profile="other")
        )
    named = await rag.search(
        RagSearchRequest(representation="default", subject="s", query="q", profile="rrf")
    )
    unnamed = await rag.search(RagSearchRequest(representation="default", subject="s", query="q"))
    assert named.settings.profile == unnamed.settings.profile == "rrf"


async def test_a_reply_without_its_settings_is_refused():
    with pytest.raises(RagFailed, match="validation"):
        await _answering(200, {"hits": []}).search(
            RagSearchRequest(representation="default", subject="s", query="q")
        )


_CITED = "round robin"
_CITATIONS = RagCitationsRequest(
    subject="s",
    representation="default",
    file=RagIndexedFile(source="lec", relative_path="a.pdf", sha256="a" * 64),
    citations=[
        RagCitation(text=_CITED, page=1, current=True),
        RagCitation(text="deadlock", page=None, current=False),
    ],
)
_PASSAGE = {
    "handle": "0" * 16,
    "source": "lec",
    "relative_path": "a.pdf",
    "sha256": "a" * 64,
    "page": 1,
    "heading_path": None,
    "text": f"SECRET {_CITED}",
}
_PLACE = {"page": 1, "passage": _PASSAGE}


def _off(**change):
    return {"page": 1, "passage": _PASSAGE | change}


async def test_find_citations_returns_the_places_in_order():
    moved = {"page": 7, "passage": None}

    places = await _answering(200, {"places": [_PLACE, moved]}).find_citations(_CITATIONS)
    assert [p and (p.page, p.passage and p.passage.handle) for p in places] == [
        (1, "0" * 16),
        (7, None),
    ]
    assert await _answering(200, {"places": [None, None]}).find_citations(_CITATIONS) == [
        None,
        None,
    ]


@pytest.mark.parametrize(
    "places",
    [
        pytest.param([_PLACE], id="too few"),
        pytest.param([_PLACE, None, None], id="too many"),
        pytest.param([_off(source="SECRET"), None], id="another source"),
        pytest.param([_off(relative_path="SECRET.pdf"), None], id="another path"),
        pytest.param([_off(sha256="b" * 64), None], id="another revision"),
        pytest.param([_off(page=2), None], id="passage off its place"),
        pytest.param([_off(text="SECRET"), None], id="text not held"),
        pytest.param(
            [{"page": 2, "passage": _PASSAGE | {"page": 2}}, None], id="current citation moved"
        ),
        pytest.param([{"page": 2, "passage": None}, None], id="current moved, no passage"),
        pytest.param([{"page": "SECRET", "passage": None}, None], id="not the contract"),
    ],
)
async def test_a_refused_citation_answer(places):
    with pytest.raises(RagFailed) as raised:
        await _answering(200, {"places": places}).find_citations(_CITATIONS)

    assert "SECRET" not in str(raised.value) and _CITED not in str(raised.value)


async def test_a_lookup_names_a_missing_index_and_waits_a_minute():
    with pytest.raises(IndexNotBuilt):
        await _answering(404, {"detail": "no index"}).find_citations(_CITATIONS)

    seen: list[float] = []

    def handler(request):
        seen.append(request.extensions["timeout"]["read"])
        raise httpx.ReadTimeout("slow", request=request)

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    with pytest.raises(RagFailed, match="did not answer within 60 s"):
        await rag.find_citations(_CITATIONS)
    assert seen == [60]


async def test_a_request_that_runs_out_of_time_has_its_own_type():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    rag = _rag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    for ask in (lambda: rag.find_citations(_CITATIONS), lambda: rag.indexed("demo", "default")):
        with pytest.raises(RagTimedOut, match="the RAG service did not answer within 60 s") as info:
            await ask()
        assert isinstance(info.value.__cause__, httpx.ReadTimeout)

    with pytest.raises(RagFailed) as failed:
        await _answering(500, {"detail": "broke"}).indexed("demo", "default")
    assert not isinstance(failed.value, RagTimedOut)


@pytest.mark.parametrize(
    ("state", "mute", "silent"),
    [
        ("running", True, True),
        ("running", False, False),
        ("starting", True, False),
        ("stopped", True, False),
    ],
)
async def test_only_a_running_rag_without_an_answer_is_silent(state, mute, silent):
    class Unused(FixedWorker):
        def use(self, work):
            raise AssertionError(f"use would start RAG: {work}")

    def handler(request):
        return httpx.Response(200, json={"working": [], "loaded": []})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://rag"
    ) as client:
        worker = Unused(client)
        worker.now = WorkerState(state, None, None)
        worker.mute = mute
        assert await HttpRag(worker).silent() is silent


@pytest.mark.parametrize("stopped", [True, False])
async def test_stop_now_reaches_the_worker(stopped):
    worker = FixedWorker(httpx.AsyncClient())
    worker.stopped = stopped
    assert await HttpRag(worker).stop_now() is stopped
    assert worker.stops == 1


async def test_drop_index_maps_errors_and_validates_reply():
    rag, seen = _replying(200, {"subject": "demo", "representation": "by-line"})
    await rag.drop_index("demo", "by-line")
    [(path, _body, read)] = seen
    assert (path, read) == ("/subjects/demo/representations/by-line/drop", 60)

    with pytest.raises(SubjectBeingIndexed, match="subject demo is being indexed"):
        await _answering(409, {"detail": "subject demo is being indexed"}).drop_index(
            "demo", "by-line"
        )

    with pytest.raises(RagFailed, match="^the representation path contains a symlink$"):
        await _answering(409, {"detail": "the representation path contains a symlink"}).drop_index(
            "demo", "by-line"
        )

    with pytest.raises(RagFailed, match="different index"):
        await _answering(200, {"subject": "demo", "representation": "other"}).drop_index(
            "demo", "by-line"
        )

    with pytest.raises(RagFailed, match="different index"):
        await _answering(200, {"subject": "other", "representation": "by-line"}).drop_index(
            "demo", "by-line"
        )


async def test_drop_index_rejects_invalid_names_without_sending_requests():
    rag, seen = _replying(200, {"subject": "demo", "representation": "by-line"})
    for bad in ("..", "", "a/b", "a?x=1", "a#x", "a.b", "-a", "a\n"):
        with pytest.raises(RagFailed, match="invalid name"):
            await rag.drop_index("demo", bad)
        with pytest.raises(RagFailed, match="invalid name"):
            await rag.drop_index(bad, "by-line")
    assert seen == []


async def test_find_citations_maps_409_to_index_refused_and_handles_empty_probe():
    probe = RagCitationsRequest(
        subject="s",
        representation="by-line",
        file=RagIndexedFile(source="lec", relative_path="a.pdf", sha256="a" * 64),
        citations=[],
    )
    cause = "index.db was written by a newer Groundly"
    with pytest.raises(IndexRefused, match=f"^{cause}$"):
        await _answering(409, {"detail": cause}).find_citations(probe)
    with pytest.raises(IndexNotBuilt):
        await _answering(404, {"detail": "subject s has no index"}).find_citations(probe)
    assert await _answering(200, {"places": []}).find_citations(probe) == []
