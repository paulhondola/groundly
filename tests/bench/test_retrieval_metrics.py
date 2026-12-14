import math
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from bench.retrieval.comparison import (
    compare,
    complete_footprint_mb,
    footprint_conclusive,
    quality_passes,
    query_ranks,
)
from bench.retrieval.run import (
    MemorySampler,
    _temporary_groundly_home,
    metrics,
    parse_ps_tree_footprint_mb,
    parse_ps_tree_rss_mb,
    validate_corpus,
)


def test_metrics_exact_hit() -> None:
    labelled = [{"query": "q1", "file": "a.pdf", "page": 5}]
    hits = [[("a.pdf", 5), ("b.pdf", 1)]]
    m = metrics(labelled, hits)
    assert m == {
        "hit_exact@8": 1.0,
        "hit_within1@8": 1.0,
        "mrr_within1@8": 1.0,
    }


def test_metrics_within_one_hit() -> None:
    labelled = [{"query": "q1", "file": "a.pdf", "page": 5}]
    hits = [[("a.pdf", 6), ("a.pdf", 5)]]
    m = metrics(labelled, hits)
    assert m["hit_exact@8"] == 1.0
    assert m["hit_within1@8"] == 1.0
    assert m["mrr_within1@8"] == 1.0

    hits_only_neighbor = [[("a.pdf", 4)]]
    m_neighbor = metrics(labelled, hits_only_neighbor)
    assert m_neighbor["hit_exact@8"] == 0.0
    assert m_neighbor["hit_within1@8"] == 1.0
    assert m_neighbor["mrr_within1@8"] == 1.0


def test_metrics_miss() -> None:
    labelled = [{"query": "q1", "file": "a.pdf", "page": 5}]
    hits = [[("a.pdf", 7), ("b.pdf", 5)]]
    m = metrics(labelled, hits)
    assert m == {
        "hit_exact@8": 0.0,
        "hit_within1@8": 0.0,
        "mrr_within1@8": 0.0,
    }


def test_metrics_mrr_rank_two() -> None:
    labelled = [{"query": "q1", "file": "a.pdf", "page": 5}]
    hits = [[("b.pdf", 5), ("a.pdf", 6)]]
    m = metrics(labelled, hits)
    assert m["hit_exact@8"] == 0.0
    assert m["hit_within1@8"] == 1.0
    assert m["mrr_within1@8"] == pytest.approx(0.5)


def test_metrics_none_page_never_matches() -> None:
    labelled = [{"query": "q1", "file": "a.pdf", "page": 5}]
    hits = [[("a.pdf", None), ("a.pdf", None, 0.9)]]
    m = metrics(labelled, hits)
    assert m == {
        "hit_exact@8": 0.0,
        "hit_within1@8": 0.0,
        "mrr_within1@8": 0.0,
    }


def test_metrics_v1_combined_case_and_cutoff() -> None:
    labelled = [
        {"query": "q1", "file": "a.pdf", "page": 5},
        {"query": "q2", "file": "b.pdf", "page": 2},
    ]
    hits = [
        [("a.pdf", 6), ("a.pdf", 5)],
        [("c.pdf", 2)] * 8 + [("b.pdf", 2)],
    ]
    m = metrics(labelled, hits, k=8)
    assert m["hit_exact@8"] == 0.5
    assert m["hit_within1@8"] == 0.5
    assert m["mrr_within1@8"] == 0.5


def test_validate_corpus_missing_or_wrong_digest(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist"
    with pytest.raises(SystemExit, match="missing"):
        validate_corpus(missing)

    wrong = tmp_path / "corpus"
    wrong.mkdir()
    (wrong / "a.txt").write_text("not apd")
    with pytest.raises(SystemExit, match="digest mismatch"):
        validate_corpus(wrong)


def test_parse_ps_tree_rss_mb_sums_descendants_only() -> None:
    ps_output = "  100     1  1024\n  200   100  2048\n  300   200  4096\n  400     1 99999\n"
    assert parse_ps_tree_rss_mb(ps_output, 100) == pytest.approx(7.0)
    assert parse_ps_tree_rss_mb(ps_output, 999) is None


def test_parse_ps_tree_footprint_mb_sums_tree_and_ignores_exited_or_unrelated() -> None:
    ps_output = "  100     1  1024\n  200   100  2048\n  300   200  4096\n  400     1 99999\n"
    footprints = {100: 120.5, 200: 800.25, 300: None, 400: 5000.0}
    assert parse_ps_tree_footprint_mb(ps_output, 100, footprints.get) == pytest.approx(920.75)
    assert parse_ps_tree_footprint_mb(ps_output, 999, footprints.get) is None
    assert parse_ps_tree_footprint_mb(ps_output, 100, lambda _pid: None) is None


def test_memory_sampler_keeps_peak_rss_and_footprint() -> None:
    samples = iter(
        [
            (100.0, 200.0),
            (450.0, 950.5),
            (300.0, 700.0),
            (None, None),
        ]
    )
    sampler = MemorySampler(100, sample_fn=lambda _pid: next(samples))
    for _ in range(4):
        sampler.sample_once()
    assert sampler.peak_rss_mb == pytest.approx(450.0)
    assert sampler.peak_footprint_mb == pytest.approx(950.5)


def test_footprint_requires_every_live_process() -> None:
    assert complete_footprint_mb({1: 120, 2: None}, physical=True) is None
    assert complete_footprint_mb({}, physical=True) is None
    assert complete_footprint_mb({1: 0.0}, physical=True) is None
    assert complete_footprint_mb({1: 120.0, 2: 0.0}, physical=True) is None
    assert complete_footprint_mb({1: -5.0}, physical=True) is None
    assert complete_footprint_mb({1: math.nan}, physical=True) is None
    assert complete_footprint_mb({1: math.inf}, physical=True) is None
    assert complete_footprint_mb({1: -math.inf}, physical=True) is None
    assert complete_footprint_mb({1: 120.0, 2: 80.0}, physical=False) is None
    assert complete_footprint_mb({1: 120.5, 2: 80.25}, physical=True) == pytest.approx(200.75)


def test_quality_limits_are_inclusive() -> None:
    assert quality_passes({"hit_exact@8": 0.920, "hit_within1@8": 0.960, "mrr_within1@8": 0.815})
    assert not quality_passes(
        {"hit_exact@8": 0.919, "hit_within1@8": 0.960, "mrr_within1@8": 0.815}
    )
    assert not quality_passes(
        {"hit_exact@8": 0.920, "hit_within1@8": 0.959, "mrr_within1@8": 0.815}
    )
    assert not quality_passes(
        {"hit_exact@8": 0.920, "hit_within1@8": 0.960, "mrr_within1@8": 0.814}
    )
    assert not quality_passes({"hit_exact@8": 0.920, "hit_within1@8": 0.960})


def test_footprint_conclusive_requires_physical_complete_and_extraction() -> None:
    assert footprint_conclusive(physical=True, complete_peak_mb=500.0, extraction_covered=True)
    assert not footprint_conclusive(physical=False, complete_peak_mb=500.0, extraction_covered=True)
    assert not footprint_conclusive(physical=True, complete_peak_mb=None, extraction_covered=True)
    assert not footprint_conclusive(physical=True, complete_peak_mb=0.0, extraction_covered=True)
    assert not footprint_conclusive(physical=True, complete_peak_mb=500.0, extraction_covered=False)


def test_query_ranks_records_exact_and_within1() -> None:
    labelled = [
        {"query": "q1", "file": "a.pdf", "page": 5},
        {"query": "q2", "file": "b.pdf", "page": 2},
    ]
    hits = [
        [("c.pdf", 1, 0.9), ("a.pdf", 6, 0.8), ("a.pdf", 5, 0.7)],
        [("c.pdf", 2, 0.9)],
    ]
    assert query_ranks(labelled, hits, k=8) == [
        {"index": 0, "file": "a.pdf", "page": 5, "exact_rank": 3, "within1_rank": 2},
        {"index": 1, "file": "b.pdf", "page": 2, "exact_rank": None, "within1_rank": None},
    ]


def test_temporary_groundly_home_sets_isolated_home_and_free_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os

    monkeypatch.setenv("GROUNDLY_HOME", "/tmp/original-home")
    monkeypatch.setenv("GROUNDLY_PORT", "8765")
    with _temporary_groundly_home() as (home, env, port):
        assert home.is_dir()
        assert env["GROUNDLY_HOME"] == str(home)
        assert env["GROUNDLY_PORT"] == str(port)
        assert port != 8765
        assert os.environ["GROUNDLY_HOME"] == str(home)
        assert os.environ["GROUNDLY_PORT"] == str(port)
    assert os.environ["GROUNDLY_HOME"] == "/tmp/original-home"
    assert os.environ["GROUNDLY_PORT"] == "8765"


def _make_report(
    path: Path,
    *,
    label: str = "run",
    corpus_digest: str = "digest-corpus-1",
    queries_digest: str = "digest-queries-1",
    pins: Mapping[str, object] | None = None,
    metrics_dict: Mapping[str, float] | None = None,
    ranks: Sequence[Mapping[str, object]] | None = None,
    extra: Mapping[str, object] | None = None,
) -> Path:
    import json

    default_pins = {
        "default_reader": "docling",
        "embedding_model": "BAAI/bge-m3",
        "embedding_revision": "rev1",
        "reranker_model": "BAAI/bge-reranker-v2-m3",
        "reranker_revision": "rev2",
        "chunk_max_tokens": 512,
    }
    default_ranks = [
        {"index": i, "file": f"f{i}.pdf", "page": i + 1, "exact_rank": 1, "within1_rank": 1}
        for i in range(10)
    ]
    payload: dict[str, object] = {
        "label": label,
        "corpus_digest": corpus_digest,
        "queries_digest": queries_digest,
        "query_count": len(ranks) if ranks is not None else len(default_ranks),
        "k": 8,
        "rerank": True,
        "pins": pins if pins is not None else default_pins,
        "metrics": metrics_dict
        if metrics_dict is not None
        else {"hit_exact@8": 0.94, "hit_within1@8": 0.98, "mrr_within1@8": 0.835},
        "per_query_ranks": ranks if ranks is not None else default_ranks,
        "job_counts": {"active": {"running": 0, "queued": 0}, "total": 1, "by_state": {"succeeded": 1}},
    }
    if extra:
        payload.update(extra)
    path.write_text(json.dumps(payload))
    return path


def test_compare_rejects_mismatched_corpora_and_lost_files(tmp_path: Path) -> None:
    control = _make_report(tmp_path / "control.json", label="control")

    # 1. Valid candidate with single ranking regression at index 7 still passes gate.
    regressed_ranks = [
        {
            "index": i,
            "file": f"f{i}.pdf",
            "page": i + 1,
            "exact_rank": 3 if i == 7 else 1,
            "within1_rank": 2 if i == 7 else 1,
        }
        for i in range(10)
    ]
    passing_candidate = _make_report(
        tmp_path / "passing.json",
        label="candidate",
        ranks=regressed_ranks,
    )
    ok_report = compare(control, passing_candidate)
    assert ok_report["accepted"] is True
    assert ok_report["regressed_queries"] == [7]

    # 2. Lost content / missing files rejects even with improved metrics.
    lost_files_candidate = _make_report(
        tmp_path / "lost.json",
        metrics_dict={"hit_exact@8": 1.0, "hit_within1@8": 1.0, "mrr_within1@8": 1.0},
        extra={"missing_files": 1},
    )
    lost_report = compare(control, lost_files_candidate)
    assert lost_report["accepted"] is False

    # 3. Mismatched corpus digest rejects.
    bad_corpus = _make_report(tmp_path / "bad_corpus.json", corpus_digest="other-corpus")
    assert compare(control, bad_corpus)["accepted"] is False

    # 4. Mismatched query digest rejects.
    bad_queries = _make_report(tmp_path / "bad_queries.json", queries_digest="other-queries")
    assert compare(control, bad_queries)["accepted"] is False

    # 5. Mismatched model pins rejects.
    bad_pins = _make_report(
        tmp_path / "bad_pins.json",
        pins={"default_reader": "docling", "embedding_model": "other", "chunk_max_tokens": 512},
    )
    assert compare(control, bad_pins)["accepted"] is False

    # 6. Mismatched query order rejects.
    reordered_ranks = [
        {"index": i, "file": f"f{9 - i}.pdf", "page": 10 - i, "exact_rank": 1, "within1_rank": 1}
        for i in range(10)
    ]
    bad_order = _make_report(tmp_path / "bad_order.json", ranks=reordered_ranks)
    assert compare(control, bad_order)["accepted"] is False
