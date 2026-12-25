"""Phase 5b1 acceptance item 23: search returns what it did before the phase, and leaving files out
costs little. The APD materials stay on the student's machine (git ignores bench/reference).

`record` and `compare` ask a running server that has the course `apd`, with plain httpx, because
the server before this phase answers in a shape the current client refuses:

    python -m bench.acceptance.current_files record --out FILE --url URL
    python -m bench.acceptance.current_files compare --base FILE --url URL

`timing` starts and stops its own server on a temporary home that already holds `apd` and the
models, and adds a second course whose outcomes it deletes:

    python -m bench.acceptance.current_files timing --home HOME
"""

import argparse
import json
import os
import sqlite3
import statistics
import subprocess
import time
from pathlib import Path

import httpx

from bench.retrieval.run import (
    DEFAULT_CORPUS,
    DEFAULT_QUERIES,
    _free_port,
    _groundly_executable,
    _stop_server,
    validate_corpus,
)

SUBJECT = "apd"
LEFT_OUT = "left-out"
K = 8
WAITING = 100
ROUNDS = 5
LIMIT = 1.10


def _queries() -> list[str]:
    return [item["query"] for item in json.loads(DEFAULT_QUERIES.read_text())]


def _search(http: httpx.Client, subject: str, query: str) -> list[dict]:
    reply = http.get(f"/api/subjects/{subject}/search", params={"q": query, "k": K})
    reply.raise_for_status()
    return reply.json()["hits"]


def _waiting(http: httpx.Client, subject: str) -> int:
    reply = http.get("/api/subjects")
    reply.raise_for_status()
    (info,) = [s for s in reply.json()["subjects"] if s["name"] == subject]
    return info.get("waiting", 0)  # the server before this phase counts nothing


def _ranked(http: httpx.Client) -> list[dict]:
    ranked = []
    for query in _queries():
        hits = [[h["handle"], h["score"]] for h in _search(http, SUBJECT, query)]
        if not hits:
            raise SystemExit(f"query {len(ranked) + 1} found nothing")
        ranked.append({"query": query, "hits": hits})
    return ranked


def record(url: str, out: Path) -> None:
    with httpx.Client(base_url=url, timeout=600) as http:
        ranked = _ranked(http)
    out.write_text(json.dumps(ranked, indent=1) + "\n")
    print(f"recorded {len(ranked)} queries, {sum(len(r['hits']) for r in ranked)} hits")


def compare(url: str, base: Path) -> None:
    recorded = json.loads(base.read_text())
    with httpx.Client(base_url=url, timeout=600) as http:
        if waiting := _waiting(http, SUBJECT):
            raise SystemExit(f"{waiting} files of {SUBJECT} are waiting: nothing may be left out")
        ranked = _ranked(http)
    if len(recorded) != len(ranked):
        raise SystemExit(f"{len(recorded)} queries recorded, {len(ranked)} asked")
    drift = 0.0
    for n, (before, now) in enumerate(zip(recorded, ranked), 1):
        old = [handle for handle, _ in before["hits"]]
        new = [handle for handle, _ in now["hits"]]
        if before["query"] != now["query"] or old != new:
            raise SystemExit(f"query {n} differs\nbase: {old}\nnow:  {new}")
        drift = max(drift, *(abs(a - b) for (_, a), (_, b) in zip(before["hits"], now["hits"])))
    print(f"{len(ranked)} queries: the same handles in the same order")
    print(f"largest score difference: {drift:.6g}")


def _leave_files_out(home: Path) -> set[str]:
    """Delete the outcomes of every second indexed file by path, so they spread over the course."""
    db = sqlite3.connect(home / "subjects" / LEFT_OUT / "subject.db")
    try:
        indexed = db.execute(
            "SELECT m.id, m.relative_path, o.chunks FROM materials m JOIN index_outcomes o "
            "ON o.material_id = m.id AND o.representation = 'default' AND o.sha256 = m.sha256 "
            "WHERE o.status = 'indexed' ORDER BY m.relative_path"
        ).fetchall()
        chosen = indexed[::2][:WAITING]
        if len(chosen) != WAITING:
            raise SystemExit(f"only {len(chosen)} of {len(indexed)} indexed files to leave out")
        with db:
            db.executemany(
                "DELETE FROM index_outcomes WHERE material_id = ? AND representation = 'default'",
                [(row[0],) for row in chosen],
            )
    finally:
        db.close()
    passages = sum(row[2] for row in indexed)
    print(
        f"leaving out {len(chosen)} of {len(indexed)} indexed files, "
        f"{sum(row[2] for row in chosen)} of {passages} passages"
    )
    return {row[1] for row in chosen}


def timing(home: Path) -> None:
    validate_corpus(DEFAULT_CORPUS)
    port = _free_port()
    os.environ["GROUNDLY_HOME"] = str(home.resolve())
    os.environ["GROUNDLY_PORT"] = str(port)
    env = dict(os.environ)
    env.pop("GROUNDLY_RAG_EMBEDDER", None)
    groundly = _groundly_executable()
    running = False

    def start() -> None:
        nonlocal running
        subprocess.run([groundly, "start"], env=env, check=True)
        running = True

    def stop() -> None:
        nonlocal running
        _stop_server(groundly, env)
        running = False

    try:
        start()
        subprocess.run([groundly, "index", LEFT_OUT, str(DEFAULT_CORPUS)], env=env, check=True)
        stop()
        left_out = _leave_files_out(home)
        start()
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=600) as http:
            for subject, expected in ((SUBJECT, 0), (LEFT_OUT, WAITING)):
                if (found := _waiting(http, subject)) != expected:
                    raise SystemExit(f"{subject}: {found} files waiting, expected {expected}")
            times: dict[str, list[float]] = {SUBJECT: [], LEFT_OUT: []}
            queries = _queries()
            for round_ in range(ROUNDS + 1):
                order = [SUBJECT, LEFT_OUT] if round_ % 2 else [LEFT_OUT, SUBJECT]
                for subject in order:
                    for query in queries:
                        started = time.perf_counter()
                        hits = _search(http, subject, query)
                        elapsed = (time.perf_counter() - started) * 1000
                        if subject == LEFT_OUT and any(
                            h["relative_path"] in left_out for h in hits
                        ):
                            raise SystemExit("a hit came from a file that is left out")
                        if round_:  # the first round is not counted
                            times[subject].append(elapsed)
    finally:
        if running:
            stop()

    none, some = statistics.median(times[SUBJECT]), statistics.median(times[LEFT_OUT])
    print(f"median search, none left out: {none:.1f} ms ({len(times[SUBJECT])} searches)")
    print(f"median search, {WAITING} files left out: {some:.1f} ms ({len(times[LEFT_OUT])})")
    print(f"ratio: {some / none:.3f} (bound {LIMIT:.2f})")
    if some > none * LIMIT:
        raise SystemExit("leaving files out costs more than the bound")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for name, flag in (("record", "--out"), ("compare", "--base")):
        mode = modes.add_parser(name)
        mode.add_argument(flag, type=Path, required=True)
        mode.add_argument("--url", required=True)
    modes.add_parser("timing").add_argument("--home", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "record":
        record(args.url, args.out)
    elif args.mode == "compare":
        compare(args.url, args.base)
    else:
        timing(args.home)


if __name__ == "__main__":
    main()
