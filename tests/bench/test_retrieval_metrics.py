from pathlib import Path

import pytest

from bench.retrieval.run import (
    MemorySampler,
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
