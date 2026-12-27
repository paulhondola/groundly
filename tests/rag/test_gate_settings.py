"""Both gates' searches on one fixed index, against the answers recorded before the gates named
their own search settings. The index is built so that each channel orders its passages
differently, without ties: a gate that lost a channel or searched at another depth or pool would
answer otherwise. gate_answers.json is what the earlier code answered, and is never written
again."""

import json
import math
import sys
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from groundly_rag import profiles
from groundly_rag.app import create_app
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.fusion import METHODS
from groundly_rag.index_store import IndexStore, passage_handle
from groundly_rag.pins import EMBEDDING_DIM
from groundly_rag.profiles import Profile
from groundly_rag.reranker import OverlapReranker
from groundly_server.modules.grounding.domain import (
    CHANNELS,
    DEPTH,
    FUSION,
    POOL,
    QUESTION_CHANNELS,
    QUESTION_DEPTH,
    QUESTION_FUSION,
    QUESTION_POOL,
)

from tests.rag.test_retrieval import _BROKEN, _broken_store, _sound, reversed_rrf

STUB = [sys.executable, str(Path(__file__).parent / "stub_worker.py")]
ANSWERS = Path(__file__).parent / "gate_answers.json"
GATES = {
    "topic": {
        "channels": list(CHANNELS),
        "depth": DEPTH,
        "fusion": FUSION,
        "k": POOL,
        "rerank": True,
    },
    "question": {
        "channels": list(QUESTION_CHANNELS),
        "depth": QUESTION_DEPTH,
        "fusion": QUESTION_FUSION,
        "k": QUESTION_POOL,
        "rerank": False,
    },
}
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
    body = {
        "subject": "s",
        "representation": "default",
        "queries": list(QUERIES),
        **GATES[gate],
        **extra,
    }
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


@pytest.mark.parametrize(
    "change", [{"channels": ["bm25"]}, {"depth": 5}], ids=["channels", "depth"]
)
@pytest.mark.parametrize("gate", GATES)
async def test_each_setting_of_a_gate_request_counts(tmp_path, gate, change):
    recorded = json.loads(ANSWERS.read_text())[gate]
    assert await _answers(fixed_rag(tmp_path), gate, **change) != recorded


@pytest.mark.parametrize("gate", GATES)
async def test_the_order_of_the_channels_in_a_request_changes_nothing(tmp_path, gate):
    recorded = json.loads(ANSWERS.read_text())[gate]
    channels = GATES[gate]["channels"][::-1]
    assert await _answers(fixed_rag(tmp_path), gate, channels=channels) == recorded


@pytest.mark.parametrize(
    "change", [{"channels": ["dense", "nope"]}, {"fusion": "nope"}], ids=["channel", "method"]
)
async def test_an_unknown_channel_or_method_is_refused(tmp_path, change):
    body = {
        "subject": "s",
        "representation": "default",
        "queries": list(QUERIES),
        **GATES["topic"],
        **change,
    }
    r = await fixed_rag(tmp_path).post("/search/batch", json=body)
    # A string, unlike the list pydantic answers with for a field it refuses.
    assert r.status_code == 422 and isinstance(r.json()["detail"], str), r.text


async def test_a_method_in_the_table_is_accepted_and_used(tmp_path, monkeypatch):
    monkeypatch.setitem(METHODS, "reversed", reversed_rrf)
    recorded = json.loads(ANSWERS.read_text())["question"]
    assert await _answers(fixed_rag(tmp_path), "question", fusion="reversed") != recorded


# A default with another value of everything a profile holds.
_OTHER = Profile("test", ("bm25",), 5, "reversed", 30)


def _default_to(monkeypatch, profile):
    find = profiles.find
    monkeypatch.setitem(METHODS, "reversed", reversed_rrf)
    monkeypatch.setattr(profiles, "find", lambda name: profile if name is None else find(name))


@pytest.mark.parametrize("gate", GATES)
async def test_a_gate_ignores_the_default_profile(tmp_path, monkeypatch, gate):
    _default_to(monkeypatch, _OTHER)
    recorded = json.loads(ANSWERS.read_text())[gate]
    assert await _answers(fixed_rag(tmp_path), gate) == recorded


@pytest.mark.parametrize(
    ("value", "options"),
    [
        ("channels", {"k": 20, "rerank": False}),
        ("depth", {"k": 20, "rerank": False}),
        ("fusion", {"k": 20, "rerank": False}),
        ("pool", {"k": 12, "rerank": True}),
    ],
)
async def test_each_value_of_that_default_changes_an_ordinary_search(
    tmp_path, monkeypatch, value, options
):
    rag = fixed_rag(tmp_path)

    async def ordinary():
        found = []
        for query in QUERIES:
            r = await rag.post(
                "/search",
                json={"subject": "s", "representation": "default", "query": query, **options},
            )
            assert r.status_code == 200, r.text
            found.append([hit["handle"] for hit in r.json()["hits"]])
        return found

    before = await ordinary()
    _default_to(monkeypatch, replace(profiles.find(None), **{value: getattr(_OTHER, value)}))
    assert await ordinary() != before


class _BothTokens:
    """A query that weighs both tokens of the overflowing passage."""

    def encode(self, texts):
        return [(_axis(0.0), {1: 1.0, 2: 1.0}) for _ in texts]


@pytest.mark.parametrize("broken", _BROKEN)
async def test_broken_passages_leave_every_search_answering(tmp_path, broken):
    channel, encoded = _BROKEN[broken]
    path = tmp_path / "subjects" / "s" / "representations" / "default" / "index.db"
    _broken_store(path, [encoded, *map(_sound, range(1, 10))]).close()
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=_BothTokens(),
        reranker=OverlapReranker(),
        extractor_argv=STUB,
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as rag:
        for name in METHODS:
            body = {
                "subject": "s",
                "representation": "default",
                "query": "zephyr",
                "k": 10,
                "explain": True,
                "profile": name,
            }
            r = await rag.post("/search", json=body)
            assert r.status_code == 200, r.text
            places = {
                h["relative_path"]: h["explain"]["channels"][channel.name] for h in r.json()["hits"]
            }
            assert len(places) == 10 and places.pop("00.md") is None
            assert sorted(places.values()) == list(range(1, 10))
        for gate in GATES.values():
            body = {"subject": "s", "representation": "default", "queries": ["zephyr"], **gate}
            r = await rag.post("/search/batch", json=body)
            assert r.status_code == 200 and r.json()["results"][0], r.text


async def test_an_ordinary_search_under_score_sum_orders_differently(tmp_path):
    rag = fixed_rag(tmp_path)
    for query in QUERIES:
        found = {}
        for name in ("rrf", "score-sum"):
            body = {
                "subject": "s",
                "representation": "default",
                "query": query,
                "k": 20,
                "rerank": False,
                "profile": name,
            }
            r = await rag.post("/search", json=body)
            assert r.status_code == 200, r.text
            found[name] = [hit["handle"] for hit in r.json()["hits"]]
        assert found["score-sum"] != found["rrf"]


async def test_the_refusal_names_both_methods(tmp_path):
    body = {"subject": "s", "representation": "default", "query": "zephyr", "profile": "nope"}
    r = await fixed_rag(tmp_path).post("/search", json=body)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "unknown profile \u2014 use one of: rrf, score-sum"
