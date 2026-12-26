"""Both gates' searches on one fixed index, against the answers recorded before the gates named
their own search settings. The index is built so that each channel orders its passages
differently, without ties: a gate that lost a channel or searched at another depth or pool would
answer otherwise. gate_answers.json is what the earlier code answered, and is never written
again."""

import json
import math
import sys
from pathlib import Path

import httpx
import pytest
from groundly_rag.app import create_app
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.index_store import IndexStore, passage_handle
from groundly_rag.pins import EMBEDDING_DIM
from groundly_rag.reranker import OverlapReranker

STUB = [sys.executable, str(Path(__file__).parent / "stub_worker.py")]
ANSWERS = Path(__file__).parent / "gate_answers.json"
GATES = {"topic": {"k": 12, "rerank": True}, "question": {"k": 20, "rerank": False}}
N = 80
SHA = "a" * 64
WORDS = (("quartz", 2), ("amber", 3), ("topaz", 7))
QUERIES = {  # text -> dense vector's angle, sparse weights
    "zephyr quartz amber topaz": (0.0, {1: 1.0}),
    "zephyr amber": (0.2537, {2: 1.0}),
    "quartz topaz": (0.6171, {1: 0.4, 2: 0.7}),
}


def _axis(angle):
    return [math.cos(angle), math.sin(angle), *[0.0] * (EMBEDDING_DIM - 2)]


def _text(i):
    words = ["zephyr", *(w for w, n in WORDS if i % n == 0)]
    return " ".join(words + ["pad"] * (i * 29 % N * 4))


def _encoded(i):
    return _axis((i * 37 % N) * 0.01), {1: (N - i * 53 % N) / N, 2: (i * 31 % N + 1) / N}


class _QueryEmbedder:
    def encode(self, texts):
        return [(_axis(angle), weights) for angle, weights in (QUERIES[t] for t in texts)]


def fixed_rag(tmp_path):
    """A RAG client on course `s`: N files of one passage each."""
    store = IndexStore(tmp_path / "subjects" / "s" / "representations" / "default" / "index.db")
    for i in range(N):
        chunk = ChunkData(_text(i), None, 1, 5)
        store.replace_file("lec", f"{i:02}.md", SHA, [chunk], [_encoded(i)])
    store.conn.close()
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=_QueryEmbedder(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
    )
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )


async def _answers(rag, gate, **extra):
    """[[handle, score], ...] per query, for the request the gate sends."""
    body = {"subject": "s", "queries": list(QUERIES), **GATES[gate], **extra}
    r = await rag.post("/search/batch", json=body)
    assert r.status_code == 200, r.text
    return [[[h["handle"], h["score"]] for h in hits] for hits in r.json()["results"]]


@pytest.mark.parametrize("gate", GATES)
async def test_a_gate_gets_the_recorded_answers(tmp_path, gate):
    recorded = json.loads(ANSWERS.read_text())[gate]
    assert await _answers(fixed_rag(tmp_path), gate) == recorded


@pytest.mark.parametrize("gate", GATES)
async def test_a_gate_search_leaves_out_the_files_it_names(tmp_path, gate):
    rag = fixed_rag(tmp_path)
    files = {
        passage_handle("lec", f"{i:02}.md", SHA, 0, 1, _text(i)): f"{i:02}.md" for i in range(N)
    }
    recorded = json.loads(ANSWERS.read_text())[gate]
    best = {files[handle] for handle, _ in recorded[0]}
    assert {files[handle] for handle, _ in (await _answers(rag, gate))[0]} == best
    leave_out = [{"source": "lec", "relative_path": path} for path in sorted(best)]
    for hits in await _answers(rag, gate, leave_out=leave_out):
        assert len(hits) == GATES[gate]["k"]
        assert not best & {files[handle] for handle, _ in hits}
