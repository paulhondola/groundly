"""Comparison and acceptance-gate helpers for Groundly retrieval benchmarks."""

import argparse
import hashlib
import json
import math
import statistics
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

QUALITY_LIMITS: dict[str, float] = {
    "hit_exact@8": 0.920,
    "hit_within1@8": 0.960,
    "mrr_within1@8": 0.815,
}
COLD_INDEX_S_LIMIT = 264.77
PEAK_FOOTPRINT_MB_LIMIT = 9823.0


def complete_footprint_mb(
    samples: dict[int, float | None],
    *,
    physical: bool,
) -> float | None:
    """Sum physical footprint in MiB only when every live process has a valid positive sample."""
    if not physical or not samples:
        return None
    total = 0.0
    for value in samples.values():
        if value is None or not math.isfinite(value) or value <= 0.0:
            return None
        total += float(value)
    return total


def quality_passes(scores: dict[str, float]) -> bool:
    """Return True iff every Phase 5a retrieval quality metric meets its inclusive gate."""
    for metric, limit in QUALITY_LIMITS.items():
        value = scores.get(metric)
        if value is None or not math.isfinite(value) or value < limit:
            return False
    return True


def footprint_conclusive(
    *,
    physical: bool,
    complete_peak_mb: float | None,
    extraction_covered: bool,
) -> bool:
    """A footprint run is conclusive only with physical complete peaks covering extraction."""
    return (
        physical
        and extraction_covered
        and complete_peak_mb is not None
        and math.isfinite(complete_peak_mb)
        and complete_peak_mb > 0.0
    )


def query_ranks(
    labelled: list[dict[str, Any]],
    hits: list[list[tuple[Any, ...]]],
    k: int = 8,
) -> list[dict[str, Any]]:
    """Compute 1-based exact and within-1-page ranks for each labelled query."""
    ranks: list[dict[str, Any]] = []
    for index, (lab, got) in enumerate(zip(labelled, hits)):
        window = got[:k]
        target_file = lab["file"]
        target_page = lab["page"]
        exact_rank = next(
            (
                i
                for i, hit in enumerate(window, 1)
                if hit[0] == target_file and hit[1] is not None and hit[1] == target_page
            ),
            None,
        )
        within1_rank = next(
            (
                i
                for i, hit in enumerate(window, 1)
                if hit[0] == target_file and hit[1] is not None and abs(hit[1] - target_page) <= 1
            ),
            None,
        )
        ranks.append(
            {
                "index": index,
                "file": target_file,
                "page": target_page,
                "exact_rank": exact_rank,
                "within1_rank": within1_rank,
            }
        )
    return ranks


_LOSS_KEYS = (
    "missing_files",
    "failed_files",
    "lost_files",
    "dropped_files",
    "skipped_files",
    "integrity_errors",
)


def _query_digest(report: dict[str, Any]) -> str | None:
    digest = report.get("queries_digest")
    if isinstance(digest, str) and digest:
        return digest
    queries = report.get("queries")
    if isinstance(queries, str) and queries:
        qpath = Path(queries)
        if qpath.is_file():
            return hashlib.sha256(qpath.read_bytes()).hexdigest()
        return queries
    return None


def _check_integrity(report: dict[str, Any], role: str, reasons: list[str]) -> None:
    for key in _LOSS_KEYS:
        val = report.get(key)
        if isinstance(val, int) and val > 0:
            reasons.append(f"{role} has {key}={val}")
        elif isinstance(val, (list, dict)) and len(val) > 0:
            reasons.append(f"{role} has {len(val)} {key}")

    file_count = report.get("file_count") or report.get("input_files")
    indexed_files = report.get("indexed_files")
    if (
        isinstance(file_count, int)
        and isinstance(indexed_files, int)
        and indexed_files < file_count
    ):
        reasons.append(f"{role} indexed {indexed_files}/{file_count} files")

    job_counts = report.get("job_counts")
    if isinstance(job_counts, dict):
        total = job_counts.get("total", 0)
        by_state = job_counts.get("by_state", {})
        if not isinstance(total, int) or total < 1:
            reasons.append(f"{role} has no completed jobs (total={total})")
        if isinstance(by_state, dict):
            non_ok = {k: v for k, v in by_state.items() if k != "succeeded" and v}
            if non_ok:
                reasons.append(f"{role} has non-succeeded jobs: {non_ok}")
            if by_state.get("succeeded", 0) < 1:
                reasons.append(f"{role} has zero succeeded jobs")


def _rank_key(rank: Any) -> float:
    return float(rank) if isinstance(rank, int) else math.inf


def compare_dicts(ctrl: Mapping[str, Any], cand: Mapping[str, Any]) -> dict[str, object]:
    """Compare a candidate retrieval report dict against a Phase 4 control report dict."""
    reasons: list[str] = []

    ctrl_corpus = ctrl.get("corpus_digest")
    cand_corpus = cand.get("corpus_digest")
    if not ctrl_corpus or not cand_corpus or ctrl_corpus != cand_corpus:
        reasons.append(f"corpus_digest mismatch: control={ctrl_corpus!r} candidate={cand_corpus!r}")

    ctrl_qdigest = _query_digest(dict(ctrl))
    cand_qdigest = _query_digest(dict(cand))
    if not ctrl_qdigest or not cand_qdigest or ctrl_qdigest != cand_qdigest:
        reasons.append(
            f"queries digest mismatch: control={ctrl_qdigest!r} candidate={cand_qdigest!r}"
        )

    if ctrl.get("pins") != cand.get("pins"):
        reasons.append("model pins mismatch between control and candidate")

    if ctrl.get("k") != cand.get("k") or ctrl.get("rerank") != cand.get("rerank"):
        reasons.append("retrieval settings (k/rerank) mismatch between control and candidate")

    _check_integrity(dict(ctrl), "control", reasons)
    _check_integrity(dict(cand), "candidate", reasons)

    ctrl_fc = ctrl.get("file_count") or ctrl.get("input_files")
    cand_fc = cand.get("file_count") or cand.get("input_files")
    if ctrl_fc is not None and cand_fc is not None and ctrl_fc != cand_fc:
        reasons.append(f"file_count mismatch: control={ctrl_fc} candidate={cand_fc}")

    ctrl_ranks = ctrl.get("per_query_ranks", [])
    cand_ranks = cand.get("per_query_ranks", [])
    if not ctrl_ranks or len(ctrl_ranks) != len(cand_ranks):
        reasons.append(
            f"query count mismatch: control={len(ctrl_ranks)} candidate={len(cand_ranks)}"
        )
    else:
        if ctrl.get("query_count") != len(ctrl_ranks) or cand.get("query_count") != len(cand_ranks):
            reasons.append("query_count does not match per_query_ranks length")
        ctrl_order = [(r.get("index"), r.get("file"), r.get("page")) for r in ctrl_ranks]
        cand_order = [(r.get("index"), r.get("file"), r.get("page")) for r in cand_ranks]
        if ctrl_order != cand_order:
            reasons.append(
                "query order or target (file, page) mismatch between control and candidate"
            )

    ctrl_metrics: dict[str, float] = dict(ctrl.get("metrics", {}))
    cand_metrics: dict[str, float] = dict(cand.get("metrics", {}))
    quality_ok = quality_passes(cand_metrics)
    if not quality_ok:
        reasons.append(f"candidate metrics below gate {QUALITY_LIMITS}: {cand_metrics}")

    metric_deltas = {
        k: cand_metrics[k] - ctrl_metrics[k]
        for k in QUALITY_LIMITS
        if k in ctrl_metrics and k in cand_metrics
    }

    improved_queries: list[int] = []
    regressed_queries: list[int] = []
    changed_queries: list[dict[str, Any]] = []
    if len(ctrl_ranks) == len(cand_ranks):
        for c_item, n_item in zip(ctrl_ranks, cand_ranks):
            idx = int(c_item["index"])
            c_key = (_rank_key(c_item.get("within1_rank")), _rank_key(c_item.get("exact_rank")))
            n_key = (_rank_key(n_item.get("within1_rank")), _rank_key(n_item.get("exact_rank")))
            if n_key > c_key:
                regressed_queries.append(idx)
            elif n_key < c_key:
                improved_queries.append(idx)
            if c_item.get("exact_rank") != n_item.get("exact_rank") or c_item.get(
                "within1_rank"
            ) != n_item.get("within1_rank"):
                changed_queries.append(
                    {
                        "index": idx,
                        "file": c_item.get("file"),
                        "page": c_item.get("page"),
                        "control_exact_rank": c_item.get("exact_rank"),
                        "candidate_exact_rank": n_item.get("exact_rank"),
                        "control_within1_rank": c_item.get("within1_rank"),
                        "candidate_within1_rank": n_item.get("within1_rank"),
                    }
                )

    return {
        "accepted": len(reasons) == 0,
        "reasons": reasons,
        "quality_passed": quality_ok,
        "control_label": ctrl.get("label"),
        "candidate_label": cand.get("label"),
        "query_count": len(cand_ranks),
        "control_metrics": ctrl_metrics,
        "candidate_metrics": cand_metrics,
        "metric_deltas": metric_deltas,
        "improved_queries": improved_queries,
        "regressed_queries": regressed_queries,
        "changed_queries": changed_queries,
    }


def compare(control: Path, candidate: Path) -> dict[str, object]:
    """Compare a candidate retrieval report against a Phase 4 control report."""
    ctrl = json.loads(control.read_text())
    cand = json.loads(candidate.read_text())
    return compare_dicts(ctrl, cand)


def _finite_positive(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        fval = float(value)
        if math.isfinite(fval) and fval > 0.0:
            return fval
    return None


def _strict_nonneg_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _check_zero_extraction_hits(
    phase: Mapping[str, Any],
    label: str,
    reasons: list[str],
) -> bool:
    ok = True
    extractions = _strict_nonneg_int(phase.get("extractions"))
    child_calls = _strict_nonneg_int(phase.get("child_calls"))
    misses = _strict_nonneg_int(phase.get("cache_misses"))
    corrupt = _strict_nonneg_int(phase.get("cache_corrupt", 0))
    hits = _strict_nonneg_int(phase.get("cache_hits"))
    if extractions is None or extractions != 0:
        reasons.append(f"{label} performed extractions={phase.get('extractions')!r} (expected 0)")
        ok = False
    if child_calls is None or child_calls != 0:
        reasons.append(f"{label} performed child_calls={phase.get('child_calls')!r} (expected 0)")
        ok = False
    if misses is None or misses != 0:
        reasons.append(f"{label} had cache_misses={phase.get('cache_misses')!r} (expected 0)")
        ok = False
    if corrupt is None or corrupt != 0:
        reasons.append(f"{label} had cache_corrupt={phase.get('cache_corrupt')!r} (expected 0)")
        ok = False
    if hits is None or hits <= 0:
        reasons.append(f"{label} recorded cache_hits={phase.get('cache_hits')!r} (expected > 0)")
        ok = False
    return ok


def evaluate_trials(trials: list[dict[str, object]]) -> dict[str, object]:
    """Evaluate Phase 5a acceptance across >= 3 isolated, comparable trials."""
    reasons: list[str] = []
    if len(trials) < 3:
        reasons.append(f"fewer than 3 comparable trials: got {len(trials)}")

    cold_times: list[float] = []
    warm_times: list[float] = []
    unchanged_times: list[float] = []
    fixed_times: list[float] = []
    footprints: list[float] = []
    rss_values: list[float] = []
    p50_values: list[float] = []
    p95_values: list[float] = []
    metric_lists: dict[str, list[float]] = {k: [] for k in QUALITY_LIMITS}

    quality_all_ok = len(trials) > 0
    footprint_all_ok = len(trials) > 0
    warm_reuse_all_ok = len(trials) > 0
    fixed_reuse_all_ok = len(trials) > 0
    unchanged_zero_all_ok = len(trials) > 0
    warm_faster_all_ok = len(trials) > 0
    comparable_all_ok = len(trials) >= 3

    ref = trials[0] if trials else {}
    ref_corpus = ref.get("corpus_digest")
    ref_queries = _query_digest(dict(ref)) if trials else None
    ref_pins = ref.get("pins")
    ref_k = ref.get("k")
    ref_rerank = ref.get("rerank")
    ref_fc = ref.get("file_count") or ref.get("input_files")
    ref_ranks = ref.get("per_query_ranks")
    ref_order = (
        [(r.get("index"), r.get("file"), r.get("page")) for r in ref_ranks]
        if isinstance(ref_ranks, list) and ref_ranks
        else None
    )

    for idx, trial in enumerate(trials):
        role = f"trial[{idx}]"
        _check_integrity(dict(trial), role, reasons)

        t_corpus = trial.get("corpus_digest")
        t_queries = _query_digest(dict(trial))
        if not t_corpus or t_corpus != ref_corpus:
            reasons.append(f"{role} corpus_digest mismatch")
            comparable_all_ok = False
        if not t_queries or t_queries != ref_queries:
            reasons.append(f"{role} queries_digest mismatch")
            comparable_all_ok = False
        if not trial.get("pins") or trial.get("pins") != ref_pins:
            reasons.append(f"{role} pins mismatch")
            comparable_all_ok = False
        if trial.get("k") != ref_k or trial.get("rerank") != ref_rerank:
            reasons.append(f"{role} k/rerank mismatch")
            comparable_all_ok = False
        t_fc = trial.get("file_count") or trial.get("input_files")
        if t_fc != ref_fc:
            reasons.append(f"{role} file_count mismatch: {t_fc!r} != {ref_fc!r}")
            comparable_all_ok = False
        t_ranks = trial.get("per_query_ranks")
        if not isinstance(t_ranks, list) or not t_ranks:
            reasons.append(f"{role} missing or empty per_query_ranks")
            comparable_all_ok = False
        else:
            if trial.get("query_count") != len(t_ranks):
                reasons.append(f"{role} query_count does not match per_query_ranks")
                comparable_all_ok = False
            t_order = [(r.get("index"), r.get("file"), r.get("page")) for r in t_ranks]
            if ref_order is None or t_order != ref_order:
                reasons.append(f"{role} query order mismatch")
                comparable_all_ok = False

        t_metrics = trial.get("metrics")
        if not isinstance(t_metrics, Mapping) or not quality_passes(dict(t_metrics)):
            reasons.append(f"{role} metrics below gate {QUALITY_LIMITS}: {t_metrics!r}")
            quality_all_ok = False
        else:
            for metric_name in QUALITY_LIMITS:
                metric_lists[metric_name].append(float(t_metrics[metric_name]))

        cold_s = _finite_positive(trial.get("index_s"))
        if cold_s is None:
            reasons.append(f"{role} missing or invalid cold index_s={trial.get('index_s')!r}")
        else:
            cold_times.append(cold_s)

        rss_mb = _finite_positive(trial.get("peak_rss_mb"))
        if rss_mb is None:
            reasons.append(f"{role} missing or invalid peak_rss_mb={trial.get('peak_rss_mb')!r}")
        else:
            rss_values.append(rss_mb)

        p50 = _finite_positive(trial.get("p50_ms"))
        if p50 is None:
            reasons.append(f"{role} missing or invalid p50_ms={trial.get('p50_ms')!r}")
        else:
            p50_values.append(p50)
        p95 = _finite_positive(trial.get("p95_ms"))
        if p95 is None:
            reasons.append(f"{role} missing or invalid p95_ms={trial.get('p95_ms')!r}")
        else:
            p95_values.append(p95)

        mem_diag = trial.get("memory_diagnostics")
        if not isinstance(mem_diag, Mapping):
            reasons.append(f"{role} missing memory_diagnostics")
            footprint_all_ok = False
        else:
            physical = mem_diag.get("footprint_provenance") == "physical"
            extraction_covered = bool(mem_diag.get("extraction_covered"))
            inconclusive = bool(mem_diag.get("inconclusive", False))
            raw_complete = trial.get("complete_peak_footprint_mb")
            if raw_complete is None:
                raw_complete = mem_diag.get("complete_peak_footprint_mb")
            complete_peak = _finite_positive(raw_complete)
            if inconclusive or not footprint_conclusive(
                physical=physical,
                complete_peak_mb=complete_peak,
                extraction_covered=extraction_covered,
            ):
                reasons.append(
                    f"{role} incomplete or inconclusive footprint coverage "
                    f"(provenance={mem_diag.get('footprint_provenance')!r}, "
                    f"extraction_covered={extraction_covered}, "
                    f"complete_peak_footprint_mb={raw_complete!r}, "
                    f"inconclusive={inconclusive})"
                )
                footprint_all_ok = False
            else:
                assert complete_peak is not None
                footprints.append(complete_peak)

        warm = trial.get("warm")
        if not isinstance(warm, Mapping):
            reasons.append(f"{role} missing warm reconstruction record")
            warm_reuse_all_ok = False
            warm_faster_all_ok = False
        else:
            _check_integrity(dict(warm), f"{role}.warm", reasons)
            warm_s = _finite_positive(warm.get("index_s"))
            if warm_s is None:
                reasons.append(f"{role}.warm missing or invalid index_s={warm.get('index_s')!r}")
                warm_faster_all_ok = False
            else:
                warm_times.append(warm_s)
                if cold_s is not None and warm_s >= cold_s:
                    reasons.append(f"{role} warm time {warm_s:.2f}s >= cold time {cold_s:.2f}s")
                    warm_faster_all_ok = False
            if not _check_zero_extraction_hits(warm, f"{role}.warm", reasons):
                warm_reuse_all_ok = False
            warm_metrics = warm.get("metrics")
            if not isinstance(warm_metrics, Mapping) or not quality_passes(dict(warm_metrics)):
                reasons.append(
                    f"{role}.warm missing or failing metrics {QUALITY_LIMITS}: {warm_metrics!r}"
                )
                quality_all_ok = False
            for w_key in ("p50_ms", "p95_ms", "peak_rss_mb"):
                if _finite_positive(warm.get(w_key)) is None:
                    reasons.append(f"{role}.warm missing or invalid {w_key}={warm.get(w_key)!r}")

        unchanged = trial.get("unchanged")
        if not isinstance(unchanged, Mapping):
            reasons.append(f"{role} missing unchanged incremental indexing record")
            unchanged_zero_all_ok = False
        else:
            _check_integrity(dict(unchanged), f"{role}.unchanged", reasons)
            u_ext = _strict_nonneg_int(unchanged.get("extractions"))
            u_calls = _strict_nonneg_int(unchanged.get("child_calls"))
            u_emb = _strict_nonneg_int(unchanged.get("embeddings"))
            u_files = _strict_nonneg_int(unchanged.get("unchanged_files"))
            if u_ext is None or u_ext != 0:
                reasons.append(
                    f"{role}.unchanged performed extractions={unchanged.get('extractions')!r}"
                )
                unchanged_zero_all_ok = False
            if u_calls is None or u_calls != 0:
                reasons.append(
                    f"{role}.unchanged performed child_calls={unchanged.get('child_calls')!r}"
                )
                unchanged_zero_all_ok = False
            if u_emb is None or u_emb != 0:
                reasons.append(
                    f"{role}.unchanged performed embeddings={unchanged.get('embeddings')!r}"
                )
                unchanged_zero_all_ok = False
            expected_fc = (
                ref_fc if isinstance(ref_fc, int) and not isinstance(ref_fc, bool) else None
            )
            if (
                u_files is None
                or u_files <= 0
                or (expected_fc is not None and u_files != expected_fc)
            ):
                reasons.append(
                    f"{role}.unchanged recorded unchanged_files={unchanged.get('unchanged_files')!r}"
                    + (f" (expected {expected_fc})" if expected_fc is not None else "")
                )
                unchanged_zero_all_ok = False
            u_s = _finite_positive(unchanged.get("index_s"))
            if u_s is None:
                reasons.append(
                    f"{role}.unchanged missing or invalid index_s={unchanged.get('index_s')!r}"
                )
            else:
                unchanged_times.append(u_s)

        fixed = trial.get("fixed_rebuild")
        if not isinstance(fixed, Mapping):
            reasons.append(f"{role} missing fixed_rebuild record")
            fixed_reuse_all_ok = False
        else:
            if not _check_zero_extraction_hits(fixed, f"{role}.fixed_rebuild", reasons):
                fixed_reuse_all_ok = False
            f_s = _finite_positive(fixed.get("index_s"))
            if f_s is None:
                reasons.append(
                    f"{role}.fixed_rebuild missing or invalid index_s={fixed.get('index_s')!r}"
                )
            else:
                fixed_times.append(f_s)
            f_failed = _strict_nonneg_int(fixed.get("failed_files"))
            f_skipped = _strict_nonneg_int(fixed.get("skipped_files"))
            f_indexed = _strict_nonneg_int(fixed.get("indexed_files"))
            expected_fc = (
                ref_fc if isinstance(ref_fc, int) and not isinstance(ref_fc, bool) else None
            )
            if f_failed is None or f_failed != 0:
                reasons.append(
                    f"{role}.fixed_rebuild had failed_files={fixed.get('failed_files')!r}"
                )
            if f_skipped is None or f_skipped != 0:
                reasons.append(
                    f"{role}.fixed_rebuild had skipped_files={fixed.get('skipped_files')!r}"
                )
            if (
                f_indexed is None
                or f_indexed <= 0
                or (expected_fc is not None and f_indexed != expected_fc)
            ):
                reasons.append(
                    f"{role}.fixed_rebuild indexed_files={fixed.get('indexed_files')!r}"
                    + (f" (expected {expected_fc})" if expected_fc is not None else "")
                )
            if fixed.get("default_index_preserved") is not True:
                reasons.append(
                    f"{role}.fixed_rebuild default_index_preserved="
                    f"{fixed.get('default_index_preserved')!r}"
                )

    cold_median = statistics.median(cold_times) if cold_times else None
    warm_median = statistics.median(warm_times) if warm_times else None
    unchanged_median = statistics.median(unchanged_times) if unchanged_times else None
    fixed_median = statistics.median(fixed_times) if fixed_times else None
    footprint_median = statistics.median(footprints) if footprints else None
    rss_median = statistics.median(rss_values) if rss_values else None
    p50_median = statistics.median(p50_values) if p50_values else None
    p95_median = statistics.median(p95_values) if p95_values else None
    metric_medians = {name: statistics.median(vals) for name, vals in metric_lists.items() if vals}

    cold_time_ok = (
        len(cold_times) == len(trials)
        and cold_median is not None
        and cold_median <= COLD_INDEX_S_LIMIT
    )
    if cold_median is None or cold_median > COLD_INDEX_S_LIMIT:
        reasons.append(f"cold index median {cold_median} s exceeds limit {COLD_INDEX_S_LIMIT} s")

    footprint_limit_ok = (
        footprint_all_ok
        and len(footprints) == len(trials)
        and footprint_median is not None
        and footprint_median <= PEAK_FOOTPRINT_MB_LIMIT
    )
    if footprint_median is None or footprint_median > PEAK_FOOTPRINT_MB_LIMIT:
        reasons.append(
            f"peak footprint median {footprint_median} MB exceeds limit {PEAK_FOOTPRINT_MB_LIMIT} MB"
        )

    warm_median_faster = (
        warm_faster_all_ok
        and cold_median is not None
        and warm_median is not None
        and warm_median < cold_median
    )
    if cold_median is not None and warm_median is not None and warm_median >= cold_median:
        reasons.append(f"warm median {warm_median:.2f}s >= cold median {cold_median:.2f}s")

    quality_median_ok = quality_all_ok and quality_passes(metric_medians)

    medians: dict[str, object] = {
        **metric_medians,
        "cold_index_s": cold_median,
        "warm_index_s": warm_median,
        "unchanged_index_s": unchanged_median,
        "fixed_rebuild_index_s": fixed_median,
        "peak_footprint_mb": footprint_median,
        "peak_rss_mb": rss_median,
        "p50_ms": p50_median,
        "p95_ms": p95_median,
    }

    return {
        "accepted": len(reasons) == 0,
        "reasons": reasons,
        "trial_count": len(trials),
        "gates": {
            "comparable_trials_ge_3": comparable_all_ok,
            "quality": quality_median_ok,
            "cold_time": cold_time_ok,
            "peak_footprint": footprint_limit_ok,
            "footprint_coverage": footprint_all_ok,
            "warm_faster_than_cold": warm_median_faster,
            "warm_zero_extraction": warm_reuse_all_ok,
            "fixed_zero_extraction": fixed_reuse_all_ok,
            "unchanged_zero_work": unchanged_zero_all_ok,
        },
        "medians": medians,
    }


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m bench.retrieval.comparison")
    ap.add_argument("control", type=Path, help="Path to Phase 4 control JSON report")
    ap.add_argument("candidate", type=Path, help="Path to candidate JSON report")
    args = ap.parse_args(argv)

    report = compare(args.control, args.candidate)
    print(json.dumps(report, indent=2))
    sys.exit(0 if report["accepted"] else 1)


if __name__ == "__main__":
    main()
