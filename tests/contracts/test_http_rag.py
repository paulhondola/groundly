from pathlib import Path

import httpx
import pytest
from groundly_contracts.rag import RagFile, RagIndexRequest, RagSearchRequest
from groundly_rag.app import create_app
from groundly_rag.embedder import HashEmbedder
from groundly_server.infra.rag import HttpRag
from groundly_server.modules.retrieval import RagUnavailable
from groundly_server.modules.subjects import SubjectBeingIndexed


async def test_a_reply_that_breaks_the_contract_is_refused():
    def handler(request):
        return httpx.Response(200, json={"hits": [{"relative_path": "a", "page": "x"}]})

    rag = HttpRag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    with pytest.raises(Exception, match="validation"):
        await rag.search(RagSearchRequest(subject="s", query="q"))


async def test_the_adapter_round_trips_against_the_rag_app(tmp_path):
    pdf = Path(__file__).parents[1] / "fixtures/corpus/Lectures/02-memory.pdf"
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder())
    rag = HttpRag(
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://rag",
            headers={"Authorization": "Bearer t"},
        )
    )
    out = await rag.index(
        RagIndexRequest(
            subject="s", files=[RagFile(source="src", path=str(pdf), relative_path="m.pdf")]
        )
    )
    assert out.files[0].status == "indexed"
    hits = (await rag.search(RagSearchRequest(subject="s", query="page fault not resident"))).hits
    assert (hits[0].source, hits[0].relative_path, hits[0].page) == ("src", "m.pdf", 1)
    assert await rag.health()


async def test_an_unreachable_service_is_a_named_error():
    def handler(request):
        raise httpx.ConnectError("refused")

    rag = HttpRag(httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag"))
    with pytest.raises(RagUnavailable, match="isn't answering"):
        await rag.search(RagSearchRequest(subject="s", query="q"))


async def test_drop_names_a_subject_being_indexed_and_validates_the_reply():
    def handler(request):
        assert request.url.path == "/subjects/demo/drop"
        if request.headers.get("x-busy"):
            return httpx.Response(409, json={"detail": "subject demo is being indexed"})
        return httpx.Response(200, json={"subject": "demo", "removed": "maybe"})

    transport = httpx.MockTransport(handler)
    busy = HttpRag(
        httpx.AsyncClient(transport=transport, base_url="http://rag", headers={"x-busy": "1"})
    )
    with pytest.raises(SubjectBeingIndexed, match="subject demo is being indexed"):
        await busy.drop("demo")
    rag = HttpRag(httpx.AsyncClient(transport=transport, base_url="http://rag"))
    with pytest.raises(Exception, match="validation"):
        await rag.drop("demo")


async def test_drop_removes_the_representations_in_the_rag_app(tmp_path):
    app = create_app(token="t", home=tmp_path, embedder=HashEmbedder())
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    (tmp_path / "subjects/s/representations").mkdir(parents=True)
    await HttpRag(client).drop("s")
    assert not (tmp_path / "subjects/s/representations").exists()
