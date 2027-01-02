"""A benchmark home, saved after its courses are read, so that a later run reuses the
extractions. A saved home holds course text: it stays in an ignored `bench/results` folder, and
a run only ever copies it."""

import argparse
import contextlib
import hashlib
import inspect
import json
import shutil
import subprocess
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import groundly_rag
from groundly_client import Client
from groundly_contracts.runtime import read_start

from bench.retrieval.run import (
    MemorySampler,
    _dump_logs,
    _git,
    _prepare_models,
    _start_and_prepare,
    _stop_server,
    preset_engine,
    reference_folder,
)

REFERENCE = reference_folder()
COURSES = ("apd", "passc")
RECORD = "prepared.json"
# A cause and the kind it is counted as, the first that matches. A cause of the computer is one
# that another run of the same files may not meet.
KINDS = (
    ("'s model isn't installed", "computer"),
    ("'s model couldn't be loaded", "computer"),
    ("the GPU failed while", "computer"),
    (" stopped while reading page", "computer"),
    ("reached its output limit", "output limit"),
    ("gave no answer", "no answer"),
    ("answer couldn't be read", "unreadable answer"),
    ("parser failed:", "other"),
    (" failed:", "error"),
    ("extraction timed out", "timeout"),
    ("no readable text", "no text"),
)


@dataclass(frozen=True)
class Reading:
    seconds: float
    peak_footprint_mb: float
    files: int  # indexed or failed
    read: int  # extraction cache misses
    reused: int  # extraction cache hits
    failed: dict[str, int]  # kind of cause -> files
    failed_files: frozenset[str]  # relative paths; never written into a result


def require_home(preset: str, saved: Path | None) -> None:
    """Another engine takes hours to read a course, so it is read once, into a saved home."""
    if saved is None and preset_engine(preset):
        raise SystemExit("--home is needed for this preset")


def add_home_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--home", type=Path, help="Folder of a saved home, made if it is empty")


def failure_kinds(causes: Iterable[str]) -> dict[str, int]:
    return dict(
        Counter(next((kind for part, kind in KINDS if part in cause), "other") for cause in causes)
    )


def reading_code(preset: str) -> list[Path]:
    """The files whose change makes a saved extraction of this preset old."""
    package = Path(groundly_rag.__file__).parent
    names = ("extraction/extract_worker.py", "extraction/formats.py", "document.py")
    names = (*names, "document_io.py", "extraction/failures.py")
    files = [package / name for name in names]
    if engine := preset_engine(preset):
        files.append(Path(inspect.getfile(engine.read_pages)))
    return files


def _code_digest(preset: str) -> str:
    found = hashlib.sha256()
    for path in reading_code(preset):
        found.update(hashlib.sha256(path.read_bytes()).digest())
    return found.hexdigest()


def _newest_job(client: Client, subject: str) -> int | None:
    jobs = client.jobs().jobs  # newest first
    return next((j.id for j in jobs if j.kind == "index" and j.subject == subject), None)


def index_course(
    groundly_bin: str,
    env: dict[str, str],
    home: Path,
    pid: int,
    subject: str,
    folder: Path | None,
    preset: str,
) -> Reading:
    """One index job, judged by what Core recorded: `groundly index` also exits 1 when a file
    failed. Without a folder the course's sources are indexed again."""
    info = read_start()
    assert info is not None
    client = Client(info.url)
    before = _newest_job(client, subject)
    command = [groundly_bin, "index", subject, *([str(folder)] if folder else [])]
    sampler = MemorySampler(pid)
    started = time.perf_counter()
    sampler.start()
    try:
        subprocess.run([*command, "--index", preset], env=env, check=False)
    finally:
        _, peak_footprint_mb = sampler.stop()
    seconds = time.perf_counter() - started
    job_id = _newest_job(client, subject)
    if job_id is None or job_id == before:
        _dump_logs(home)
        raise SystemExit(f"groundly index {subject} started no job")
    job = client.job(job_id)
    if job.state != "succeeded":
        _dump_logs(home)
        raise SystemExit(f"groundly index {subject} ended {job.state}")
    if job.unavailable_sources:
        raise SystemExit(f"{subject}: the course folder the home indexed can't be reached")
    failed = [item for item in job.items if item.status == "failed"]
    kinds = failure_kinds(item.error or "" for item in failed)
    if failed and not preset_engine(preset):
        raise SystemExit(f"{subject}: {len(failed)} files failed: {kinds}")
    return Reading(
        seconds=seconds,
        peak_footprint_mb=peak_footprint_mb,
        files=sum(item.status in ("indexed", "failed") for item in job.items),
        read=job.cache.misses,
        reused=job.cache.hits,
        failed=kinds,
        failed_files=frozenset(item.relative_path for item in failed),
    )


def _check(folder: Path, preset: str) -> None:
    try:
        record = json.loads((folder / RECORD).read_text())
    except (OSError, ValueError) as exc:
        raise SystemExit(f"{folder} holds no prepared home") from exc
    if record["preset"] != preset:
        raise SystemExit(
            f"the home in {folder} was made for the preset `{record['preset']}`, not `{preset}`"
        )
    if record["code"] != _code_digest(preset):
        raise SystemExit(f"the code that reads files changed since the home in {folder} was made")


def _without_models(home: Path):
    return lambda folder, _: ["models"] if Path(folder) == home else []


def _save(
    home: Path, folder: Path, partial: Path, preset: str, code: str, readings: dict[str, Reading]
) -> None:
    """Renamed into place last, so that a cut run leaves no home."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(home, partial, symlinks=True, ignore=_without_models(home))
    first = {
        name: {**asdict(r), "failed_files": sorted(r.failed_files)} for name, r in readings.items()
    }
    commit = _git("rev-parse", "HEAD")
    record = {"preset": preset, "first": first, "commit": commit, "code": code}
    (partial / RECORD).write_text(json.dumps(record, indent=2) + "\n")
    partial.rename(folder)


def open_home(
    groundly_bin: str,
    home: Path,
    env: dict[str, str],
    port: int,
    preset: str,
    saved: Path | None,
) -> dict[str, Reading]:
    """Starts Groundly in `home` and leaves it running with both courses indexed; returns this
    run's reading of each. An empty `saved` is filled from it, a filled one is copied first."""
    folder = partial = None
    reuse = False
    if saved is not None:
        folder = saved.resolve()
        if not any(p.name == "results" and p.parent.name == "bench" for p in folder.parents):
            raise SystemExit(f"{saved} holds course text: give a folder under bench/results")
        partial = folder.with_name(f"{folder.name}.partial")
        if partial.exists():
            shutil.rmtree(partial)
        reuse = folder.is_dir() and any(folder.iterdir())
    if folder is not None and reuse:
        _check(folder, preset)
        # `copy` keeps no dates: macOS removes temporary files that look older than 3 days.
        shutil.copytree(folder, home, symlinks=True, dirs_exist_ok=True, copy_function=shutil.copy)
        (home / RECORD).unlink()
        for name in COURSES:
            shutil.rmtree(home / "subjects" / name / "representations", ignore_errors=True)
    code = _code_digest(preset)
    _prepare_models(home, preset)
    try:
        pid = _start_and_prepare(groundly_bin, home, env, port)
        readings = {
            name: index_course(
                groundly_bin,
                env,
                home,
                pid,
                name,
                None if reuse else REFERENCE / f"{name}-materials",
                preset,
            )
            for name in COURSES
        }
        if folder is not None and partial is not None and not reuse:
            _stop_server(groundly_bin, env)
            _save(home, folder, partial, preset, code, readings)
            _start_and_prepare(groundly_bin, home, env, port)
    except BaseException:
        with contextlib.suppress(SystemExit):  # the first error says more
            _stop_server(groundly_bin, env)
        raise
    return readings


def home_record(saved: Path, readings: dict[str, Reading]) -> dict[str, Any]:
    """What a result says of a home: time and memory come from its first reading only."""
    first = json.loads((saved / RECORD).read_text())["first"]
    for reading in first.values():
        del reading["failed_files"]
    counts = ("files", "read", "reused", "failed")
    now = {name: {k: getattr(r, k) for k in counts} for name, r in readings.items()}
    return {"first": first, "now": now}
