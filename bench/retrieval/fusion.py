"""`search-fusion`'s comparison: every fusion method on the labelled APD queries, with the real
models. Run as `uv run --locked python -m bench.retrieval.fusion`, with nothing else using the
GPU. It exits 0 whatever the methods score: a loss is a result.

The methods come from the search reply, so this script knows the baseline's name only."""

import json
import random
import statistics
import subprocess
from datetime import UTC, datetime
from math import comb
from time import perf_counter
from typing import Any

from groundly_client import Client
from groundly_contracts.api import SearchResult
from groundly_contracts.runtime import read_start

from bench.colab import _git
from bench.retrieval.comparison import query_ranks
from bench.retrieval.run import (
    DEFAULT_CORPUS,
    DEFAULT_QUERIES,
    RESULTS_DIR,
    ROOT,
    _groundly_executable,
    _hardware_info,
    _percentile,
    _pinned_models,
    _start_and_prepare,
    _stop_server,
    _temporary_groundly_home,
    metrics,
    validate_corpus,
)
from bench.topic_gate import _prepare_models

BASELINE = "rrf"
SUBJECT = "apd"
FUSED = 50  # places of the fused list that the main measure reads
POOL = 12  # results asked for with reranking: the reranker's whole pool
TOP = 8
ROUNDS = 5  # timed rounds, after one that isn't counted
RESAMPLES = 10_000
LEVEL = 0.05  # a sign test at or above this tells the methods apart in neither direction


def methods_of(result: SearchResult) -> list[str]:
    """The method an explained search used, then every other one its explanation names."""
    if not result.explain:
        raise SystemExit("the explained search found nothing, so nothing names the methods")
    methods = [result.settings.fusion, *result.explain[0].other_methods]
    if BASELINE not in methods:
        raise SystemExit(f"no method {BASELINE} to compare with, only: {', '.join(methods)}")
    return methods


def reciprocal(labelled: list[dict], hits: list[list[tuple[str, int | None]]]) -> list[float]:
    """For each query, 1 divided by the place of the first passage from the right file within
    one page of the labelled one, or 0 without one."""
    ranks = query_ranks(labelled, hits, k=FUSED)
    return [1 / r["within1_rank"] if r["within1_rank"] else 0.0 for r in ranks]


def sign_test(better: int, worse: int) -> float:
    """Two-sided exact p of this split if both directions were as likely. Equal queries don't
    count."""
    n = better + worse
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(better, worse) + 1)) / 2**n)


def against(base: list[float], other: list[float]) -> dict[str, Any]:
    """`other` minus `base`, query by query: the mean, its 95% interval and what they say."""
    changes = [o - b for b, o in zip(base, other, strict=True)]
    rng = random.Random(0)
    means = [statistics.fmean(rng.choices(changes, k=len(changes))) for _ in range(RESAMPLES)]
    difference = statistics.fmean(changes)
    better = sum(change > 0 for change in changes)
    worse = sum(change < 0 for change in changes)
    p = sign_test(better, worse)
    if p >= LEVEL:
        verdict = f"not distinguishable on {len(changes)} queries"
    elif better > worse:
        verdict = "better" if difference > 0 else "mixed: more queries better, but a lower mean"
    else:
        verdict = "worse" if difference < 0 else "mixed: more queries worse, but a higher mean"
    return {
        "difference": difference,
        "interval": [_percentile(means, 0.025), _percentile(means, 0.975)],
        "better": better,
        "worse": worse,
        "equal": len(changes) - better - worse,
        "p": p,
        "verdict": verdict,
    }


def _search(client: Client, method: str, query: str, **options: Any) -> tuple[SearchResult, float]:
    """A search under `method`'s profile, and its milliseconds. A reply that used another method
    stops the run."""
    started = perf_counter()
    result = client.search(SUBJECT, query, profile=method, **options)
    elapsed = (perf_counter() - started) * 1000
    if result.settings.fusion != method:
        raise SystemExit(f"a search under profile {method} used {result.settings.fusion}")
    return result, elapsed


def _measure(client: Client, labelled: list[dict]) -> dict[str, Any]:
    queries = [item["query"] for item in labelled]
    methods = methods_of(client.search(SUBJECT, queries[0], explain=True))
    rows: dict[str, dict[str, Any]] = {}
    for method in methods:
        fused = [_search(client, method, q, k=FUSED, rerank=False)[0] for q in queries]
        reranked = [_search(client, method, q, k=POOL)[0] for q in queries]
        places = [[(h.relative_path, h.page) for h in r.hits] for r in fused]
        first = [[(h.relative_path, h.page) for h in r.hits[:TOP]] for r in reranked]
        main = reciprocal(labelled, places)
        rows[method] = {
            "settings": {
                "fused": fused[0].settings.model_dump(),
                "reranked": reranked[0].settings.model_dump(),
            },
            "main": statistics.fmean(main),
            **metrics(labelled, first, k=TOP),
            "per_query": main,
            "per_query_reranked": reciprocal(labelled, first),
            "handles": [[h.handle for h in r.hits] for r in reranked],
        }

    times: dict[str, list[float]] = {method: [] for method in methods}
    for round_ in range(ROUNDS + 1):
        for i, query in enumerate(queries):
            # Each method goes first in turn, so none always runs right after the query changes.
            turn = (round_ + i) % len(methods)
            for method in methods[turn:] + methods[:turn]:
                _, elapsed = _search(client, method, query, k=TOP, rerank=False)
                if round_:
                    times[method].append(elapsed)
    for method, row in rows.items():
        row["median_ms"] = _percentile(times[method], 0.5)
        row["timed"] = len(times[method])

    comparisons = {}
    for method in methods:
        if method == BASELINE:
            continue
        pairs = zip(rows[BASELINE]["handles"], rows[method]["handles"], strict=True)
        shared = [len(set(base) & set(other)) for base, other in pairs]
        comparisons[method] = {
            **against(rows[BASELINE]["per_query"], rows[method]["per_query"]),
            "shared_mean": statistics.fmean(shared),
            "shared_lowest": min(shared),
        }
    return {"methods": rows, "against": comparisons}


def table(result: dict[str, Any]) -> str:
    """The figures in Markdown: no query, file name or text."""
    measures = (
        "| Method | Main measure | Exact page @8 | Within one page @8 | Measure @8, reranked "
        "| Median ms |"
    )
    lines = [measures, "| --- " * 6 + "|"]
    for name, row in result["methods"].items():
        lines.append(
            f"| {name} | {row['main']:.3f} | {row['hit_exact@8']:.3f} | "
            f"{row['hit_within1@8']:.3f} | {row['mrr_within1@8']:.3f} | {row['median_ms']:.1f} |"
        )
    differences = (
        f"| Against {BASELINE} | Difference | 95% interval | Better | Worse | Equal "
        f"| Sign test p | Verdict | Shared of {POOL}, mean | Shared, lowest |"
    )
    lines += ["", differences, "| --- " * 10 + "|"]
    for name, row in result["against"].items():
        low, high = row["interval"]
        lines.append(
            f"| {name} | {row['difference']:+.3f} | {low:+.3f} to {high:+.3f} | {row['better']} | "
            f"{row['worse']} | {row['equal']} | {row['p']:.3g} | {row['verdict']} | "
            f"{row['shared_mean']:.1f} | {row['shared_lowest']} |"
        )
    return "\n".join(lines)


def _report(result: dict[str, Any]) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = RESULTS_DIR / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-fusion.json"
    path.write_text(json.dumps(result, indent=2) + "\n")
    changed = "" if result["clean"] else ", with uncommitted changes"
    print(table(result))
    print(f"\n{SUBJECT} only, {result['queries']} queries, commit {result['commit']}{changed}")
    print(f"results written: {path}")


def main() -> None:
    digest = validate_corpus(DEFAULT_CORPUS)
    # Read before the run: it says what was measured, not what the checkout became.
    checkout = {
        "commit": _git(ROOT, "rev-parse", "HEAD"),
        "clean": not _git(ROOT, "status", "--porcelain"),
    }
    labelled = json.loads(DEFAULT_QUERIES.read_text())
    groundly_bin = _groundly_executable()
    with _temporary_groundly_home() as (home, env, port):
        _prepare_models(home)
        try:
            _start_and_prepare(groundly_bin, home, env, port)
            indexed = subprocess.run(
                [groundly_bin, "index", SUBJECT, str(DEFAULT_CORPUS)], env=env, check=False
            )
            if indexed.returncode != 0:
                raise SystemExit(f"groundly index {SUBJECT} failed")
            info = read_start()
            assert info is not None
            result = {
                "course": SUBJECT,
                "queries": len(labelled),
                **checkout,
                "corpus_digest": digest,
                "models": _pinned_models(),
                "hardware": _hardware_info(),
                **_measure(Client(info.url), labelled),
            }
            # Before the server stops: a failing shutdown can't lose the measurement.
            _report(result)
        finally:
            if read_start() is not None:
                _stop_server(groundly_bin, env)


if __name__ == "__main__":
    main()
