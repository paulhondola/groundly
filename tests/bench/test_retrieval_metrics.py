import math
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

import psutil
import pytest
from groundly_contracts.runtime import read_start

from bench.retrieval.comparison import (
    compare,
    complete_footprint_mb,
    evaluate_trials,
    footprint_conclusive,
    quality_passes,
    query_ranks,
)
from bench.retrieval.run import (
    MemorySampler,
    _groundly_executable,
    _stop_server,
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


def test_stop_server_returns_only_once_core_has_exited() -> None:
    """Core still writes its traces after `groundly stop`, and its home is deleted next."""
    groundly = _groundly_executable()
    with _temporary_groundly_home() as (_, env, _port):
        subprocess.run([groundly, "start"], env=env, check=True)
        running = read_start()
        assert running is not None
        core = psutil.Process(running.pid)
        _stop_server(groundly, env)
        assert not core.is_running()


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
        "job_counts": {
            "active": {"running": 0, "queued": 0},
            "total": 1,
            "by_state": {"succeeded": 1},
        },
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


def _make_trial(
    *,
    corpus_digest: str = "digest-corpus-1",
    queries_digest: str = "digest-queries-1",
    pins: Mapping[str, object] | None = None,
    index_s: float = 245.8,
    complete_peak_footprint_mb: float | None = 9073.0,
    peak_rss_mb: float = 3950.0,
    footprint_provenance: str = "physical",
    extraction_covered: bool = True,
    inconclusive: bool = False,
    metrics_dict: Mapping[str, float] | None = None,
    warm_index_s: float = 45.0,
    warm_extractions: int = 0,
    warm_child_calls: int = 0,
    warm_cache_hits: int = 200,
    warm_cache_misses: int = 0,
    fixed_extractions: int = 0,
    fixed_child_calls: int = 0,
    fixed_cache_hits: int = 200,
    fixed_cache_misses: int = 0,
    unchanged_embeddings: int = 0,
    unchanged_extractions: int = 0,
) -> dict[str, object]:
    default_pins: dict[str, object] = {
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
    resolved_metrics = (
        dict(metrics_dict)
        if metrics_dict is not None
        else {"hit_exact@8": 0.960, "hit_within1@8": 1.000, "mrr_within1@8": 0.840}
    )
    return {
        "corpus_digest": corpus_digest,
        "queries_digest": queries_digest,
        "query_count": len(default_ranks),
        "file_count": 200,
        "indexed_files": 200,
        "missing_files": 0,
        "failed_files": 0,
        "k": 8,
        "rerank": True,
        "pins": dict(pins) if pins is not None else default_pins,
        "metrics": resolved_metrics,
        "per_query_ranks": default_ranks,
        "job_counts": {
            "active": {"running": 0, "queued": 0},
            "total": 1,
            "by_state": {"succeeded": 1},
        },
        "index_s": index_s,
        "p50_ms": 578.2,
        "p95_ms": 841.6,
        "peak_rss_mb": peak_rss_mb,
        "peak_footprint_mb": complete_peak_footprint_mb or 0.0,
        "complete_peak_footprint_mb": complete_peak_footprint_mb,
        "memory_diagnostics": {
            "footprint_provenance": footprint_provenance,
            "descendants_present": extraction_covered,
            "extraction_covered": extraction_covered,
            "total_samples": 100,
            "complete_samples": 100 if complete_peak_footprint_mb is not None else 0,
            "failed_samples": 0 if complete_peak_footprint_mb is not None else 1,
            "complete_peak_footprint_mb": complete_peak_footprint_mb,
            "complete_extraction_peak_footprint_mb": (
                complete_peak_footprint_mb if extraction_covered else None
            ),
            "best_effort_peak_footprint_mb": complete_peak_footprint_mb or 0.0,
            "best_effort_peak_rss_mb": peak_rss_mb,
            "inconclusive": inconclusive,
        },
        "warm": {
            "index_s": warm_index_s,
            "p50_ms": 560.0,
            "p95_ms": 840.0,
            "peak_rss_mb": 1620.0,
            "child_calls": warm_child_calls,
            "extractions": warm_extractions,
            "embeddings": 1400,
            "cache_hits": warm_cache_hits,
            "cache_misses": warm_cache_misses,
            "cache_corrupt": 0,
            "cache_write_failures": 0,
            "chunks": 1400,
            "metrics": resolved_metrics,
            "job_counts": {
                "active": {"running": 0, "queued": 0},
                "total": 1,
                "by_state": {"succeeded": 1},
            },
        },
        "unchanged": {
            "index_s": 1.2,
            "child_calls": 0,
            "extractions": unchanged_extractions,
            "embeddings": unchanged_embeddings,
            "unchanged_files": 200,
            "cache_hits": 0,
            "cache_misses": 0,
            "job_counts": {
                "active": {"running": 0, "queued": 0},
                "total": 1,
                "by_state": {"succeeded": 1},
            },
        },
        "fixed_rebuild": {
            "index_s": 38.0,
            "child_calls": fixed_child_calls,
            "extractions": fixed_extractions,
            "embeddings": 1200,
            "cache_hits": fixed_cache_hits,
            "cache_misses": fixed_cache_misses,
            "cache_corrupt": 0,
            "cache_write_failures": 0,
            "indexed_files": 200,
            "failed_files": 0,
            "skipped_files": 0,
            "default_index_preserved": True,
            "chunks": 1200,
        },
    }


def test_trials_require_complete_evidence() -> None:
    # Equality at both maximums (cold median == 264.77 s, footprint median == 9823.0 MB) passes.
    at_limits = [
        _make_trial(index_s=260.0, complete_peak_footprint_mb=9800.0),
        _make_trial(index_s=264.77, complete_peak_footprint_mb=9823.0),
        _make_trial(index_s=266.0, complete_peak_footprint_mb=9850.0),
    ]
    exact_report = evaluate_trials(at_limits)
    assert exact_report["accepted"] is True

    # Fewer than three comparable trials rejects.
    assert evaluate_trials([_make_trial(), _make_trial()])["accepted"] is False
    mismatched = [_make_trial(), _make_trial(), _make_trial(corpus_digest="other-corpus")]
    assert evaluate_trials(mismatched)["accepted"] is False

    # Incomplete footprint coverage rejects.
    assert (
        evaluate_trials([_make_trial(), _make_trial(), _make_trial(extraction_covered=False)])[
            "accepted"
        ]
        is False
    )
    assert (
        evaluate_trials([_make_trial(), _make_trial(), _make_trial(footprint_provenance="rss")])[
            "accepted"
        ]
        is False
    )
    assert (
        evaluate_trials(
            [_make_trial(), _make_trial(), _make_trial(complete_peak_footprint_mb=None)]
        )["accepted"]
        is False
    )
    assert (
        evaluate_trials([_make_trial(), _make_trial(), _make_trial(inconclusive=True)])["accepted"]
        is False
    )

    # Cold median above 264.77 s rejects.
    slow_cold = [
        _make_trial(index_s=264.77),
        _make_trial(index_s=264.78),
        _make_trial(index_s=270.0),
    ]
    assert evaluate_trials(slow_cold)["accepted"] is False

    # Footprint median above 9,823 MB rejects.
    heavy_footprint = [
        _make_trial(complete_peak_footprint_mb=9823.0),
        _make_trial(complete_peak_footprint_mb=9823.1),
        _make_trial(complete_peak_footprint_mb=9900.0),
    ]
    assert evaluate_trials(heavy_footprint)["accepted"] is False

    # Warm time >= cold time rejects (equality and strictly greater).
    assert (
        evaluate_trials(
            [
                _make_trial(index_s=200.0, warm_index_s=200.0),
                _make_trial(index_s=210.0, warm_index_s=210.0),
                _make_trial(index_s=220.0, warm_index_s=220.0),
            ]
        )["accepted"]
        is False
    )
    assert (
        evaluate_trials(
            [
                _make_trial(index_s=200.0, warm_index_s=210.0),
                _make_trial(index_s=210.0, warm_index_s=220.0),
                _make_trial(index_s=220.0, warm_index_s=230.0),
            ]
        )["accepted"]
        is False
    )

    # Repeated extraction on a valid hit (warm or fixed rebuild) rejects.
    assert (
        evaluate_trials([_make_trial(), _make_trial(), _make_trial(warm_extractions=1)])["accepted"]
        is False
    )
    assert (
        evaluate_trials([_make_trial(), _make_trial(), _make_trial(warm_child_calls=1)])["accepted"]
        is False
    )
    assert (
        evaluate_trials([_make_trial(), _make_trial(), _make_trial(fixed_extractions=1)])[
            "accepted"
        ]
        is False
    )
    assert (
        evaluate_trials([_make_trial(), _make_trial(), _make_trial(fixed_child_calls=1)])[
            "accepted"
        ]
        is False
    )

    # Any embedding or extraction of unchanged files rejects.
    assert (
        evaluate_trials([_make_trial(), _make_trial(), _make_trial(unchanged_embeddings=1)])[
            "accepted"
        ]
        is False
    )
    assert (
        evaluate_trials([_make_trial(), _make_trial(), _make_trial(unchanged_extractions=1)])[
            "accepted"
        ]
        is False
    )


def test_trials_reject_unavailable_measurements_and_fixed_rebuild_failures() -> None:
    # Missing, nonfinite, or nonpositive peak_rss_mb, p50_ms, p95_ms reject.
    for key in ("peak_rss_mb", "p50_ms", "p95_ms"):
        for bad_val in (None, 0.0, -5.0, math.nan, math.inf):
            bad = _make_trial()
            bad[key] = bad_val
            assert evaluate_trials([_make_trial(), _make_trial(), bad])["accepted"] is False

    # Missing warm["metrics"] or missing/invalid warm latency or RSS rejects.
    no_warm_metrics = _make_trial()
    del no_warm_metrics["warm"]["metrics"]  # type: ignore[index, attr-defined]
    assert evaluate_trials([_make_trial(), _make_trial(), no_warm_metrics])["accepted"] is False

    for w_key in ("p50_ms", "p95_ms", "peak_rss_mb"):
        bad_warm = _make_trial()
        bad_warm["warm"][w_key] = None  # type: ignore[index]
        assert evaluate_trials([_make_trial(), _make_trial(), bad_warm])["accepted"] is False

    # Missing or None per_query_ranks rejects and clears comparable_trials_ge_3.
    for bad_ranks in (None, []):
        bad_q = _make_trial()
        bad_q["per_query_ranks"] = bad_ranks
        rep = evaluate_trials([_make_trial(), _make_trial(), bad_q])
        assert rep["accepted"] is False
        assert rep["gates"]["comparable_trials_ge_3"] is False  # type: ignore[index]

    # fixed_rebuild integrity & timing checks.
    for field, bad_val in (
        ("failed_files", 1),
        ("skipped_files", 1),
        ("indexed_files", 199),
        ("default_index_preserved", False),
        ("index_s", None),
        ("index_s", 0.0),
    ):
        bad_fixed = _make_trial()
        bad_fixed["fixed_rebuild"][field] = bad_val  # type: ignore[index]
        assert evaluate_trials([_make_trial(), _make_trial(), bad_fixed])["accepted"] is False

    # unchanged timing and unchanged_files count checks.
    for field, bad_val in (
        ("index_s", None),
        ("index_s", -1.0),
        ("unchanged_files", 199),
    ):
        bad_unchanged = _make_trial()
        bad_unchanged["unchanged"][field] = bad_val  # type: ignore[index]
        assert evaluate_trials([_make_trial(), _make_trial(), bad_unchanged])["accepted"] is False
