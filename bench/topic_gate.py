"""Phase 6a acceptance: the saved v1 topic maps go through the shipped topic gate with the real
models. Run as `uv run --locked python -m bench.topic_gate`; exits 1 unless every bound holds.

The maps and course materials stay on the student's machine (git ignores bench/reference)."""

import argparse
import asyncio
import json
import platform
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastmcp import Client as McpClient
from groundly_client import Client
from groundly_contracts.runtime import read_start

from bench.retrieval.run import (
    DEFAULT_QUERIES,
    RESULTS_DIR,
    _groundly_executable,
    _hardware_info,
    _index_facts,
    _prepare_models,
    _start_and_prepare,
    _stop_server,
    _temporary_groundly_home,
    add_preset_argument,
)

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "bench" / "reference"
COURSES = ("apd", "passc")
MINIMUM_PASSED = {"apd": 79, "passc": 47}
WARM_LIMIT_S = 40.0
CUTOFF, POOL = 1.0, 12  # the gate's own constants, restated so a drift shows as a disagreement


def _paths(tree: list[dict], parent: tuple[str, ...] = ()) -> list[tuple[tuple[str, ...], dict]]:
    """Every topic with its title path, each big topic followed by its subtopics."""
    found = []
    for topic in tree:
        path = (*parent, topic["title"])
        found.append((path, topic))
        found += _paths(topic.get("subtopics", []), path)
    return found


def _total(tree: list[dict]) -> int:
    return len(_paths(tree))


async def _submit(url: str, subject: str, tree: list[dict]) -> tuple[dict[str, Any], float]:
    async with McpClient(f"{url}/mcp", timeout=600) as mcp:
        started = time.perf_counter()
        result = await mcp.call_tool("submit_tree", {"subject": subject, "tree": tree})
        return result.structured_content, time.perf_counter() - started


def _separate(client: Client, subject: str, tree: list[dict]) -> dict[tuple[str, ...], bool]:
    """Whether each topic searched alone has an available hit at the cutoff or above."""
    decided = {}
    for path, topic in _paths(tree):
        query = f"{topic['title'].strip()}\n{topic['summary'].strip()}"
        hits = client.search(subject, query, k=POOL).hits
        decided[path] = any(h.available and h.score >= CUTOFF for h in hits)
    return decided


def _decision(result: dict) -> dict[str, Any]:
    """What the gate decided about a map, without a score or a time: two runs compare it."""
    return {
        "accepted": result["accepted"],
        "rejections": sorted([r["path"], r["reason"]] for r in result["rejections"]),
    }


def _searches(client: Client) -> dict[str, list[list[str]]]:
    """The handles each APD query returns, reranked and in fused order."""
    queries = [item["query"] for item in json.loads(DEFAULT_QUERIES.read_text())]
    return {
        name: [
            [h.handle for h in client.search("apd", q, k=8, rerank=rerank).hits] for q in queries
        ]
        for name, rerank in (("reranked", True), ("fused", False))
    }


def run(preset: str) -> tuple[dict[str, Any], bool]:
    maps = {n: json.loads((REFERENCE / "topic-maps" / f"{n}.json").read_text()) for n in COURSES}
    for name in COURSES:
        if not (REFERENCE / f"{name}-materials").is_dir():
            raise SystemExit(f"missing bench/reference/{name}-materials")
    groundly_bin = _groundly_executable()
    out: dict[str, Any] = {}
    try:
        _measure(groundly_bin, maps, out, preset)
    except OSError:
        # The temporary home can still be written to while the stopped server finishes; the
        # measurements are complete once `out` holds both foreign checks.
        if "passc_in_apd" not in out:
            raise
    return _judge(out)


def _measure(
    groundly_bin: str, maps: dict[str, list[dict]], out: dict[str, Any], preset: str
) -> None:
    with _temporary_groundly_home() as (home, env, port):
        _prepare_models(home)
        _start_and_prepare(groundly_bin, home, env, port)
        try:
            info = read_start()
            assert info is not None
            client = Client(info.url)
            out["preset"], out["index_bytes"] = preset, {}
            for name in COURSES:
                command = [groundly_bin, "index", name, str(REFERENCE / f"{name}-materials")]
                indexed = subprocess.run([*command, "--index", preset], env=env, check=False)
                if indexed.returncode != 0:
                    raise SystemExit(f"groundly index {name} failed")
                out["built_with"], out["index_bytes"][name] = _index_facts(home, name, preset)
            decisions = out["decisions"] = {}
            for name in COURSES:
                tree = maps[name]
                cold, cold_s = asyncio.run(_submit(info.url, name, tree))
                warm, warm_s = asyncio.run(_submit(info.url, name, tree))
                decisions[name] = {"cold": _decision(cold), "warm": _decision(warm)}
                rejected = {tuple(r["path"]) for r in warm["rejections"]}
                separate = _separate(client, name, tree) if name == "apd" else {}
                disagree = [
                    list(path)
                    for path, found in separate.items()
                    if found != (path not in rejected)
                ]
                out[name] = {
                    "topics": _total(tree),
                    "passed": _total(tree) - len(rejected),
                    "accepted": warm["accepted"],
                    "cold_s": cold_s,
                    "warm_s": warm_s,
                    "cold_rejections": len(cold["rejections"]),
                    "reasons": sorted({r["reason"] for r in warm["rejections"]}),
                    "rejections": warm["rejections"],
                    "separate_checked": len(separate),
                    "disagreements": disagree,
                }
                print(name, {k: v for k, v in out[name].items() if k != "rejections"}, flush=True)
            decisions["searches"] = _searches(client)
            for name, other in (("apd", "passc"), ("passc", "apd")):
                foreign, _ = asyncio.run(_submit(info.url, other, maps[name]))
                decisions[f"{name}_in_{other}"] = _decision(foreign)
                out[f"{name}_in_{other}"] = {
                    "topics": _total(maps[name]),
                    "accepted": foreign["accepted"],
                    "rejected": len(foreign["rejections"]),
                }
        finally:
            _stop_server(groundly_bin, env)


def _judge(out: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    failures = []
    for name, minimum in MINIMUM_PASSED.items():
        row = out[name]
        if row["passed"] < minimum:
            failures.append(f"{name}: {row['passed']} passed, needs {minimum}")
        if row["reasons"] not in ([], ["below_relevance_cutoff"]):
            failures.append(f"{name}: rejection reasons {row['reasons']}")
        if row["disagreements"]:
            failures.append(f"{name}: batched and separate decisions differ")
    for key in ("apd_in_passc", "passc_in_apd"):
        if out[key]["accepted"]:
            failures.append(f"{key}: the foreign map was accepted")
    if out["apd"]["warm_s"] >= WARM_LIMIT_S:
        failures.append(f"apd warm check took {out['apd']['warm_s']:.1f} s")
    out["failures"] = failures
    out["hardware"] = _hardware_info()
    out["platform"] = platform.platform()
    return out, not failures


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m bench.topic_gate")
    add_preset_argument(ap)
    preset = ap.parse_args(argv).preset
    result, ok = run(preset)
    print(f"{'course':<14}{'topics':>7}{'passed':>7}{'cold s':>8}{'warm s':>8}  reasons")
    for name in COURSES:
        r = result[name]
        print(
            f"{name:<14}{r['topics']:>7}{r['passed']:>7}{r['cold_s']:>8.1f}{r['warm_s']:>8.1f}"
            f"  {', '.join(r['reasons']) or '-'}"
        )
    for key in ("apd_in_passc", "passc_in_apd"):
        r = result[key]
        print(f"{key:<14}{r['topics']:>7}  accepted={r['accepted']} rejected={r['rejected']}")
    print(f"separate searches checked for apd: {result['apd']['separate_checked']}")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS_DIR / f"{stamp}-{preset}-topic-gate.json"
    path.write_text(json.dumps(result, indent=2, default=str) + "\n")
    print(f"results written: {path}")
    for failure in result["failures"]:
        print(f"FAIL {failure}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
