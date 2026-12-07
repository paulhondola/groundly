"""Contract tests for the topic gate: `submit_tree` stores a tree only when every node is
well-formed and a reranked search over the course finds it, and the sources are always
chosen by that search, never by the host. `outline` is the host's read-only view."""

import json

import pytest

from groundly.agents.topics import (
    GATE_RERANK_POOL,
    MAX_SOURCES,
    MAX_SUMMARY_CHARS,
    MAX_TITLE_CHARS,
    MAX_TREE_NODES,
    TOPIC_RELEVANCE_CUTOFF,
    outline,
    submit_tree,
)
from groundly.core.manifest import EMBEDDING_DIM
from groundly.core.paths import subject_dir
from groundly.core.store import SubjectStore, TopicWrite
from groundly.core.subject import Subject
from groundly.ingestion.extract import ChunkData

ON_TOPIC = "Deadlocks"
OFF_TOPIC = "French Revolution"


def _counts(s: SubjectStore) -> dict[int, int]:
    return {topic: len(ids) for topic, ids in s.question_ids_by_topic().items()}


class _Embedder:
    """Aims every query at chunk 1 of the retrievable_subject fixture."""

    def encode(self, texts):
        return [[1.0, 0.0] + [0.0] * (EMBEDDING_DIM - 2) for _ in texts], [{1: 0.9} for _ in texts]


class _FnReranker:
    """Scores each (query, text) pair with `fn`, so a test can give chunks different scores."""

    def __init__(self, fn):
        self.fn = fn
        self.calls = 0

    def compute_score(self, pairs):
        self.calls += 1
        return [self.fn(q, t) for q, t in pairs]


def _by_query(q, _text):
    return -5.0 if OFF_TOPIC in q else 3.0


class _Forbidden:
    def encode(self, texts):
        raise AssertionError("the embedder must not run")

    def compute_score(self, pairs):
        raise AssertionError("the reranker must not run")


@pytest.fixture
def store(retrievable_subject):
    return SubjectStore(subject_dir(retrievable_subject) / "store.db")


def _node(title=ON_TOPIC, summary="Why threads wait on each other forever", **extra):
    return {"title": title, "summary": summary, **extra}


def test_first_map_does_not_replace_a_map_saved_during_retrieval(store, retrievable_subject):
    other = SubjectStore(subject_dir(retrievable_subject) / "store.db")
    winner = []

    def save_other_map(_query, _text):
        if not winner:
            other.replace_tree([TopicWrite(None, "Existing map", "Already saved", [1])])
            winner.extend(other.tree())
        return 3.0

    result = submit_tree(
        store,
        [_node()],
        embedder=_Embedder(),
        reranker=_FnReranker(save_other_map),
        if_unmapped=True,
    )
    assert result["accepted"] is False
    assert result["rejections"][0]["reason"] == "map_already_exists"
    assert store.tree() == winner


def test_existing_map_takes_precedence_over_first_map_validation(store):
    store.replace_tree([TopicWrite(None, "Existing map", "Already saved", [1])])
    result = submit_tree(store, [], embedder=_Forbidden(), reranker=_Forbidden(), if_unmapped=True)
    assert result["rejections"][0]["reason"] == "map_already_exists"


def _submit(store, tree, reranker=None):
    return submit_tree(
        store, tree, embedder=_Embedder(), reranker=reranker or _FnReranker(_by_query)
    )


def _reasons(result):
    assert result["accepted"] is False
    return [r["reason"] for r in result["rejections"]]


def test_constants():
    assert (
        TOPIC_RELEVANCE_CUTOFF,
        MAX_SOURCES,
        MAX_SUMMARY_CHARS,
        MAX_TITLE_CHARS,
        MAX_TREE_NODES,
        GATE_RERANK_POOL,
    ) == (1.0, 5, 500, 200, 1000, 12)


def test_accepted_tree_stores_up_to_five_sources_chosen_by_search(store):
    result = _submit(store, [_node(subtopics=[_node("Detection", "Finding the cycle")])])
    assert result["accepted"] is True
    (big,) = store.tree()
    (sub,) = big["subtopics"]
    assert [
        (s["chunk_id"], s["filename"], s["page"], s["heading_path"]) for s in big["sources"]
    ] == [
        (3, "lec.pdf", 3, "Intro > Deadlocks"),
        (1, "lec.pdf", 1, "Intro > Deadlocks"),
        (2, "lec.pdf", 2, "Intro > Sync"),
    ]
    assert [
        (s["chunk_id"], s["filename"], s["page"], s["heading_path"]) for s in sub["sources"]
    ] == [
        (1, "lec.pdf", 1, "Intro > Deadlocks"),
        (3, "lec.pdf", 3, "Intro > Deadlocks"),
        (2, "lec.pdf", 2, "Intro > Sync"),
    ]
    assert result["tree"][0]["id"] == big["id"]
    assert result["tree"][0]["source_count"] == 3
    assert result["tree"][0]["subtopics"][0]["title"] == "Detection"


def test_sources_are_capped_at_max_sources(store):
    chunks = [ChunkData(f"more deadlock text {i}", "Extra", i, 5) for i in range(1, 7)]
    vectors = [([0.5, 0.5] + [0.0] * (EMBEDDING_DIM - 2), {1: 0.2})] * 6
    store.add_indexed("extra.pdf", "c" * 64, 6, chunks, vectors)
    assert _submit(store, [_node()])["accepted"] is True
    assert len(store.tree()[0]["sources"]) == MAX_SOURCES


def test_host_cannot_supply_citations(store):
    result = _submit(store, [_node(chunk_ids=[999], sources=[{"chunk_id": 999}])])
    assert result["accepted"] is True
    assert 999 not in {s["chunk_id"] for s in store.tree()[0]["sources"]}


def test_score_exactly_at_cutoff_passes_and_below_is_rejected(store):
    at = _submit(store, [_node()], _FnReranker(lambda q, t: TOPIC_RELEVANCE_CUTOFF))
    assert at["accepted"] is True
    store.replace_tree([])
    below = _submit(store, [_node()], _FnReranker(lambda q, t: 0.99))
    assert _reasons(below) == ["below_relevance_cutoff"]
    assert store.tree() == []


def test_only_hits_at_or_above_cutoff_become_sources(store):
    def fn(_query, text):
        if text.startswith("deadlock needs"):
            return 4.0
        return 0.5 if text.startswith("semaphores") else 1.0

    assert _submit(store, [_node()], _FnReranker(fn))["accepted"] is True
    texts = [s["text"] for s in store.tree()[0]["sources"]]
    assert texts[0].startswith("deadlock needs")  # best first
    assert len(texts) == 2
    assert not any(t.startswith("semaphores") for t in texts)


def test_off_topic_node_rejects_whole_tree_with_score_and_nearest(store):
    result = _submit(store, [_node(), _node(OFF_TOPIC, "Revolution in 1789")])
    assert _reasons(result) == ["below_relevance_cutoff"]
    (rej,) = result["rejections"]
    assert rej["path"] == [OFF_TOPIC]
    assert rej["score"] == -5.0
    assert rej["nearest"] == {
        "filename": "lec.pdf",
        "page": 1,
        "heading_path": "Intro > Deadlocks",
    }
    assert store.tree() == []


def test_every_failing_node_is_reported_at_once(store):
    tree = [
        _node(),
        _node(OFF_TOPIC, "Revolution in 1789", subtopics=[_node("Reign of Terror", OFF_TOPIC)]),
    ]
    result = _submit(store, tree)
    assert _reasons(result) == ["below_relevance_cutoff"] * 2
    assert [r["path"] for r in result["rejections"]] == [
        [OFF_TOPIC],
        [OFF_TOPIC, "Reign of Terror"],
    ]
    assert store.tree() == []


def test_subject_with_no_chunks_rejects_with_null_nearest(monkeypatch, tmp_path):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    Subject("EMPTY").initialize()
    empty = SubjectStore(subject_dir("EMPTY") / "store.db")
    result = _submit(empty, [_node()])
    assert _reasons(result) == ["below_relevance_cutoff"]
    assert result["rejections"][0]["score"] is None
    assert result["rejections"][0]["nearest"] is None
    assert empty.tree() == []


@pytest.mark.parametrize("tree", [[], None])
def test_empty_tree_rejected(store, tree):
    assert _reasons(_submit(store, tree)) == ["empty_tree"]
    assert store.tree() == []


def test_blank_title_summary_over_500_and_non_string_are_invalid_text(store):
    assert _submit(store, [_node(summary="x" * MAX_SUMMARY_CHARS)])["accepted"] is True
    store.replace_tree([])
    bad = [
        _node(title="  "),
        _node(summary=""),
        _node(summary="x" * (MAX_SUMMARY_CHARS + 1)),
        _node(title=7),
        _node(summary=None),
        "not a node",
    ]
    for node in bad:
        result = _submit(store, [node])
        assert _reasons(result) == ["invalid_text"], node
        assert store.tree() == []


def test_title_over_max_is_invalid_text_and_one_over_max_nodes_is_too_large(store):
    assert _submit(store, [_node(title="t" * MAX_TITLE_CHARS)])["accepted"] is True
    store.replace_tree([])
    assert _reasons(_submit(store, [_node(title="t" * (MAX_TITLE_CHARS + 1))])) == ["invalid_text"]

    forbidden = _Forbidden()
    at_cap = [_node(f"T{i}") for i in range(MAX_TREE_NODES - 1)]
    capped = submit_tree(store, [*at_cap, _node(id=999)], embedder=forbidden, reranker=forbidden)
    assert _reasons(capped) == ["unknown_topic_id"]
    over = [_node(f"T{i}", subtopics=[_node("s")]) for i in range(MAX_TREE_NODES // 2 + 1)]
    result = submit_tree(store, over, embedder=forbidden, reranker=forbidden)
    assert "too_large" in _reasons(result)
    assert store.tree() == []


def test_unknown_and_duplicate_ids_rejected(store):
    _submit(store, [_node(), _node("Semaphores", "Mutexes and semaphores")])
    first, second = store.tree()
    before = store.tree()

    unknown = _submit(store, [_node(id=first["id"] + 100)])
    assert _reasons(unknown) == ["unknown_topic_id"]
    assert _reasons(_submit(store, [_node(id="1")])) == ["unknown_topic_id"]

    dup = _submit(
        store,
        [
            _node(id=first["id"]),
            _node("Semaphores", id=second["id"], subtopics=[_node("Again", "x", id=first["id"])]),
        ],
    )
    assert _reasons(dup) == ["duplicate_topic_id"]
    assert dup["rejections"][0]["path"] == ["Semaphores", "Again"]
    assert store.tree() == before


def test_known_ids_are_kept(store):
    _submit(store, [_node()])
    (old,) = store.tree()
    result = _submit(store, [_node(id=old["id"], summary="Reworded")])
    assert result["accepted"] is True
    (new,) = store.tree()
    assert (new["id"], new["summary"]) == (old["id"], "Reworded")


def test_third_level_rejected_as_too_deep(store):
    tree = [_node(subtopics=[_node("Detection", "Finding the cycle", subtopics=[_node("Deeper")])])]
    result = _submit(store, tree)
    assert _reasons(result) == ["too_deep"]
    assert result["rejections"][0]["path"] == [ON_TOPIC, "Detection"]
    assert store.tree() == []


def test_structural_failures_never_touch_the_models(store):
    forbidden = _Forbidden()
    result = submit_tree(store, [_node(), _node(id=999)], embedder=forbidden, reranker=forbidden)
    assert _reasons(result) == ["unknown_topic_id"]
    assert store.tree() == []


def test_reranker_runs_even_when_config_disables_it(store):
    from groundly.core.config import set_key

    set_key("retrieval.rerank", "false")
    # without the reranker, fused scores (< 1.0) would reject this and chunk 1 would lead
    reranker = _FnReranker(lambda _q, text: 5.0 if text.startswith("semaphores") else 3.0)
    assert _submit(store, [_node()], reranker)["accepted"] is True
    assert reranker.calls == 1
    texts = [s["text"] for s in store.tree()[0]["sources"]]
    assert len(texts) == 3
    assert texts[0].startswith("semaphores")


def test_big_topic_without_subtopics_is_accepted(store):
    assert _submit(store, [_node()])["accepted"] is True
    assert store.tree()[0]["subtopics"] == []


def test_outline_lists_headings_and_current_tree_without_chunk_ids_or_text(store, monkeypatch):
    def no_embedder():
        raise AssertionError("outline must not load an embedder")

    monkeypatch.setattr("groundly.llm.embeddings.shared_embedder", no_embedder)
    store.add_extraction_failed("broken.pdf", "b" * 64, "no readable text")
    store.replace_tree(
        [TopicWrite(None, "Deadlocks", "Why", [1, 3], [TopicWrite(None, "Cycle", "c", [])])]
    )
    result = outline(store)
    assert result["materials"] == [
        {
            "filename": "lec.pdf",
            "pages": 3,
            "cited_chunks": 2,
            "headings": ["p1: Intro > Deadlocks", "p2: Intro > Sync", "p3: Intro > Deadlocks"],
        }
    ]
    (big,) = result["tree"]
    assert (big["title"], big["summary"], big["source_count"]) == ("Deadlocks", "Why", 2)
    assert big["subtopics"][0]["title"] == "Cycle"
    assert big["subtopics"][0]["source_count"] == 0
    dumped = json.dumps(result)
    assert "chunk_id" not in dumped
    assert "text" not in dumped
    assert "deadlock needs" not in dumped


def test_outline_heading_without_a_page_is_the_text_alone(store):
    with store._open() as conn, conn:
        conn.execute("UPDATE chunks SET page = NULL WHERE id = 2")
    (material,) = outline(store)["materials"]
    assert "Intro > Sync" in material["headings"]


# --- a re-map never destroys questions silently --------------------------------------


def _question(stem="What does a deadlock need?"):
    from groundly.core.store import QuestionWrite

    return QuestionWrite("single", stem, None, None, [("a", True), ("b", False)], [1])


@pytest.fixture
def with_questions(store):
    """A stored tree of two big topics; the first holds two questions."""
    _submit(store, [_node(), _node("Semaphores", "Counting locks")])
    held, other = store.tree()
    store.add_questions(held["id"], [_question(), _question("Second?")])
    return store, held, other


def test_a_tree_that_drops_a_topic_holding_questions_is_rejected(with_questions):
    store, held, other = with_questions
    before = store.tree()
    reranker = _FnReranker(_by_query)
    result = _submit(store, [_node("Semaphores", "Counting locks", id=other["id"])], reranker)
    assert _reasons(result) == ["topic_has_questions"]
    rejection = result["rejections"][0]
    assert rejection["path"] == [held["title"]]
    assert "2 questions" in rejection["detail"] and "remove_questions" in rejection["detail"]
    assert str([q["id"] for q in store.questions()]) in rejection["detail"]
    assert store.tree() == before and reranker.calls == 0
    assert _counts(store) == {held["id"]: 2}


def test_a_tree_that_subdivides_a_topic_holding_questions_is_rejected(with_questions):
    store, held, other = with_questions
    tree = [
        _node(id=held["id"], subtopics=[_node("Detection", "Finding the cycle")]),
        _node("Semaphores", "Counting locks", id=other["id"]),
    ]
    result = _submit(store, tree)
    assert _reasons(result) == ["topic_has_questions"]
    assert result["rejections"][0]["path"] == [ON_TOPIC]
    assert _counts(store) == {held["id"]: 2}


def test_the_same_tree_is_accepted_after_the_questions_are_removed(with_questions):
    store, _, other = with_questions
    tree = [_node("Semaphores", "Counting locks", id=other["id"])]
    assert _reasons(_submit(store, tree)) == ["topic_has_questions"]
    store.remove_questions([q["id"] for q in store.questions()])
    assert _submit(store, tree)["accepted"] is True


def test_a_topic_holding_questions_may_move_under_another_parent(with_questions):
    store, held, other = with_questions
    tree = [_node("Semaphores", "Counting locks", id=other["id"], subtopics=[_node(id=held["id"])])]
    assert _submit(store, tree)["accepted"] is True
    assert _counts(store) == {held["id"]: 2}


def test_an_unhashable_id_on_a_subdivided_node_is_a_rejection(with_questions):
    store, held, other = with_questions
    tree = [
        _node(id=[held["id"]], subtopics=[_node("Detection", "Finding the cycle")]),
        _node("Semaphores", "Counting locks", id=other["id"]),
    ]
    assert "unknown_topic_id" in _reasons(_submit(store, tree))


def test_submit_tree_batches_all_nodes_into_one_encode_and_one_rerank(store):
    class _CountingEmbedder(_Embedder):
        def __init__(self):
            self.calls = 0

        def encode(self, texts):
            self.calls += 1
            return super().encode(texts)

    emb = _CountingEmbedder()
    rer = _FnReranker(lambda _q, _t: 3.0)
    tree = [
        _node("Topic A", subtopics=[_node("Sub A1"), _node("Sub A2")]),
        _node("Topic B", subtopics=[_node("Sub B1")]),
    ]
    res = submit_tree(store, tree, embedder=emb, reranker=rer)
    assert res["accepted"] is True
    assert emb.calls == 1 and rer.calls == 1


def test_topic_gate_retains_reranker_pool_and_cutoff_when_ordinary_search_diverges(
    store, monkeypatch
):
    """Alternate search scorers, disabled config rerank, or alternate strategies on ordinary
    search never change submit_tree's fixed reranker, pool=12, cutoff=1.0, or verdict."""
    from groundly.core.config import set_key
    from groundly.retrieval.vector import SearchStrategy, search

    # Add 14 extra off-topic-scored chunks so total chunks = 17 (> GATE_RERANK_POOL = 12).
    chunks = [ChunkData(f"extra filler topic {i}", "Extra", i, 5) for i in range(1, 15)]
    vectors = [([0.0, 0.0, 1.0] + [0.0] * (EMBEDDING_DIM - 3), {9: 0.1})] * 14
    store.add_indexed("extra.pdf", "f" * 64, 14, chunks, vectors)

    set_key("retrieval.rerank", "false")

    # Ordinary search with an inverting scorer puts chunk 2 ("semaphores") ahead and scores
    # deadlock chunks below 1.0, reversing ordinary search order.
    divergent = _FnReranker(lambda _q, text: 9.0 if "semaphores" in text else -3.0)
    ordinary_hits = search(
        "TEST",
        "deadlock",
        rerank=True,
        k=20,
        embedder=_Embedder(),
        reranker=divergent,
        strategy=SearchStrategy(channels=("dense",)),
    )
    assert ordinary_hits[0].text.startswith("semaphores")

    # Gate default reranker (shared_reranker) must be unaffected by ordinary search's divergent
    # scorer and config retrieval.rerank=false, still cap pairs at GATE_RERANK_POOL=12, and
    # still judge against TOPIC_RELEVANCE_CUTOFF=1.0.
    seen_pairs: list[tuple[str, str]] = []

    class _GateReranker:
        def compute_score(self, pairs):
            seen_pairs.extend(pairs)
            return [
                3.0 if "circular wait" in t else (1.5 if "mutual" in t else 0.5) for _, t in pairs
            ]

    monkeypatch.setattr("groundly.llm.rerank.BgeReranker", _GateReranker)
    accepted = submit_tree(store, [_node()], embedder=_Embedder())
    assert accepted["accepted"] is True
    assert len(seen_pairs) == GATE_RERANK_POOL
    assert [s["chunk_id"] for s in store.tree()[0]["sources"]] == [3, 1]

    # With a rejecting score just below TOPIC_RELEVANCE_CUTOFF, verdict remains rejected.
    store.replace_tree([])
    rejected = submit_tree(
        store,
        [_node()],
        embedder=_Embedder(),
        reranker=_FnReranker(lambda _q, _t: TOPIC_RELEVANCE_CUTOFF - 0.01),
    )
    assert _reasons(rejected) == ["below_relevance_cutoff"]
