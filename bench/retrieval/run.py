"""Retrieval bench B: drives Groundly v2 end-to-end against v1's apd baseline."""

import argparse
import contextlib
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import psutil
from groundly_client import Client
from groundly_contracts.runtime import read_start

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_QUERIES = ROOT / "bench" / "retrieval" / "queries" / "apd.json"
DEFAULT_CORPUS = ROOT / "bench" / "reference" / "apd-materials"
RESULTS_DIR = ROOT / "bench" / "results"
EXPECTED_APD_DIGEST = "3c11d58782adce682cc97bcc0924317801e058d6d12a70596763ad10ed51aaa5"

SUBJECT = "bench"
SOURCE_NAME = "apd-materials"
K = 8
RSS_INTERVAL_S = 0.5

V1_BASELINE = {
    "hit_exact@8": 0.94,
    "hit_within1@8": 0.98,
    "mrr_within1@8": 0.835,
    "p50_ms": 920.0,
    "p95_ms": 1304.0,
    "index_s": 259.5,
    "peak_rss_mb": 3649.0,
}


def metrics(labelled: list[dict], hits: list[list[tuple]], k: int = 8) -> dict[str, float]:
    """Hits are (relative_path, page) or (relative_path, page, score)."""
    exact = within1 = mrr = 0.0
    for lab, got in zip(labelled, hits):
        got = got[:k]
        same_file = [(h[0] == lab["file"], h[1]) for h in got]
        exact += any(ok and p is not None and p == lab["page"] for ok, p in same_file)
        rank = next(
            (
                i
                for i, (ok, p) in enumerate(same_file, 1)
                if ok and p is not None and abs(p - lab["page"]) <= 1
            ),
            None,
        )
        within1 += rank is not None
        mrr += 1 / rank if rank else 0.0
    n = len(labelled)
    return {
        f"hit_exact@{k}": exact / n,
        f"hit_within1@{k}": within1 / n,
        f"mrr_within1@{k}": mrr / n,
    }


def corpus_digest(corpus: Path) -> str:
    """Compute the SHA-256 manifest digest matching docs/v2/baseline.md."""
    lines = []
    for path in sorted(
        (p for p in corpus.rglob("*") if p.is_file()),
        key=lambda p: f"./{p.relative_to(corpus).as_posix()}".encode(),
    ):
        rel = f"./{path.relative_to(corpus).as_posix()}"
        file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{file_hash}  {rel}\n")
    return hashlib.sha256("".join(lines).encode()).hexdigest()


def validate_corpus(corpus: Path) -> str:
    """Verify corpus exists and matches baseline.md's digest."""
    if not corpus.is_dir():
        raise SystemExit(f"corpus directory missing: {corpus}")
    digest = corpus_digest(corpus)
    if digest != EXPECTED_APD_DIGEST:
        raise SystemExit(
            f"corpus digest mismatch for {corpus}: got {digest}, expected {EXPECTED_APD_DIGEST}"
        )
    return digest


_MB = 1024 * 1024
_RUSAGE_INFO_V4 = 4
_PHYS_FOOTPRINT_INDEX = 9


def _load_libproc() -> ctypes.CDLL | None:
    if sys.platform != "darwin":
        return None
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    lib.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    lib.proc_pid_rusage.restype = ctypes.c_int
    return lib


_LIBPROC = _load_libproc()


def _parse_ps_tree(ps_output: str, root_pid: int) -> tuple[list[int], dict[int, int]]:
    children: dict[int, list[int]] = {}
    rss_kb: dict[int, int] = {}
    for line in ps_output.splitlines():
        parts = line.split()
        if len(parts) != 3:
            continue
        try:
            pid, ppid, rss = int(parts[0]), int(parts[1]), int(parts[2])
        except ValueError:
            continue
        rss_kb[pid] = rss
        children.setdefault(ppid, []).append(pid)
    if root_pid not in rss_kb:
        return [], rss_kb
    seen: set[int] = set()
    order: list[int] = []
    stack = [root_pid]
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        order.append(pid)
        stack.extend(children.get(pid, ()))
    return order, rss_kb


def parse_ps_tree_rss_mb(ps_output: str, root_pid: int) -> float | None:
    """Sum RSS in MiB of `root_pid` and all descendants from `ps -A -o pid=,ppid=,rss=`."""
    pids, rss_kb = _parse_ps_tree(ps_output, root_pid)
    if not pids:
        return None
    return sum(rss_kb.get(pid, 0) for pid in pids) / 1024.0


def parse_ps_tree_footprint_mb(
    ps_output: str,
    root_pid: int,
    pid_footprint_mb: Callable[[int], float | None],
) -> float | None:
    """Sum physical footprint in MiB across `root_pid` and all descendants."""
    pids, _rss_kb = _parse_ps_tree(ps_output, root_pid)
    if not pids:
        return None
    total = 0.0
    measured = 0
    for pid in pids:
        mb = pid_footprint_mb(pid)
        if mb is not None:
            total += mb
            measured += 1
    return None if measured == 0 else total


def _pid_footprint_mb(pid: int) -> float | None:
    if pid <= 0:
        return None
    if _LIBPROC is not None:
        info = (ctypes.c_uint64 * 64)()
        if _LIBPROC.proc_pid_rusage(pid, _RUSAGE_INFO_V4, ctypes.byref(info)) != 0:
            return None
        return float(info[_PHYS_FOOTPRINT_INDEX]) / _MB
    try:
        return float(psutil.Process(pid).memory_info().rss) / _MB
    except psutil.Error:
        return None


def _sample_tree_memory_mb(root_pid: int) -> tuple[float | None, float | None]:
    try:
        res = subprocess.run(
            ["ps", "-A", "-o", "pid=,ppid=,rss="],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, None
    if res.returncode != 0:
        return None, None
    rss_mb = parse_ps_tree_rss_mb(res.stdout, root_pid)
    footprint_mb = parse_ps_tree_footprint_mb(res.stdout, root_pid, _pid_footprint_mb)
    return rss_mb, footprint_mb


class MemorySampler:
    """Sample Core and descendant RSS and footprint every `interval` seconds while indexing."""

    def __init__(
        self,
        root_pid: int,
        interval: float = RSS_INTERVAL_S,
        sample_fn: Callable[[int], tuple[float | None, float | None]] | None = None,
    ) -> None:
        self._root_pid = root_pid
        self._interval = interval
        self._sample_fn = sample_fn or _sample_tree_memory_mb
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self.peak_rss_mb: float = 0.0
        self.peak_footprint_mb: float = 0.0

    def sample_once(self) -> tuple[float | None, float | None]:
        """Take one memory sample and keep the maximum RSS and physical footprint observed."""
        rss_mb, footprint_mb = self._sample_fn(self._root_pid)
        if rss_mb is not None and rss_mb > self.peak_rss_mb:
            self.peak_rss_mb = rss_mb
        if footprint_mb is not None and footprint_mb > self.peak_footprint_mb:
            self.peak_footprint_mb = footprint_mb
        return rss_mb, footprint_mb

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.sample_once()
            self._stop.wait(self._interval)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> tuple[float, float]:
        self._stop.set()
        self._thread.join()
        return self.peak_rss_mb, self.peak_footprint_mb


def _percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    frac = pos - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def _groundly_executable() -> str:
    candidate = Path(sys.executable).parent / "groundly"
    if candidate.is_file():
        return str(candidate)
    found = shutil.which("groundly")
    if found:
        return found
    raise SystemExit("could not locate `groundly` executable in the active environment")


@contextlib.contextmanager
def _temporary_groundly_home() -> Iterator[tuple[Path, dict[str, str]]]:
    prev = os.environ.get("GROUNDLY_HOME")
    with tempfile.TemporaryDirectory(prefix="groundly-bench-") as tmp:
        home = Path(tmp)
        env = {**os.environ, "GROUNDLY_HOME": str(home)}
        env.pop("GROUNDLY_RAG_EMBEDDER", None)
        os.environ["GROUNDLY_HOME"] = str(home)
        try:
            yield home, env
        finally:
            if prev is None:
                os.environ.pop("GROUNDLY_HOME", None)
            else:
                os.environ["GROUNDLY_HOME"] = prev


def _print_comparison(label: str, summary: dict[str, float]) -> None:
    rows = [
        ("hit_exact@8", f"{summary['hit_exact@8']:.3f}", f"{V1_BASELINE['hit_exact@8']:.3f}"),
        (
            "hit_within1@8",
            f"{summary['hit_within1@8']:.3f}",
            f"{V1_BASELINE['hit_within1@8']:.3f}",
        ),
        (
            "mrr_within1@8",
            f"{summary['mrr_within1@8']:.3f}",
            f"{V1_BASELINE['mrr_within1@8']:.3f}",
        ),
        ("p50 ms", f"{summary['p50_ms']:.1f}", f"{V1_BASELINE['p50_ms']:.1f}"),
        ("p95 ms", f"{summary['p95_ms']:.1f}", f"{V1_BASELINE['p95_ms']:.1f}"),
        ("index s", f"{summary['index_s']:.1f}", f"{V1_BASELINE['index_s']:.1f}"),
        ("peak RSS MB", f"{summary['peak_rss_mb']:.0f}", f"{V1_BASELINE['peak_rss_mb']:.0f}"),
        ("peak foot MB", f"{summary['peak_footprint_mb']:.0f}", "-"),
    ]
    print(f"\n{'Metric':<16} {label:>12} {'v1 baseline':>12}")
    print("-" * 42)
    for name, v2_val, v1_val in rows:
        print(f"{name:<16} {v2_val:>12} {v1_val:>12}")


def _dump_logs(home: Path) -> None:
    for name in ("server.log", "rag.log"):
        log_path = home / "logs" / name
        if log_path.is_file():
            tail = log_path.read_text(errors="replace").splitlines()[-30:]
            if tail:
                print(f"\n--- {name} (last {len(tail)} lines) ---", file=sys.stderr)
                print("\n".join(tail), file=sys.stderr)


def run_bench(
    *,
    label: str,
    queries_path: Path,
    corpus: Path,
    no_rerank: bool = False,
) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", label):
        raise SystemExit(f"invalid --label {label!r}: use letters, digits, '.', '_' or '-'")
    if not queries_path.is_file():
        raise SystemExit(f"queries file missing: {queries_path}")
    labelled = json.loads(queries_path.read_text())
    if not isinstance(labelled, list) or not labelled:
        raise SystemExit(f"no queries in {queries_path}")
    digest = validate_corpus(corpus)
    groundly_bin = _groundly_executable()

    with _temporary_groundly_home() as (home, env):
        started = subprocess.run([groundly_bin, "start"], env=env, check=False)
        if started.returncode != 0:
            _dump_logs(home)
            raise SystemExit(f"groundly start failed with exit code {started.returncode}")
        stopped = False
        try:
            start_info = read_start()
            if start_info is None:
                _dump_logs(home)
                raise SystemExit("Core started but start.json is missing or unreadable")

            # Pre-install models (or honor GROUNDLY_MODELS_DIR) before timing indexing.
            installed = subprocess.run([groundly_bin, "models", "install"], env=env, check=False)
            if installed.returncode != 0:
                _dump_logs(home)
                raise SystemExit(
                    f"groundly models install failed with exit code {installed.returncode}"
                )

            sampler = MemorySampler(start_info.pid)
            t_index = time.perf_counter()
            sampler.start()
            try:
                indexed = subprocess.run(
                    [groundly_bin, "index", SUBJECT, str(corpus.resolve()), "--name", SOURCE_NAME],
                    env=env,
                    check=False,
                )
            finally:
                peak_rss_mb, peak_footprint_mb = sampler.stop()
            index_s = time.perf_counter() - t_index
            if indexed.returncode != 0:
                _dump_logs(home)
                raise SystemExit(f"groundly index failed with exit code {indexed.returncode}")

            client = Client()
            rerank = not no_rerank

            t_load = time.perf_counter()
            client.search(SUBJECT, labelled[0]["query"], k=K, rerank=rerank)
            load_s = time.perf_counter() - t_load

            hits: list[list[tuple[str, int | None, float]]] = []
            latencies_ms: list[float] = []
            for item in labelled:
                t_q = time.perf_counter()
                result = client.search(SUBJECT, item["query"], k=K, rerank=rerank)
                latencies_ms.append((time.perf_counter() - t_q) * 1000.0)
                hits.append([(h.relative_path, h.page, h.score) for h in result.hits])

            stop_res = subprocess.run([groundly_bin, "stop"], env=env, check=False)
            if stop_res.returncode != 0:
                raise SystemExit(f"groundly stop failed with exit code {stop_res.returncode}")
            stopped = True
        finally:
            if not stopped:
                subprocess.run([groundly_bin, "stop"], env=env, check=False)

    scored = metrics(labelled, hits, k=K)
    p50_ms = _percentile(latencies_ms, 0.50)
    p95_ms = _percentile(latencies_ms, 0.95)
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = RESULTS_DIR / f"{ts}-{label}.json"
    payload = {
        "label": label,
        "timestamp": ts,
        "corpus": str(corpus),
        "corpus_digest": digest,
        "queries": str(queries_path),
        "query_count": len(labelled),
        "k": K,
        "rerank": not no_rerank,
        "metrics": scored,
        "p50_ms": p50_ms,
        "p95_ms": p95_ms,
        "load_s": load_s,
        "index_s": index_s,
        "peak_rss_mb": peak_rss_mb,
        "peak_footprint_mb": peak_footprint_mb,
        "latencies_ms": latencies_ms,
        "hits": hits,
    }
    out_path.write_text(json.dumps(payload, indent=2) + "\n")

    summary = {
        **scored,
        "p50_ms": p50_ms,
        "p95_ms": p95_ms,
        "index_s": index_s,
        "peak_rss_mb": peak_rss_mb,
        "peak_footprint_mb": peak_footprint_mb,
    }
    _print_comparison(label, summary)
    print(f"\nresults written: {out_path}")
    return out_path


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m bench.retrieval.run")
    ap.add_argument("--label", required=True, help="Label for this bench run")
    ap.add_argument("--no-rerank", action="store_true", help="Disable cross-encoder reranking")
    ap.add_argument("--queries", type=Path, default=DEFAULT_QUERIES)
    ap.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    args = ap.parse_args(argv)
    run_bench(
        label=args.label,
        queries_path=args.queries,
        corpus=args.corpus,
        no_rerank=args.no_rerank,
    )


if __name__ == "__main__":
    main()
