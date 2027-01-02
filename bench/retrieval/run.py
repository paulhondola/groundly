"""Retrieval bench B: drives Groundly v2 end-to-end against v1's apd baseline."""

import argparse
import contextlib
import ctypes
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import psutil
from groundly_client import Client
from groundly_contracts.rag import RagFile
from groundly_contracts.runtime import read_start
from groundly_rag.embedding.mlx_xlmr import mlx_available
from groundly_rag.engines import ENGINES, Engine, model_revisions
from groundly_rag.models.catalog import catalog
from groundly_rag.models.store import default_store
from groundly_rag.pins import (
    CHUNK_MAX_TOKENS,
    DEFAULT_READER,
    DOCLING_LAYOUT_MODEL,
    DOCLING_LAYOUT_REVISION,
    DOCLING_MODELS_MODEL,
    DOCLING_MODELS_REVISION,
    EMBEDDING_MODEL,
    HF_REVISION,
    RERANKER_HF_REVISION,
    RERANKER_MODEL,
)
from groundly_rag.presets import PRESETS

from bench.retrieval.comparison import (
    compare_dicts,
    complete_footprint_mb,
    evaluate_trials,
    footprint_conclusive,
    query_ranks,
)
from bench.retrieval.rebuild import index_token_stats, measure_fixed_rebuild

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_QUERIES = ROOT / "bench" / "retrieval" / "queries" / "apd.json"


def _git(*args: str) -> str | None:
    """What git answers in this checkout, or None when it can't."""
    try:
        res = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    except OSError:
        return None
    return res.stdout.strip() if res.returncode == 0 else None


def reference_folder() -> Path:
    """This checkout's reference folder, or in a worktree without one the main checkout's."""
    local = ROOT / "bench" / "reference"
    if local.is_dir():
        return local
    common = _git("rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common).parent / "bench" / "reference" if common else local


DEFAULT_CORPUS = reference_folder() / "apd-materials"
RESULTS_DIR = ROOT / "bench" / "results"
MODEL_CACHE = Path.home() / ".cache" / "groundly-tests" / "models"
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


def _parse_ps_tree_with_depth(
    ps_output: str, root_pid: int
) -> tuple[list[int], dict[int, int], int]:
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
        return [], rss_kb, 0
    seen: set[int] = set()
    order: list[int] = []
    max_depth = 0
    stack: list[tuple[int, int]] = [(root_pid, 0)]
    while stack:
        pid, depth = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        order.append(pid)
        max_depth = max(max_depth, depth)
        for child in children.get(pid, ()):
            stack.append((child, depth + 1))
    return order, rss_kb, max_depth


def _parse_ps_tree(ps_output: str, root_pid: int) -> tuple[list[int], dict[int, int]]:
    order, rss_kb, _depth = _parse_ps_tree_with_depth(ps_output, root_pid)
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


@dataclass(frozen=True)
class _TreeSample:
    rss_mb: float | None
    best_effort_footprint_mb: float | None
    complete_footprint_mb: float | None
    physical: bool
    process_count: int
    tree_depth: int
    failed_pids: int


def _sample_tree_diagnostics(root_pid: int) -> _TreeSample:
    physical = _LIBPROC is not None
    try:
        res = subprocess.run(
            ["ps", "-A", "-o", "pid=,ppid=,rss="],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return _TreeSample(None, None, None, physical, 0, 0, 1)
    if res.returncode != 0:
        return _TreeSample(None, None, None, physical, 0, 0, 1)
    pids, rss_kb, depth = _parse_ps_tree_with_depth(res.stdout, root_pid)
    if not pids:
        return _TreeSample(None, None, None, physical, 0, 0, 1)
    rss_mb = sum(rss_kb.get(pid, 0) for pid in pids) / 1024.0
    per_pid = {pid: _pid_footprint_mb(pid) for pid in pids}
    valid = [val for val in per_pid.values() if val is not None]
    best_effort = sum(valid) if valid else None
    complete = complete_footprint_mb(per_pid, physical=physical)
    failed_pids = sum(1 for val in per_pid.values() if val is None)
    return _TreeSample(
        rss_mb=rss_mb,
        best_effort_footprint_mb=best_effort,
        complete_footprint_mb=complete,
        physical=physical,
        process_count=len(pids),
        tree_depth=depth,
        failed_pids=failed_pids,
    )


def _sample_tree_memory_mb(root_pid: int) -> tuple[float | None, float | None]:
    sample = _sample_tree_diagnostics(root_pid)
    return sample.rss_mb, sample.best_effort_footprint_mb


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
        self._sample_fn = sample_fn
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self.peak_rss_mb: float = 0.0
        self.peak_footprint_mb: float = 0.0
        self.complete_peak_footprint_mb: float | None = None
        self.complete_extraction_peak_footprint_mb: float | None = None
        self.physical: bool = _LIBPROC is not None
        self.descendants_present: bool = False
        self.extraction_covered: bool = False
        self.total_samples: int = 0
        self.complete_samples: int = 0
        self.failed_samples: int = 0
        self.max_process_count: int = 0
        self.max_tree_depth: int = 0

    def sample_once(self) -> tuple[float | None, float | None]:
        """Take one memory sample and keep best-effort peaks plus complete coverage metrics."""
        self.total_samples += 1
        if self._sample_fn is not None:
            rss_mb, footprint_mb = self._sample_fn(self._root_pid)
            if rss_mb is not None and rss_mb > self.peak_rss_mb:
                self.peak_rss_mb = rss_mb
            if footprint_mb is not None and footprint_mb > self.peak_footprint_mb:
                self.peak_footprint_mb = footprint_mb
            if footprint_mb is None:
                self.failed_samples += 1
            return rss_mb, footprint_mb

        diag = _sample_tree_diagnostics(self._root_pid)
        self.physical = diag.physical
        if diag.rss_mb is not None and diag.rss_mb > self.peak_rss_mb:
            self.peak_rss_mb = diag.rss_mb
        if (
            diag.best_effort_footprint_mb is not None
            and diag.best_effort_footprint_mb > self.peak_footprint_mb
        ):
            self.peak_footprint_mb = diag.best_effort_footprint_mb
        self.max_process_count = max(self.max_process_count, diag.process_count)
        self.max_tree_depth = max(self.max_tree_depth, diag.tree_depth)
        if diag.process_count > 1:
            self.descendants_present = True
        if diag.complete_footprint_mb is not None:
            self.complete_samples += 1
            if (
                self.complete_peak_footprint_mb is None
                or diag.complete_footprint_mb > self.complete_peak_footprint_mb
            ):
                self.complete_peak_footprint_mb = diag.complete_footprint_mb
            if diag.tree_depth >= 2:
                self.extraction_covered = True
                if (
                    self.complete_extraction_peak_footprint_mb is None
                    or diag.complete_footprint_mb > self.complete_extraction_peak_footprint_mb
                ):
                    self.complete_extraction_peak_footprint_mb = diag.complete_footprint_mb
        else:
            self.failed_samples += 1
        return diag.rss_mb, diag.best_effort_footprint_mb

    def diagnostics(self) -> dict[str, object]:
        conclusive = footprint_conclusive(
            physical=self.physical,
            complete_peak_mb=self.complete_peak_footprint_mb,
            extraction_covered=self.extraction_covered,
        )
        return {
            "footprint_provenance": "physical" if self.physical else "rss",
            "descendants_present": self.descendants_present,
            "extraction_covered": self.extraction_covered,
            "total_samples": self.total_samples,
            "complete_samples": self.complete_samples,
            "failed_samples": self.failed_samples,
            "complete_peak_footprint_mb": self.complete_peak_footprint_mb,
            "complete_extraction_peak_footprint_mb": self.complete_extraction_peak_footprint_mb,
            "best_effort_peak_footprint_mb": self.peak_footprint_mb,
            "best_effort_peak_rss_mb": self.peak_rss_mb,
            "inconclusive": not conclusive,
        }

    def process_tree(self) -> dict[str, object]:
        return {
            "root_pid": self._root_pid,
            "descendants_present": self.descendants_present,
            "extraction_covered": self.extraction_covered,
            "max_process_count": self.max_process_count,
            "max_tree_depth": self.max_tree_depth,
        }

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


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def engine_model(engine: Engine) -> Path | None:
    """The folder of the engine's model in the test cache, fetched first if it is missing. It is
    kept apart from MODEL_CACHE, so that the tests that list the models there see three."""
    if engine.model is None:
        return None
    if cause := engine.cannot_run():  # before a model of gigabytes is fetched
        raise SystemExit(cause)
    store = default_store(MODEL_CACHE.parent / "optional")
    store.ensure([engine.model])
    return store.path(engine.model)


def _prepare_models(home: Path, preset: str = "default") -> None:
    # `copy` keeps no dates: macOS removes temporary files that look older than 3 days.
    if MODEL_CACHE.is_dir():
        shutil.copytree(MODEL_CACHE, home / "models", dirs_exist_ok=True, copy_function=shutil.copy)
    if (engine := preset_engine(preset)) and (folder := engine_model(engine)):
        target = home / "models" / folder.parent.name / folder.name
        shutil.copytree(folder, target, dirs_exist_ok=True, copy_function=shutil.copy)


def add_preset_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--preset", default="default", choices=[p.name for p in PRESETS])


def _index_facts(home: Path, subject: str, preset: str) -> tuple[dict[str, object], int]:
    """What the measured index records and its size, refused unless it was built as the preset
    says. An index that records nothing is refused too."""
    folder = home / "subjects" / subject / "representations" / preset
    wanted = asdict(next(p for p in PRESETS if p.name == preset).built_with)
    try:
        built_with = json.loads((folder / "manifest.json").read_text()).get("built_with")
    except (OSError, ValueError) as exc:
        # Not an OSError: the gates forgive one that comes after their measurements.
        raise SystemExit(f"{subject}: cannot read the {preset} index's manifest") from exc
    if built_with != wanted:
        raise SystemExit(f"{subject}: the {preset} index records {built_with}, not {wanted}")
    # Pages rather than the file's size, which can miss what is still in the WAL.
    uri = f"{(folder / 'index.db').absolute().as_uri()}?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as connection:
        pages = connection.execute("PRAGMA page_count").fetchone()[0]
        page_size = connection.execute("PRAGMA page_size").fetchone()[0]
    return built_with, pages * page_size


@contextlib.contextmanager
def _temporary_groundly_home() -> Iterator[tuple[Path, dict[str, str], int]]:
    prev_home = os.environ.get("GROUNDLY_HOME")
    prev_port = os.environ.get("GROUNDLY_PORT")
    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="groundly-bench-") as tmp:
        home = Path(tmp)
        env = {
            **os.environ,
            "GROUNDLY_HOME": str(home),
            "GROUNDLY_PORT": str(port),
            "GROUNDLY_RAG_ALL_PRESETS": "1",
        }
        env.pop("GROUNDLY_RAG_EMBEDDER", None)
        os.environ["GROUNDLY_HOME"] = str(home)
        os.environ["GROUNDLY_PORT"] = str(port)
        try:
            yield home, env, port
        finally:
            if prev_home is None:
                os.environ.pop("GROUNDLY_HOME", None)
            else:
                os.environ["GROUNDLY_HOME"] = prev_home
            if prev_port is None:
                os.environ.pop("GROUNDLY_PORT", None)
            else:
                os.environ["GROUNDLY_PORT"] = prev_port


def _print_comparison(label: str, summary: dict[str, float | None]) -> None:
    def shown(value: float | None, spec: str) -> str:
        return "-" if value is None else format(value, spec)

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
        ("index s", shown(summary["index_s"], ".1f"), f"{V1_BASELINE['index_s']:.1f}"),
        (
            "peak RSS MB",
            shown(summary["peak_rss_mb"], ".0f"),
            f"{V1_BASELINE['peak_rss_mb']:.0f}",
        ),
        ("peak foot MB", shown(summary["peak_footprint_mb"], ".0f"), "-"),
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


def preset_engine(preset: str) -> Engine | None:
    """The engine that reads this preset's PDFs and images; None for Docling."""
    name = next(p.built_with.engine for p in PRESETS if p.name == preset)
    return None if name == "docling" else ENGINES[name]


def _pinned_models(preset: str = "default") -> dict[str, object]:
    pins: dict[str, object] = {
        "default_reader": DEFAULT_READER,
        "embedding_model": EMBEDDING_MODEL,
        "embedding_revision": HF_REVISION,
        "reranker_model": RERANKER_MODEL,
        "reranker_revision": RERANKER_HF_REVISION,
        "docling_layout_model": DOCLING_LAYOUT_MODEL,
        "docling_layout_revision": DOCLING_LAYOUT_REVISION,
        "docling_models_model": DOCLING_MODELS_MODEL,
        "docling_models_revision": DOCLING_MODELS_REVISION,
        "chunk_max_tokens": CHUNK_MAX_TOKENS,
    }
    if engine := preset_engine(preset):
        pins["engine"] = {
            "name": engine.name,
            "version": engine.version(),
            "settings": dict(engine.settings()),
            "model_revisions": model_revisions(engine, catalog(mlx=mlx_available())),
        }
    return pins


def _hardware_info() -> dict[str, object]:
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "memory_gb": round(psutil.virtual_memory().total / (1024**3), 2),
    }


def _collect_job_counts(client: Client) -> dict[str, object]:
    status_jobs = client.status().jobs.model_dump()
    all_jobs = client.jobs().jobs
    by_state: dict[str, int] = {}
    for job in all_jobs:
        by_state[job.state] = by_state.get(job.state, 0) + 1
    return {
        "active": status_jobs,
        "total": len(all_jobs),
        "by_state": by_state,
    }


def _tree_bytes(root: Path) -> int:
    if not root.exists():
        return 0
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            try:
                total += (Path(dirpath) / name).lstat().st_size
            except OSError:
                pass
    return total


class DiskPeakMonitor:
    """Poll `paths` every `interval` seconds to capture temporary disk peak bytes."""

    def __init__(self, *paths: Path, interval: float = 0.2) -> None:
        self._paths = paths
        self._interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self.peak_bytes: int = 0

    def sample_once(self) -> int:
        total = sum(_tree_bytes(p) for p in self._paths)
        self.peak_bytes = max(self.peak_bytes, total)
        return total

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.sample_once()
            self._stop.wait(self._interval)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> int:
        self._stop.set()
        self._thread.join()
        self.sample_once()
        return self.peak_bytes


def _traces_summary(traces_db: Path, start_ns: int, end_ns: int) -> dict[str, int]:
    """Read exact child calls, spawns, extract cache events and embedding counts from traces.db."""
    counts = {
        "extract_spans": 0,
        "cache_hit_spans": 0,
        "cache_miss_spans": 0,
        "child_calls": 0,
        "child_spawns": 0,
        "embed_spans": 0,
        "embedded_chunks": 0,
        "store_spans": 0,
    }
    if not traces_db.is_file():
        return counts
    conn = sqlite3.connect(
        f"{traces_db.absolute().as_uri()}?mode=ro", uri=True, check_same_thread=False
    )
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        rows = conn.execute(
            "SELECT name, attributes FROM spans WHERE start_ns >= ? AND start_ns <= ?",
            (start_ns, end_ns),
        ).fetchall()
    finally:
        conn.close()
    for name, raw_attrs in rows:
        attrs = json.loads(raw_attrs) if raw_attrs else {}
        if name == "extract":
            counts["extract_spans"] += 1
            hit = attrs.get("groundly.cache_hit")
            if hit is True:
                counts["cache_hit_spans"] += 1
            elif hit is False:
                counts["cache_miss_spans"] += 1
        elif name == "extract child":
            counts["child_calls"] += 1
        elif name == "extract child start":
            counts["child_spawns"] += 1
        elif name == "embed":
            counts["embed_spans"] += 1
            chunks = attrs.get("groundly.chunks")
            if isinstance(chunks, int):
                counts["embedded_chunks"] += chunks
        elif name == "store":
            counts["store_spans"] += 1
    return counts


def _read_indexed_files(subject_db: Path, corpus: Path) -> list[RagFile]:
    conn = sqlite3.connect(
        f"{subject_db.absolute().as_uri()}?mode=ro", uri=True, check_same_thread=False
    )
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        rows = conn.execute(
            "SELECT m.source, m.relative_path, m.sha256 FROM materials AS m "
            "JOIN index_outcomes AS o ON o.material_id = m.id "
            "AND o.representation = 'default' AND o.sha256 = m.sha256 "
            "WHERE o.status = 'indexed' ORDER BY m.source, m.relative_path"
        ).fetchall()
    finally:
        conn.close()
    return [
        RagFile(
            source=str(source),
            relative_path=str(rel),
            path=str((corpus / str(rel)).resolve()),
            sha256=str(sha256),
        )
        for source, rel, sha256 in rows
    ]


def _write_synthetic_pdf(path: Path, num_pages: int) -> None:
    """Write a valid `num_pages` PDF 1.4 file with distinct text on every page."""
    font_obj_id = 3 + 2 * num_pages
    objects: list[bytes] = []

    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(num_pages))
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objects.append(
        f"2 0 obj\n<< /Type /Pages /Kids [{kids}] /Count {num_pages} >>\nendobj\n".encode("ascii")
    )
    for idx in range(num_pages):
        page_no = idx + 1
        page_id = 3 + 2 * idx
        content_id = page_id + 1
        lines = [
            "BT /F1 11 Tf 54 740 Td",
            f"(Synthetic Stress Page {page_no} of {num_pages}) Tj",
        ]
        for para in range(1, 16):
            lines.append("0 -18 Td")
            lines.append(
                f"(Section {page_no}.{para}: Groundly verified extraction cache token spool "
                f"epoch {page_no * 17 + para} preserves verbatim citations on page {page_no}.) Tj"
            )
        lines.append("ET\n")
        stream_text = "\n".join(lines).encode("ascii")
        objects.append(
            (
                f"{page_id} 0 obj\n"
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_obj_id} 0 R >> >> "
                f"/Contents {content_id} 0 R >>\n"
                f"endobj\n"
            ).encode("ascii")
        )
        objects.append(
            (f"{content_id} 0 obj\n<< /Length {len(stream_text)} >>\nstream\n").encode("ascii")
            + stream_text
            + b"endstream\nendobj\n"
        )
    objects.append(
        f"{font_obj_id} 0 obj\n"
        f"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\n"
        f"endobj\n".encode("ascii")
    )

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    path.write_bytes(bytes(buf))


def _start_and_prepare(groundly_bin: str, home: Path, env: dict[str, str], port: int) -> int:
    started = subprocess.run([groundly_bin, "start"], env=env, check=False)
    if started.returncode != 0:
        _dump_logs(home)
        raise SystemExit(f"groundly start failed with exit code {started.returncode}")
    start_info = read_start()
    if start_info is None or start_info.port != port:
        _dump_logs(home)
        raise SystemExit("Core started but start.json is missing or bound to an unexpected port")
    installed = subprocess.run([groundly_bin, "models", "install"], env=env, check=False)
    if installed.returncode != 0:
        _dump_logs(home)
        raise SystemExit(f"groundly models install failed with exit code {installed.returncode}")
    return start_info.pid


def _stop_server(groundly_bin: str, env: dict[str, str]) -> None:
    """Waits for Core to exit too. `groundly stop` returns as soon as start.json is gone, while
    Core is still ending its services and writing to the home the caller reads or deletes next."""
    running = read_start()
    stop_res = subprocess.run([groundly_bin, "stop"], env=env, check=False)
    if stop_res.returncode != 0:
        raise SystemExit(f"groundly stop failed with exit code {stop_res.returncode}")
    if running is not None:
        try:
            psutil.Process(running.pid).wait(timeout=60)
        except psutil.NoSuchProcess:
            pass
        except psutil.TimeoutExpired:
            raise SystemExit("Core was still running 60 s after groundly stop") from None


def _run_retrieval(
    client: Client,
    subject: str,
    labelled: list[dict],
    *,
    rerank: bool,
) -> tuple[float, list[list[tuple[str, int | None, float]]], list[float], float, float]:
    t_load = time.perf_counter()
    client.search(subject, labelled[0]["query"], k=K, rerank=rerank)
    load_s = time.perf_counter() - t_load

    hits: list[list[tuple[str, int | None, float]]] = []
    latencies_ms: list[float] = []
    for item in labelled:
        t_q = time.perf_counter()
        result = client.search(subject, item["query"], k=K, rerank=rerank)
        latencies_ms.append((time.perf_counter() - t_q) * 1000.0)
        hits.append([(h.relative_path, h.page, h.score) for h in result.hits])
    return (
        load_s,
        hits,
        latencies_ms,
        _percentile(latencies_ms, 0.50),
        _percentile(latencies_ms, 0.95),
    )


def _stress_and_recovery(groundly_bin: str, *, pages: int = 120) -> dict[str, object]:
    """Run a synthetic multi-page stress PDF plus corrupt-file failure recovery."""
    with _temporary_groundly_home() as (home, env, port):
        started_by_us = False
        stopped = False
        try:
            pid = _start_and_prepare(groundly_bin, home, env, port)
            started_by_us = True
            with tempfile.TemporaryDirectory(prefix="groundly-stress-") as corp_tmp:
                corp = Path(corp_tmp)
                stress_dir = corp / "stress"
                stress_dir.mkdir()
                _write_synthetic_pdf(stress_dir / "large-synthetic.pdf", pages)

                sampler = MemorySampler(pid)
                disk_mon = DiskPeakMonitor(home / "staging")
                t_start_ns = time.time_ns()
                t0 = time.perf_counter()
                sampler.start()
                disk_mon.start()
                try:
                    res = subprocess.run(
                        [groundly_bin, "index", "stress", str(stress_dir), "--name", "stress"],
                        env=env,
                        check=False,
                    )
                finally:
                    peak_rss_mb, peak_footprint_mb = sampler.stop()
                    temp_disk_peak_bytes = disk_mon.stop()
                stress_s = time.perf_counter() - t0
                t_end_ns = time.time_ns()
                if res.returncode != 0:
                    _dump_logs(home)
                    raise SystemExit(f"stress index failed with exit code {res.returncode}")

                client = Client()
                stress_job = client.job(client.jobs().jobs[0].id)
                stress_item = stress_job.items[0]
                stress_search = client.search(
                    "stress", f"Synthetic Stress Page {pages // 2}", k=4, rerank=True
                )
                cache_listing = client.cache("stress")
                stress_index_db = (
                    home / "subjects" / "stress" / "representations" / "default" / "index.db"
                )
                stress_tokens = index_token_stats(stress_index_db)

                # Failure recovery: index a folder with a corrupt PDF followed by a valid note.
                rec_dir = corp / "recovery"
                rec_dir.mkdir()
                (rec_dir / "a-corrupt.pdf").write_bytes(b"%PDF-1.4\nnot-valid-pdf-objects\n")
                (rec_dir / "z-recovery.md").write_text(
                    "# Recovery Verification\n\nResilient extraction restarts after failure.\n",
                    encoding="utf-8",
                )
                rec_res = subprocess.run(
                    [groundly_bin, "index", "stress", str(rec_dir), "--name", "recovery"],
                    env=env,
                    check=False,
                )
                rec_job = client.job(client.jobs().jobs[0].id)
                rec_by_path = {item.relative_path: item for item in rec_job.items}
                rec_search = client.search(
                    "stress", "Resilient extraction restarts after failure", k=4, rerank=True
                )
                stress_still_there = client.search(
                    "stress", f"Synthetic Stress Page {pages}", k=4, rerank=True
                )
                staging_leftovers = _tree_bytes(home / "staging")

                _stop_server(groundly_bin, env)
                stopped = True
                traces = _traces_summary(home / "traces.db", t_start_ns, t_end_ns)
        finally:
            if started_by_us and not stopped:
                with contextlib.suppress(SystemExit):  # the first error says more
                    _stop_server(groundly_bin, env)

    mem_diag = sampler.diagnostics()
    corrupt_item = rec_by_path.get("a-corrupt.pdf")
    valid_item = rec_by_path.get("z-recovery.md")
    return {
        "stress": {
            "pages_requested": pages,
            "pages_indexed": stress_item.pages,
            "status": stress_item.status,
            "index_s": stress_s,
            "peak_rss_mb": peak_rss_mb,
            "peak_footprint_mb": peak_footprint_mb,
            "complete_peak_footprint_mb": mem_diag["complete_peak_footprint_mb"],
            "memory_diagnostics": mem_diag,
            "temp_disk_peak_bytes": temp_disk_peak_bytes,
            "staging_leftover_bytes": staging_leftovers,
            "cache_entries": cache_listing.items[0].entries if cache_listing.items else 0,
            "cache_bytes": cache_listing.items[0].bytes if cache_listing.items else 0,
            "search_hits": len(stress_search.hits),
            **traces,
            **stress_tokens,
        },
        "failure_recovery": {
            "cli_exit_code": rec_res.returncode,
            "job_state": rec_job.state,
            "corrupt_status": corrupt_item.status if corrupt_item else None,
            "corrupt_error": corrupt_item.error if corrupt_item else None,
            "recovery_status": valid_item.status if valid_item else None,
            "recovery_searchable": any(h.relative_path == "z-recovery.md" for h in rec_search.hits),
            "stress_doc_still_searchable": any(
                h.relative_path == "large-synthetic.pdf" for h in stress_still_there.hits
            ),
            "passed": (
                rec_res.returncode != 0
                and rec_job.state == "succeeded"
                and corrupt_item is not None
                and corrupt_item.status == "failed"
                and valid_item is not None
                and valid_item.status == "indexed"
                and any(h.relative_path == "z-recovery.md" for h in rec_search.hits)
                and any(h.relative_path == "large-synthetic.pdf" for h in stress_still_there.hits)
            ),
        },
    }


def _run_phase_5a_trial(
    *,
    trial_index: int,
    groundly_bin: str,
    labelled: list[dict],
    queries_path: Path,
    queries_digest: str,
    corpus: Path,
    corpus_digest_hex: str,
    rerank: bool,
    control_data: dict[str, object] | None,
) -> dict[str, object]:
    with _temporary_groundly_home() as (home, env, port):
        started_by_us = False
        stopped = False
        try:
            pid = _start_and_prepare(groundly_bin, home, env, port)
            started_by_us = True

            # 1. Cold indexing + retrieval.
            cold_sampler = MemorySampler(pid)
            cold_disk = DiskPeakMonitor(home / "staging")
            t_cold_ns = time.time_ns()
            t_cold = time.perf_counter()
            cold_sampler.start()
            cold_disk.start()
            try:
                indexed = subprocess.run(
                    [groundly_bin, "index", SUBJECT, str(corpus.resolve()), "--name", SOURCE_NAME],
                    env=env,
                    check=False,
                )
            finally:
                cold_rss_mb, cold_footprint_mb = cold_sampler.stop()
                cold_temp_disk_bytes = cold_disk.stop()
            cold_index_s = time.perf_counter() - t_cold
            t_cold_end_ns = time.time_ns()
            if indexed.returncode != 0:
                _dump_logs(home)
                raise SystemExit(f"trial {trial_index} cold index failed ({indexed.returncode})")

            client = Client()
            cold_job = client.job(client.jobs().jobs[0].id)
            cold_job_counts = _collect_job_counts(client)
            cold_cache = client.cache(SUBJECT)
            cold_load_s, cold_hits, cold_latencies, cold_p50_ms, cold_p95_ms = _run_retrieval(
                client, SUBJECT, labelled, rerank=rerank
            )
            cold_metrics = metrics(labelled, cold_hits, k=K)
            cold_ranks = query_ranks(labelled, cold_hits, k=K)
            default_index_db = (
                home / "subjects" / SUBJECT / "representations" / "default" / "index.db"
            )
            cold_tokens = index_token_stats(default_index_db)

            # 2. Unchanged incremental indexing before clearing anything.
            t_unchanged_ns = time.time_ns()
            t_unchanged = time.perf_counter()
            u_res = subprocess.run([groundly_bin, "index", SUBJECT], env=env, check=False)
            unchanged_index_s = time.perf_counter() - t_unchanged
            t_unchanged_end_ns = time.time_ns()
            if u_res.returncode != 0:
                _dump_logs(home)
                raise SystemExit(f"trial {trial_index} unchanged index failed ({u_res.returncode})")
            unchanged_job = client.job(client.jobs().jobs[0].id)
            unchanged_job_counts = _collect_job_counts(client)

            # Stop server to flush spans and prepare warm reconstruction with absent index.db.
            _stop_server(groundly_bin, env)
            stopped = True
            cold_traces = _traces_summary(home / "traces.db", t_cold_ns, t_cold_end_ns)
            unchanged_traces = _traces_summary(
                home / "traces.db", t_unchanged_ns, t_unchanged_end_ns
            )
            cold_staging_leftover = _tree_bytes(home / "staging")

            shutil.rmtree(home / "subjects" / SUBJECT / "representations" / "default")

            # 3. Warm reconstruction through the same running product path.
            stopped = False
            warm_pid = _start_and_prepare(groundly_bin, home, env, port)
            warm_sampler = MemorySampler(warm_pid)
            warm_disk = DiskPeakMonitor(home / "staging")
            t_warm_ns = time.time_ns()
            t_warm = time.perf_counter()
            warm_sampler.start()
            warm_disk.start()
            try:
                w_res = subprocess.run([groundly_bin, "index", SUBJECT], env=env, check=False)
            finally:
                warm_rss_mb, warm_footprint_mb = warm_sampler.stop()
                warm_temp_disk_bytes = warm_disk.stop()
            warm_index_s = time.perf_counter() - t_warm
            t_warm_end_ns = time.time_ns()
            if w_res.returncode != 0:
                _dump_logs(home)
                raise SystemExit(f"trial {trial_index} warm index failed ({w_res.returncode})")

            warm_client = Client()
            warm_job = warm_client.job(warm_client.jobs().jobs[0].id)
            warm_job_counts = _collect_job_counts(warm_client)
            warm_load_s, warm_hits, warm_latencies, warm_p50_ms, warm_p95_ms = _run_retrieval(
                warm_client, SUBJECT, labelled, rerank=rerank
            )
            warm_metrics = metrics(labelled, warm_hits, k=K)
            warm_ranks = query_ranks(labelled, warm_hits, k=K)
            warm_tokens = index_token_stats(default_index_db)
            default_sha_before_fixed = hashlib.sha256(default_index_db.read_bytes()).hexdigest()

            _stop_server(groundly_bin, env)
            stopped = True
            warm_traces = _traces_summary(home / "traces.db", t_warm_ns, t_warm_end_ns)
            warm_staging_leftover = _tree_bytes(home / "staging")

            # 4. Separate fixed-size rebuild over the same subject cache.
            indexed_files = _read_indexed_files(home / "subjects" / SUBJECT / "subject.db", corpus)
            fixed_summary = measure_fixed_rebuild(
                home,
                subject=SUBJECT,
                files=indexed_files,
                representation="bench-fixed",
                size=CHUNK_MAX_TOKENS,
                overlap=64,
            )
            fixed_summary["default_index_preserved"] = (
                hashlib.sha256(default_index_db.read_bytes()).hexdigest()
                == default_sha_before_fixed
            )
            fixed_summary["staging_leftover_bytes"] = _tree_bytes(home / "staging")
        finally:
            if started_by_us and not stopped:
                with contextlib.suppress(SystemExit):  # the first error says more
                    _stop_server(groundly_bin, env)

    cold_mem_diag = cold_sampler.diagnostics()
    warm_mem_diag = warm_sampler.diagnostics()
    cold_item_counts = {
        "indexed": sum(1 for item in cold_job.items if item.status == "indexed"),
        "missing": sum(1 for item in cold_job.items if item.status == "missing"),
        "failed": sum(1 for item in cold_job.items if item.status == "failed"),
        "skipped": sum(1 for item in cold_job.items if item.status == "skipped"),
    }
    warm_item_counts = {
        "indexed": sum(1 for item in warm_job.items if item.status == "indexed"),
        "missing": sum(1 for item in warm_job.items if item.status == "missing"),
        "failed": sum(1 for item in warm_job.items if item.status == "failed"),
        "skipped": sum(1 for item in warm_job.items if item.status == "skipped"),
    }
    pins = _pinned_models()

    trial_payload: dict[str, object] = {
        "trial": trial_index,
        "corpus": str(corpus),
        "corpus_digest": corpus_digest_hex,
        "queries": str(queries_path),
        "queries_digest": queries_digest,
        "query_count": len(labelled),
        "file_count": len(cold_job.items),
        "indexed_files": cold_item_counts["indexed"],
        "missing_files": cold_item_counts["missing"],
        "failed_files": cold_item_counts["failed"],
        "skipped_files": cold_item_counts["skipped"],
        "k": K,
        "rerank": rerank,
        "pins": pins,
        "metrics": cold_metrics,
        "per_query_ranks": cold_ranks,
        "p50_ms": cold_p50_ms,
        "p95_ms": cold_p95_ms,
        "load_s": cold_load_s,
        "index_s": cold_index_s,
        "peak_rss_mb": cold_rss_mb,
        "peak_footprint_mb": cold_footprint_mb,
        "complete_peak_footprint_mb": cold_mem_diag["complete_peak_footprint_mb"],
        "memory_diagnostics": cold_mem_diag,
        "process_tree": cold_sampler.process_tree(),
        "job_counts": cold_job_counts,
        "child_spawns": cold_traces["child_spawns"],
        "child_calls": cold_traces["child_calls"],
        "extractions": cold_traces["child_calls"],
        "embeddings": cold_traces["embedded_chunks"],
        "embed_spans": cold_traces["embed_spans"],
        "cache_hits": cold_job.cache.hits,
        "cache_misses": cold_job.cache.misses,
        "cache_corrupt": cold_job.cache.corrupt,
        "cache_write_failures": cold_job.cache.write_failures,
        "cache_entries": cold_cache.items[0].entries if cold_cache.items else 0,
        "cache_bytes": cold_cache.items[0].bytes if cold_cache.items else 0,
        "temp_disk_peak_bytes": cold_temp_disk_bytes,
        "staging_leftover_bytes": cold_staging_leftover,
        "traces": cold_traces,
        **cold_tokens,
        "latencies_ms": cold_latencies,
        "hits": cold_hits,
        "warm": {
            "index_s": warm_index_s,
            "load_s": warm_load_s,
            "p50_ms": warm_p50_ms,
            "p95_ms": warm_p95_ms,
            "metrics": warm_metrics,
            "per_query_ranks": warm_ranks,
            "file_count": len(warm_job.items),
            "indexed_files": warm_item_counts["indexed"],
            "missing_files": warm_item_counts["missing"],
            "failed_files": warm_item_counts["failed"],
            "skipped_files": warm_item_counts["skipped"],
            "job_counts": warm_job_counts,
            "peak_rss_mb": warm_rss_mb,
            "peak_footprint_mb": warm_footprint_mb,
            "complete_peak_footprint_mb": warm_mem_diag["complete_peak_footprint_mb"],
            "memory_diagnostics": warm_mem_diag,
            "child_spawns": warm_traces["child_spawns"],
            "child_calls": warm_traces["child_calls"],
            "extractions": warm_traces["child_calls"],
            "embeddings": warm_traces["embedded_chunks"],
            "embed_spans": warm_traces["embed_spans"],
            "cache_hits": warm_job.cache.hits,
            "cache_misses": warm_job.cache.misses,
            "cache_corrupt": warm_job.cache.corrupt,
            "cache_write_failures": warm_job.cache.write_failures,
            "temp_disk_peak_bytes": warm_temp_disk_bytes,
            "staging_leftover_bytes": warm_staging_leftover,
            "traces": warm_traces,
            **warm_tokens,
            "latencies_ms": warm_latencies,
            "hits": warm_hits,
        },
        "unchanged": {
            "index_s": unchanged_index_s,
            "unchanged_files": sum(1 for item in unchanged_job.items if item.status == "unchanged"),
            "missing_files": sum(1 for item in unchanged_job.items if item.status == "missing"),
            "failed_files": sum(1 for item in unchanged_job.items if item.status == "failed"),
            "job_counts": unchanged_job_counts,
            "child_spawns": unchanged_traces["child_spawns"],
            "child_calls": unchanged_traces["child_calls"],
            "extractions": unchanged_traces["child_calls"],
            "embeddings": unchanged_traces["embedded_chunks"],
            "embed_spans": unchanged_traces["embed_spans"],
            "cache_hits": unchanged_job.cache.hits,
            "cache_misses": unchanged_job.cache.misses,
            "cache_corrupt": unchanged_job.cache.corrupt,
            "cache_write_failures": unchanged_job.cache.write_failures,
            "traces": unchanged_traces,
        },
        "fixed_rebuild": fixed_summary,
    }
    if control_data is not None:
        trial_payload["control_comparison_cold"] = compare_dicts(control_data, trial_payload)
        warm_as_cand = {
            "label": f"trial-{trial_index}-warm",
            "corpus_digest": corpus_digest_hex,
            "queries_digest": queries_digest,
            "query_count": len(labelled),
            "file_count": len(warm_job.items),
            "indexed_files": warm_item_counts["indexed"],
            "missing_files": warm_item_counts["missing"],
            "failed_files": warm_item_counts["failed"],
            "skipped_files": warm_item_counts["skipped"],
            "k": K,
            "rerank": rerank,
            "pins": pins,
            "metrics": warm_metrics,
            "per_query_ranks": warm_ranks,
            "job_counts": warm_job_counts,
        }
        trial_payload["control_comparison_warm"] = compare_dicts(control_data, warm_as_cand)
    return trial_payload


def _default_control_path() -> Path | None:
    candidates = sorted(RESULTS_DIR.glob("*-phase-5a-control.json"))
    return candidates[-1] if candidates else None


def run_phase_5a(
    *,
    label: str,
    queries_path: Path,
    corpus: Path,
    trials: int = 3,
    no_rerank: bool = False,
    control_path: Path | None = None,
) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", label):
        raise SystemExit(f"invalid --label {label!r}: use letters, digits, '.', '_' or '-'")
    if trials < 1:
        raise SystemExit("--trials must be positive")
    if not queries_path.is_file():
        raise SystemExit(f"queries file missing: {queries_path}")
    labelled = json.loads(queries_path.read_text())
    if not isinstance(labelled, list) or not labelled:
        raise SystemExit(f"no queries in {queries_path}")
    queries_digest = hashlib.sha256(queries_path.read_bytes()).hexdigest()
    digest = validate_corpus(corpus)
    groundly_bin = _groundly_executable()
    resolved_control = control_path if control_path is not None else _default_control_path()
    control_data = (
        json.loads(resolved_control.read_text())
        if resolved_control is not None and resolved_control.is_file()
        else None
    )

    trial_results: list[dict[str, object]] = []
    for idx in range(1, trials + 1):
        print(f"\n=== Phase 5a Trial {idx}/{trials} ===", flush=True)
        trial = _run_phase_5a_trial(
            trial_index=idx,
            groundly_bin=groundly_bin,
            labelled=labelled,
            queries_path=queries_path,
            queries_digest=queries_digest,
            corpus=corpus,
            corpus_digest_hex=digest,
            rerank=not no_rerank,
            control_data=control_data,
        )
        trial_results.append(trial)

    print("\n=== Phase 5a Stress & Failure Recovery ===", flush=True)
    stress_recovery = _stress_and_recovery(groundly_bin)
    evaluation = evaluate_trials(trial_results)

    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = RESULTS_DIR / f"{ts}-{label}.json"
    payload = {
        "label": label,
        "phase": "5a",
        "timestamp": ts,
        "corpus": str(corpus),
        "corpus_digest": digest,
        "queries": str(queries_path),
        "queries_digest": queries_digest,
        "control": str(resolved_control) if resolved_control else None,
        "pins": _pinned_models(),
        "hardware": _hardware_info(),
        "trials": trial_results,
        "evaluation": evaluation,
        **stress_recovery,
    }
    out_path.write_text(json.dumps(payload, indent=2) + "\n")

    def _fmt(val: object, spec: str) -> str:
        return format(val, spec) if isinstance(val, (int, float)) else "n/a"

    med = evaluation["medians"]
    assert isinstance(med, dict)
    print("\n=== Phase 5a 3-Trial Acceptance Summary ===")
    print(f"accepted: {evaluation['accepted']}")
    print(
        f"quality medians: exact={_fmt(med.get('hit_exact@8'), '.3f')}, "
        f"within1={_fmt(med.get('hit_within1@8'), '.3f')}, "
        f"mrr={_fmt(med.get('mrr_within1@8'), '.3f')}"
    )
    print(
        f"wall medians: cold={_fmt(med.get('cold_index_s'), '.2f')}s, "
        f"warm={_fmt(med.get('warm_index_s'), '.2f')}s, "
        f"unchanged={_fmt(med.get('unchanged_index_s'), '.2f')}s, "
        f"fixed={_fmt(med.get('fixed_rebuild_index_s'), '.2f')}s"
    )
    print(
        f"memory medians: footprint={_fmt(med.get('peak_footprint_mb'), '.1f')} MB, "
        f"rss={_fmt(med.get('peak_rss_mb'), '.1f')} MB"
    )
    print(
        f"search medians: p50={_fmt(med.get('p50_ms'), '.1f')} ms, "
        f"p95={_fmt(med.get('p95_ms'), '.1f')} ms"
    )
    print(f"gates: {evaluation['gates']}")
    if evaluation["reasons"]:
        print(f"reasons: {evaluation['reasons']}")
    print(f"results written: {out_path}")
    return out_path


def run_bench(
    *,
    label: str,
    queries_path: Path,
    corpus: Path,
    no_rerank: bool = False,
    preset: str = "default",
    saved: Path | None = None,
) -> Path:
    from bench import prepared  # it builds on this module

    if not re.fullmatch(r"[A-Za-z0-9._-]+", label):
        raise SystemExit(f"invalid --label {label!r}: use letters, digits, '.', '_' or '-'")
    if not queries_path.is_file():
        raise SystemExit(f"queries file missing: {queries_path}")
    labelled = json.loads(queries_path.read_text())
    if not isinstance(labelled, list) or not labelled:
        raise SystemExit(f"no queries in {queries_path}")
    # With a home, the corpus measured is the one the home holds.
    subject = SUBJECT if saved is None else "apd"
    if saved is not None:
        corpus = prepared.REFERENCE / SOURCE_NAME
    digest = validate_corpus(corpus)
    groundly_bin = _groundly_executable()

    with _temporary_groundly_home() as (home, env, port):
        stopped = False
        if saved is None:
            _prepare_models(home, preset)
            started = subprocess.run([groundly_bin, "start"], env=env, check=False)
            if started.returncode != 0:
                _dump_logs(home)
                raise SystemExit(f"groundly start failed with exit code {started.returncode}")
            start_info = read_start()
            if start_info is None or start_info.port != port:
                _dump_logs(home)
                raise SystemExit(
                    "Core started but start.json is missing or bound to an unexpected port"
                )
        else:
            readings = prepared.open_home(groundly_bin, home, env, port, preset, saved)
        try:
            if saved is None:
                # Pre-install models before timing indexing.
                installed = subprocess.run(
                    [groundly_bin, "models", "install"], env=env, check=False
                )
                if installed.returncode != 0:
                    _dump_logs(home)
                    raise SystemExit(
                        f"groundly models install failed with exit code {installed.returncode}"
                    )

                sampler = MemorySampler(start_info.pid)
                t_index = time.perf_counter()
                sampler.start()
                command = [groundly_bin, "index", SUBJECT, str(corpus.resolve())]
                command += ["--name", SOURCE_NAME, "--index", preset]
                try:
                    indexed = subprocess.run(command, env=env, check=False)
                finally:
                    peak_rss_mb, peak_footprint_mb = sampler.stop()
                index_s = time.perf_counter() - t_index
                if indexed.returncode != 0:
                    _dump_logs(home)
                    raise SystemExit(f"groundly index failed with exit code {indexed.returncode}")
            built_with, index_bytes = _index_facts(home, subject, preset)

            client = Client()
            rerank = not no_rerank

            t_load = time.perf_counter()
            client.search(subject, labelled[0]["query"], k=K, rerank=rerank)
            load_s = time.perf_counter() - t_load

            hits: list[list[tuple[str, int | None, float]]] = []
            latencies_ms: list[float] = []
            for item in labelled:
                t_q = time.perf_counter()
                result = client.search(subject, item["query"], k=K, rerank=rerank)
                latencies_ms.append((time.perf_counter() - t_q) * 1000.0)
                hits.append([(h.relative_path, h.page, h.score) for h in result.hits])

            job_counts = _collect_job_counts(client)

            _stop_server(groundly_bin, env)
            stopped = True
        finally:
            if not stopped:
                with contextlib.suppress(SystemExit):  # the first error says more
                    _stop_server(groundly_bin, env)

    scored = metrics(labelled, hits, k=K)
    ranks = query_ranks(labelled, hits, k=K)
    if saved is None:
        memory_diag = sampler.diagnostics()
        measured = {
            "index_s": index_s,
            "peak_rss_mb": peak_rss_mb,
            "peak_footprint_mb": peak_footprint_mb,
            "complete_peak_footprint_mb": memory_diag["complete_peak_footprint_mb"],
            "memory_diagnostics": memory_diag,
            "process_tree": sampler.process_tree(),
        }
    else:
        record = prepared.home_record(saved, readings)
        first = record["first"][subject]
        measured = {
            "index_s": first["seconds"],
            "peak_footprint_mb": first["peak_footprint_mb"],
            "home": record,
        }
    p50_ms = _percentile(latencies_ms, 0.50)
    p95_ms = _percentile(latencies_ms, 0.95)
    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    # The label stays last: `_default_control_path` finds a control report by its ending.
    out_path = RESULTS_DIR / f"{ts}-{preset}-{label}.json"
    payload = {
        "label": label,
        "preset": preset,
        "built_with": built_with,
        "index_bytes": index_bytes,
        "timestamp": ts,
        "corpus": str(corpus),
        "corpus_digest": digest,
        "queries": str(queries_path),
        "query_count": len(labelled),
        "k": K,
        "rerank": not no_rerank,
        "pins": _pinned_models(preset),
        "hardware": _hardware_info(),
        "metrics": scored,
        "per_query_ranks": ranks,
        "p50_ms": p50_ms,
        "p95_ms": p95_ms,
        "load_s": load_s,
        **measured,
        "job_counts": job_counts,
        "latencies_ms": latencies_ms,
        "hits": hits,
    }
    out_path.write_text(json.dumps(payload, indent=2) + "\n")

    summary = {
        **scored,
        "p50_ms": p50_ms,
        "p95_ms": p95_ms,
        **{k: measured.get(k) for k in ("index_s", "peak_rss_mb", "peak_footprint_mb")},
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
    ap.add_argument("--phase-5a", action="store_true", help="Run the full Phase 5a trial suite")
    ap.add_argument("--trials", type=int, default=3, help="Number of trials for --phase-5a")
    ap.add_argument("--control", type=Path, default=None, help="Phase 4 control report JSON")
    add_preset_argument(ap)
    from bench import prepared  # it builds on this module

    prepared.add_home_argument(ap)
    args = ap.parse_args(argv)
    prepared.require_home(args.preset, args.home)
    if args.phase_5a and args.home is not None:
        ap.error("--phase-5a makes its own homes")
    if args.phase_5a and args.preset != "default":
        ap.error("--phase-5a measures the default index only")
    if args.phase_5a:
        out_path = run_phase_5a(
            label=args.label,
            queries_path=args.queries,
            corpus=args.corpus,
            trials=args.trials,
            no_rerank=args.no_rerank,
            control_path=args.control,
        )
        payload = json.loads(out_path.read_text())
        if not payload["evaluation"]["accepted"] or not payload["failure_recovery"]["passed"]:
            raise SystemExit(1)
        return
    run_bench(
        label=args.label,
        queries_path=args.queries,
        corpus=args.corpus,
        no_rerank=args.no_rerank,
        preset=args.preset,
        **({} if args.home is None else {"saved": args.home}),
    )


if __name__ == "__main__":
    main()
