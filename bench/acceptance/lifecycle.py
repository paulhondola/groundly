"""Acceptance item 6: lifecycle timing, memory, search latency, and model disk measurements."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from groundly_client import Client
from groundly_contracts.api import Status

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_CORPUS = ROOT / "tests" / "fixtures" / "corpus"

RAG_IDLE_SECONDS = 25
EMBEDDER_IDLE_SECONDS = 12
RERANKER_IDLE_SECONDS = 3
RECLAIM_WAIT_SECONDS = 5.0
WARM_RUNS = 20
FINISHED_STATES = ("succeeded", "failed", "interrupted", "cancelled")

WARM_QUERIES = (
    "circular wait deadlock conditions",
    "page fault not resident",
    "time quantum round-robin",
    "fork execvp minimal shell",
    "clock algorithm LRU",
)


def _groundly_bin() -> str:
    candidate = Path(sys.executable).parent / "groundly"
    if candidate.is_file():
        return str(candidate)
    found = shutil.which("groundly")
    if found:
        return found
    raise RuntimeError("could not locate `groundly` executable in the active environment")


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


def _run_cmd(argv: list[str], env: dict[str, str]) -> None:
    res = subprocess.run(argv, env=env, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        msg = res.stderr.strip() or res.stdout.strip() or f"exit {res.returncode}"
        raise SystemExit(f"{' '.join(argv)} failed: {msg}")


def _wait_job(client: Client, job_id: int, timeout: float = 600.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.job(job_id)
        if job.state in FINISHED_STATES:
            if job.state != "succeeded":
                raise SystemExit(f"job {job_id} ended {job.state}: {job.error or job.reason}")
            return
        time.sleep(0.1)
    raise SystemExit(f"job {job_id} timed out after {timeout} s")


def _wait_until(check, description: str, timeout: float = 120.0) -> Status:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = check()
        if st is not None:
            return st
        time.sleep(0.25)
    raise SystemExit(f"timed out waiting for {description}")


def _fmt_mem(core_mb: int | None, rag_mb: int | None) -> str:
    core_s = f"{core_mb} MB" if core_mb is not None else "n/a"
    rag_s = f"{rag_mb} MB" if rag_mb is not None else "0 MB (stopped)"
    total = (core_mb or 0) + (rag_mb or 0)
    return f"Core {core_s}, RAG {rag_s} (total {total} MB)"


def run_lifecycle() -> None:
    groundly = _groundly_bin()
    prev_home = os.environ.get("GROUNDLY_HOME")

    with tempfile.TemporaryDirectory(prefix="groundly-lifecycle-") as tmp_str:
        tmp = Path(tmp_str)
        home = tmp / "home"
        home.mkdir()
        os.environ["GROUNDLY_HOME"] = str(home)

        corpus_dir = tmp / "corpus"
        shutil.copytree(FIXTURE_CORPUS, corpus_dir, ignore=shutil.ignore_patterns("expected.json"))

        env = dict(os.environ)
        env["GROUNDLY_HOME"] = str(home)
        env.pop("GROUNDLY_RAG_EMBEDDER", None)
        env.pop("GROUNDLY_RAG_ENGINE", None)

        core_running = False
        try:
            # Install models first so measurements reflect warm-disk steady state.
            _run_cmd([groundly, "start"], env)
            core_running = True
            _run_cmd([groundly, "models", "install"], env)
            disk_bytes = Client().models().disk
            _run_cmd([groundly, "stop"], env)
            core_running = False

            (home / "config.toml").write_text(
                f"[services.rag]\n"
                f"idle_seconds = {RAG_IDLE_SECONDS}\n\n"
                f"[models.idle]\n"
                f"embedder_seconds = {EMBEDDER_IDLE_SECONDS}\n"
                f"reranker_seconds = {RERANKER_IDLE_SECONDS}\n",
                encoding="utf-8",
            )

            t_start = time.perf_counter()
            _run_cmd([groundly, "start"], env)
            core_running = True
            core_start_s = time.perf_counter() - t_start

            client = Client()
            idle_status = client.status()
            if idle_status.rag.state != "stopped":
                raise SystemExit(f"expected RAG stopped at startup, got {idle_status.rag.state}")

            _wait_job(client, client.index("lifecycle", corpus_dir).id)
            after_index = client.status()

            _wait_until(
                lambda: (
                    st
                    if (st := client.status()).rag.state == "running"
                    and "bge-m3" not in st.rag.models
                    else None
                ),
                "bge-m3 unload after indexing",
            )
            time.sleep(RECLAIM_WAIT_SECONDS)
            after_embedder_index = client.status()

            _wait_until(
                lambda: st if (st := client.status()).rag.state == "stopped" else None,
                "RAG idle stop after indexing",
            )
            time.sleep(RECLAIM_WAIT_SECONDS)
            after_rag_stop_1 = client.status()

            # First search with RAG stopped and models installed.
            t_cold = time.perf_counter()
            client.search("lifecycle", WARM_QUERIES[0], k=8, rerank=True)
            first_search_s = time.perf_counter() - t_cold

            latencies_ms: list[float] = []
            for i in range(WARM_RUNS):
                query = WARM_QUERIES[i % len(WARM_QUERIES)]
                t_q = time.perf_counter()
                client.search("lifecycle", query, k=8, rerank=True)
                latencies_ms.append((time.perf_counter() - t_q) * 1000.0)

            p50_ms = _percentile(latencies_ms, 0.50)
            p95_ms = _percentile(latencies_ms, 0.95)

            _wait_until(
                lambda: (
                    st
                    if (st := client.status()).rag.state == "running"
                    and "bge-reranker-v2-m3" not in st.rag.models
                    else None
                ),
                "reranker unload after warm search",
            )
            time.sleep(RECLAIM_WAIT_SECONDS)
            after_reranker_unload = client.status()

            _wait_until(
                lambda: (
                    st
                    if (st := client.status()).rag.state == "running"
                    and "bge-m3" not in st.rag.models
                    else None
                ),
                "embedder unload after warm search",
            )
            time.sleep(RECLAIM_WAIT_SECONDS)
            after_both_unload = client.status()

            _wait_until(
                lambda: st if (st := client.status()).rag.state == "stopped" else None,
                "RAG idle stop after warm search",
            )
            time.sleep(RECLAIM_WAIT_SECONDS)
            after_rag_stop_2 = client.status()

            _run_cmd([groundly, "stop"], env)
            core_running = False
        finally:
            if core_running:
                subprocess.run([groundly, "stop"], env=env, check=False)
            if prev_home is None:
                os.environ.pop("GROUNDLY_HOME", None)
            else:
                os.environ["GROUNDLY_HOME"] = prev_home

    disk_gb = disk_bytes / 1_000_000_000
    disk_mb = disk_bytes / (1024 * 1024)
    print(
        f"Measured with shortened idle windows in config.toml "
        f"(services.rag.idle_seconds = {RAG_IDLE_SECONDS}, "
        f"models.idle.embedder_seconds = {EMBEDDER_IDLE_SECONDS}, "
        f"models.idle.reranker_seconds = {RERANKER_IDLE_SECONDS}); "
        f"memory read via `memory_mb` {RECLAIM_WAIT_SECONDS:.0f} s after each unload.\n"
    )
    print("| Measurement | Value |")
    print("|---|---|")
    print(f"| Core start time (RAG stopped) | {core_start_s:.2f} s |")
    print(f"| Core idle memory (RAG stopped) | {idle_status.core.memory_mb} MB |")
    print(
        f"| Memory after indexing (`bge-m3` loaded) | "
        f"{_fmt_mem(after_index.core.memory_mb, after_index.rag.memory_mb)} |"
    )
    print(
        f"| Memory 5 s after `bge-m3` unloads (post-index) | "
        f"{_fmt_mem(after_embedder_index.core.memory_mb, after_embedder_index.rag.memory_mb)} |"
    )
    print(
        f"| Memory 5 s after RAG stops (post-index) | "
        f"{_fmt_mem(after_rag_stop_1.core.memory_mb, after_rag_stop_1.rag.memory_mb)} |"
    )
    print(f"| First search (RAG stopped, models installed) | {first_search_s:.2f} s |")
    print(f"| Warm search p50 / p95 ({WARM_RUNS} queries) | {p50_ms:.1f} ms / {p95_ms:.1f} ms |")
    print(
        f"| Memory 5 s after `bge-reranker-v2-m3` unloads (`bge-m3` still loaded) | "
        f"{_fmt_mem(after_reranker_unload.core.memory_mb, after_reranker_unload.rag.memory_mb)} |"
    )
    print(
        f"| Memory 5 s after `bge-m3` unloads (0 models loaded) | "
        f"{_fmt_mem(after_both_unload.core.memory_mb, after_both_unload.rag.memory_mb)} |"
    )
    print(
        f"| Memory 5 s after RAG stops (post-search) | "
        f"{_fmt_mem(after_rag_stop_2.core.memory_mb, after_rag_stop_2.rag.memory_mb)} |"
    )
    print(f"| Disk used by `models/` | {disk_gb:.2f} GB ({disk_mb:.0f} MiB) |")


if __name__ == "__main__":
    run_lifecycle()
