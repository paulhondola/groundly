"""Comparison and acceptance-gate helpers for Groundly retrieval benchmarks."""

import argparse
import hashlib
import json
import math
import sys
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
    if isinstance(file_count, int) and isinstance(indexed_files, int) and indexed_files < file_count:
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


def compare(control: Path, candidate: Path) -> dict[str, object]:
    """Compare a candidate retrieval report against a Phase 4 control report."""
    ctrl = json.loads(control.read_text())
    cand = json.loads(candidate.read_text())
    reasons: list[str] = []

    ctrl_corpus = ctrl.get("corpus_digest")
    cand_corpus = cand.get("corpus_digest")
    if not ctrl_corpus or not cand_corpus or ctrl_corpus != cand_corpus:
        reasons.append(f"corpus_digest mismatch: control={ctrl_corpus!r} candidate={cand_corpus!r}")

    ctrl_qdigest = _query_digest(ctrl)
    cand_qdigest = _query_digest(cand)
    if not ctrl_qdigest or not cand_qdigest or ctrl_qdigest != cand_qdigest:
        reasons.append(f"queries digest mismatch: control={ctrl_qdigest!r} candidate={cand_qdigest!r}")

    if ctrl.get("pins") != cand.get("pins"):
        reasons.append("model pins mismatch between control and candidate")

    if ctrl.get("k") != cand.get("k") or ctrl.get("rerank") != cand.get("rerank"):
        reasons.append("retrieval settings (k/rerank) mismatch between control and candidate")

    _check_integrity(ctrl, "control", reasons)
    _check_integrity(cand, "candidate", reasons)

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
            reasons.append("query order or target (file, page) mismatch between control and candidate")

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
            if (
                c_item.get("exact_rank") != n_item.get("exact_rank")
                or c_item.get("within1_rank") != n_item.get("within1_rank")
            ):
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
