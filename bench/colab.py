"""Runs the retrieval benchmark, or indexes a course, on a rented Google Colab T4.

    uv run --locked python -m bench.colab bench --runs 3 [-- ARGS for bench.retrieval.run]
    uv run --locked python -m bench.colab index FOLDER --name NAME

Needs the `colab` command, signed in. It sends course files to Google, so it asks every time.
The machine runs the commit checked out here, which must be on GitHub, and is always stopped."""

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from groundly_contracts.rag import SubjectName
from groundly_contracts.runtime import home
from pydantic import TypeAdapter, ValidationError

from bench.retrieval.run import DEFAULT_CORPUS as CORPUS
from bench.retrieval.run import RESULTS_DIR, ROOT, validate_corpus

JOB = Path(__file__).with_name("colab_job.sh")
CONTENT = "/content"
# `colab` puts a whole file in one request, so a large one travels in parts.
PART_BYTES = 32 * 1024 * 1024
RETRY_S = 5
POLL_S = 5
QUIET_S = 600
LIMIT_S = 3 * 3600
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


class ColabError(Exception):
    """The `colab` command failed."""


@dataclass(frozen=True)
class Packed:
    files: int
    size: int
    links: int


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise SystemExit(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def commit_to_run(root: Path) -> str:
    if _git(root, "status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("there are uncommitted changes, and the machine would run without them")
    # A branch deleted on GitHub must not count: the machine's clone wouldn't have its commits.
    _git(root, "fetch", "-q", "--prune", "origin")
    commit = _git(root, "rev-parse", "HEAD")
    if not _git(root, "branch", "-r", "--contains", commit):
        raise SystemExit(f"commit {commit[:8]} isn't on GitHub, where the machine gets it: push it")
    return commit


def onnxruntime_version(root: Path) -> str:
    packages = tomllib.loads((root / "uv.lock").read_text())["package"]
    return next(p["version"] for p in packages if p["name"] == "onnxruntime")


def refuse_groundlys_own(folder: Path) -> None:
    """Groundly's folder holds the test history and other data that is never exported. Core
    refuses to link it too, but on the machine Core can't know where the files came from."""
    own = home()
    if own.exists() and (
        any(parent.samefile(own) for parent in (folder, *folder.parents))
        or any(parent.samefile(folder) for parent in own.resolve().parents)
    ):
        raise SystemExit(f"{folder} overlaps Groundly's own folder, {own}, which is never sent")


def pack(folder: Path, archive: Path) -> Packed:
    """Every regular file of `folder`, under the folder's own name. Python's tarfile, because
    macOS `tar` adds `._` files, which would change the APD digest."""

    def anonymous(member: tarfile.TarInfo) -> tarfile.TarInfo:
        member.uid = member.gid = 0
        member.uname = member.gname = ""
        return member

    def refuse(exc: OSError) -> None:
        raise SystemExit(f"can't read {exc.filename}: {exc.strerror}")

    files = size = links = 0
    try:
        with tarfile.open(archive, "w:gz") as out:
            for here, folders, names in os.walk(folder, onerror=refuse):
                for path in sorted(Path(here, name) for name in [*folders, *names]):
                    if path.is_symlink():
                        links += 1
                    elif path.name == "progress.db":
                        raise SystemExit(f"{path} is a Groundly test history, which is never sent")
                    elif path.is_file():
                        out.add(path, Path(folder.name, path.relative_to(folder)), filter=anonymous)
                        files += 1
                        size += path.stat().st_size
    except OSError as exc:
        refuse(exc)
    return Packed(files, size, links)


def ask(folder: Path, packed: Packed) -> None:
    print(
        f"This sends {packed.files} files ({packed.size / 1e6:.1f} MB) from {folder}\n"
        "to a Google Colab machine. Every file in the folder is sent. "
        "The machine is deleted at the end."
    )
    if packed.links:
        print(f"{packed.links} links are left out.")
    print("Send them? [y/N] ", end="", flush=True)
    if sys.stdin.readline().strip().lower() not in ("y", "yes"):
        raise SystemExit("Nothing was sent.")


def _colab(*args: str, code: str | None = None, timeout: float = 600) -> str:
    """Runs `colab` in a session of its own: a Ctrl-C in the terminal must reach only this
    script, or it would cut off a machine's creation and leave the machine running."""
    stdin = {"stdin": subprocess.DEVNULL} if code is None else {"input": code}
    try:
        done = subprocess.run(
            ["colab", *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
            start_new_session=True,
            check=False,
            **stdin,
        )
    except FileNotFoundError:
        raise SystemExit("the `colab` command isn't installed") from None
    except subprocess.TimeoutExpired:
        raise ColabError(f"colab {args[0]} gave no answer in {timeout:.0f} s") from None
    if done.returncode != 0:
        raise ColabError(f"colab {args[0]} failed: {done.stdout.strip()}")
    return done.stdout


def _transfer(*args: str) -> None:
    for attempt in range(3):
        try:
            _colab(*args)
            return
        except ColabError:
            if attempt == 2:
                raise
            time.sleep(RETRY_S)


def _machines() -> dict[str, str]:
    """Endpoint to name. The name is `?` once `colab` has lost it on this computer."""
    lines = re.findall(r"^\[(.+?)\] (\S+) \|", _colab("sessions", timeout=60), re.MULTILINE)
    return {endpoint: name for name, endpoint in lines}


def _interrupt(*_: object) -> None:
    """The first Ctrl-C ends the run. Later ones must not cut the stopping short."""
    for number in STOP_SIGNALS:
        signal.signal(number, signal.SIG_IGN)
    raise KeyboardInterrupt


@contextlib.contextmanager
def _uninterrupted() -> Iterator[None]:
    """Holds a Ctrl-C back until the block is done."""
    held: list[object] = []
    before = {n: signal.signal(n, lambda *_: held.append(None)) for n in STOP_SIGNALS}
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
    if held:
        _interrupt()


class Machine:
    """`others` are the endpoints that were listed before this machine was created."""

    def __init__(self, name: str, others: set[str]) -> None:
        self.name = name
        self.others = others
        self.endpoint: str | None = None

    def run(self, code: str) -> str:
        return _colab("exec", "-s", self.name, code=code, timeout=120)

    def send(self, local: Path, remote: str) -> None:
        _transfer("upload", "-s", self.name, str(local), remote)

    def fetch(self, remote: str, local: Path) -> None:
        _transfer("download", "-s", self.name, remote, str(local))

    def stop(self) -> None:
        """Stops the machine and checks that it is gone. An empty list alone proves nothing:
        `colab` also prints one when its sign-in has expired."""
        unnamed: set[str] = set()
        for attempt in range(3):
            if attempt:
                time.sleep(RETRY_S)
            with contextlib.suppress(ColabError):
                told = self._told_to_stop()
                listed = _machines()
                unnamed = {e for e, name in listed.items() if name == "?"} - self.others
                if told and self.endpoint not in listed and self.name not in listed.values():
                    return
        # Without an endpoint, a new machine that has lost its name is probably this one.
        targets = [self.endpoint] if self.endpoint else sorted(unnamed) or [self.name]
        raise SystemExit(
            f"The machine {self.name} may still be running and costing compute units. "
            f"Check with `colab sessions`, and stop it with: "
            + " or ".join(f"colab stop -s {target}" for target in targets)
            + "\nAn empty list can also mean that `colab` is no longer signed in."
        )

    def _told_to_stop(self) -> bool:
        """True once a stop worked, or `colab` knows neither the name nor the endpoint. An
        unknown name alone doesn't count: it can be lost while the machine runs."""
        for target in filter(None, (self.name, self.endpoint)):
            try:
                _colab("stop", "-s", target, timeout=60)
                return True
            except ColabError as exc:
                unknown = "not found" in str(exc)
        return unknown and self.endpoint is not None


def _create(name: str) -> Machine:
    before = set(_machines())
    try:
        _colab("new", "-s", name, "--gpu", "T4")
    except ColabError as exc:
        try:
            new = _machines().keys() - before
            left = [f"A new machine is listed. If it is yours: colab stop -s {e}" for e in new]
        except ColabError:
            left = ["A machine may have been left behind. Check with: colab sessions"]
        raise SystemExit("\n".join([f"No machine: {exc}", *left])) from None
    return Machine(name, before)


@contextlib.contextmanager
def rented(name: str) -> Iterator[Machine]:
    """A Colab T4 that is stopped however the block ends, also by Ctrl-C or a closed terminal."""
    before = {number: signal.signal(number, _interrupt) for number in STOP_SIGNALS}
    machine = None
    try:
        print("Renting a T4. This can't be interrupted, and can take some minutes.", flush=True)
        with _uninterrupted():
            machine = _create(name)
            print(
                f"Machine {name} is running. If this computer dies: colab stop -s {name}",
                flush=True,
            )
            machine.endpoint = next((e for e, n in _machines().items() if n == name), None)
        if machine.endpoint is None:
            raise ColabError("colab doesn't list the new machine")
        yield machine
    finally:
        # It is being stopped now, whatever else happens.
        for number in STOP_SIGNALS:
            signal.signal(number, signal.SIG_IGN)
        try:
            if machine is not None:
                machine.stop()
                print("Machine stopped.", flush=True)
        finally:
            for number, handler in before.items():
                signal.signal(number, handler)


def start_code(args: list[str]) -> str:
    """Starts the job. Its handle stays in the machine's Python, which answers the polls."""
    return f"""
import subprocess
job = subprocess.Popen(
    ["bash", {CONTENT + "/colab_job.sh"!r}, *{args!r}],
    cwd={CONTENT!r},
    stdin=subprocess.DEVNULL,
    stdout=open({CONTENT + "/job.log"!r}, "wb"),
    stderr=subprocess.STDOUT,
    start_new_session=True,
)
"""


def poll_code(offset: int) -> str:
    """Prints the job's state. The exit code is read first: once it is there, the rest is final."""
    return f"""
import json, os
state = {{"exit": job.poll()}}
state["files"] = sorted(os.listdir("{CONTENT}/out")) if os.path.isdir("{CONTENT}/out") else []
with open("{CONTENT}/job.log", "rb") as log:
    log.seek({offset})
    part = log.read(65536)
part = part[: part.rfind(b"\\n") + 1] or part
state["log"], state["offset"] = part.decode(errors="replace"), {offset} + len(part)
print("@@" + json.dumps(state))
"""


def send_course(machine: Machine, archive: Path) -> None:
    with archive.open("rb") as course:
        for number, part in enumerate(iter(lambda: course.read(PART_BYTES), b"")):
            piece = archive.with_name(f"course.tgz.{number:03}")
            piece.write_bytes(part)
            machine.send(piece, f"{CONTENT}/{piece.name}")
            piece.unlink()
    digest = archive.with_name("course.sha256")
    digest.write_text(f"{_sha256(archive)}  course.tgz\n")
    machine.send(digest, f"{CONTENT}/course.sha256")


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def follow(machine: Machine, log: list[str], receive: Callable[[str, list[str]], None]) -> int:
    """Prints the job's log until it ends and hands each finished run to `receive` once.
    A poll or a download that fails is tried again until all of them failed for QUIET_S."""
    start = time.time()  # not monotonic, which stands still while a Mac sleeps
    failing_since: float | None = None
    offset = 0
    received: set[str] = set()
    while True:
        try:
            answer = machine.run(poll_code(offset))
            state = json.loads(answer.partition("@@")[2].partition("\n")[0])
            offset = state["offset"]
            log.append(state["log"])
            print(state["log"], end="", flush=True)
            for name in state["files"]:
                if name.startswith("run-") and name not in received:
                    receive(name, state["files"])
                    received.add(name)
            if state["exit"] is not None and not state["log"]:
                return state["exit"]
            failing_since = None
        except (ColabError, json.JSONDecodeError) as exc:
            now = time.time()
            failing_since = failing_since or now
            if now - failing_since >= QUIET_S:
                raise ColabError(f"the machine gave no usable answer: {exc}") from None
        if time.time() - start >= LIMIT_S:
            raise ColabError(f"the job wasn't done after {LIMIT_S / 3600:g} hours")
        time.sleep(POLL_S)


def ocr_providers(record: str) -> str:
    """What the result says about OCR. Refuses one that isn't known to have used the GPU."""
    lines = [json.loads(line) for line in record.splitlines()]
    if "worker" not in lines:
        raise SystemExit("nothing recorded where OCR ran, so it may have been the CPU")
    sessions = [line for line in lines if line != "worker"]
    if not sessions:
        return "no page needed OCR"
    on_gpu = sum(providers[0] == "CUDAExecutionProvider" for providers in sessions)
    if on_gpu < len(sessions):
        raise SystemExit(
            f"{len(sessions) - on_gpu} of {len(sessions)} OCR sessions ran on the CPU, "
            "so this isn't a GPU result"
        )
    return f"{on_gpu} of {len(sessions)} sessions on CUDA"


def read_run(archive: Path, commit: str) -> tuple[dict[str, bytes], dict[str, object]]:
    """A finished run's files, and the machine it ran on. Nothing is unpacked to disk."""
    with tarfile.open(archive) as tar:
        files = {
            PurePosixPath(member.name).as_posix(): file.read()
            for member in tar
            if (file := tar.extractfile(member)) is not None
        }

    def text(name: str) -> str:
        return files.get(name, b"").decode(errors="replace").strip()

    ocr = ocr_providers(text("ocr.txt"))
    memory = [int(line) for line in text("memory.txt").split() if line.isdigit()]
    if not memory:
        raise SystemExit("the GPU's memory use wasn't recorded")
    gpu, _, driver = text("gpu.txt").partition(", ")
    return files, {
        "commit": commit,
        "gpu": gpu,
        "driver": driver,
        "cpu": text("cpu.txt"),
        "gpu_peak_mib": max(memory),
        "ocr": ocr,
    }


def _print_table(rows: list[dict]) -> None:
    line = "{:<4} {:>8} {:>8} {:>12} {:>14}  {}"
    print("\n" + line.format("Run", "index s", "p50 ms", "hit_exact@8", "GPU peak MiB", "OCR"))
    for number, row in enumerate(rows, 1):
        numbers = (row.get("index_s"), row.get("p50_ms"), row.get("metrics", {}).get("hit_exact@8"))
        shown = ["-" if n is None else f"{n:.{d}f}" for n, d in zip(numbers, (1, 1, 2))]
        print(line.format(number, *shown, row["colab"]["gpu_peak_mib"], row["colab"]["ocr"]))


def _run_job(archive: Path, args: list[str], receive: Callable[..., None]) -> str:
    """Rents a machine, runs the job on the course in `archive`, and returns the job's log."""
    log: list[str] = []
    try:
        with rented(time.strftime("groundly-bench-%m%d-%H%M%S")) as machine:
            send_course(machine, archive)
            machine.send(JOB, f"{CONTENT}/colab_job.sh")
            machine.run(start_code(args))
            code = follow(machine, log, lambda *found: receive(machine, *found))
            if code != 0:
                raise ColabError(f"the job on the machine failed with exit code {code}")
    except (ColabError, SystemExit) as exc:
        cause = str(exc)
        # A failed stop replaces the error that ended the run, so say both.
        if isinstance(exc.__context__, ColabError | SystemExit) and not exc.__suppress_context__:
            cause = f"{exc.__context__}\n{cause}"
        if not log:
            raise SystemExit(cause) from None
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        saved = RESULTS_DIR / time.strftime("%Y%m%dT%H%M%S-colab-failed.log")
        saved.write_text("".join(log))
        raise SystemExit(f"{cause}\nThe job's log: {saved}") from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    return "".join(log)


def run_bench(archive: Path, commit: str, runs: int, extra: list[str]) -> None:
    rows: list[dict] = []

    def receive(machine: Machine, name: str, _: list[str]) -> None:
        local = archive.with_name(name)
        machine.fetch(f"{CONTENT}/out/{name}", local)
        files, ran_on = read_run(local, commit)
        for path, content in files.items():
            if path.startswith("results/"):
                result = {**json.loads(content), "colab": ran_on}
                RESULTS_DIR.mkdir(parents=True, exist_ok=True)
                saved = RESULTS_DIR / PurePosixPath(path).name
                saved.write_text(json.dumps(result, indent=2) + "\n")
                print(f"Saved {saved}", flush=True)
                rows.append(result)

    _run_job(archive, [commit, onnxruntime_version(ROOT), "bench", str(runs), *extra], receive)
    if len(rows) < runs:
        raise SystemExit(f"only {len(rows)} of {runs} results arrived")
    _print_table(rows)


def run_index(archive: Path, commit: str, subject: str, folder: str, bundle: Path) -> None:
    ran_on: dict[str, object] = {}

    def receive(machine: Machine, name: str, listed: list[str]) -> None:
        local = archive.with_name(name)
        machine.fetch(f"{CONTENT}/out/{name}", local)
        files, facts = read_run(local, commit)
        whole = archive.with_name("bundle")
        with whole.open("wb") as joined:
            for part in (n for n in listed if n.startswith("bundle.")):
                machine.fetch(f"{CONTENT}/out/{part}", local)
                joined.write(local.read_bytes())
        if _sha256(whole) != files["bundle.sha256"].decode().split()[0]:
            raise SystemExit("the bundle's SHA-256 changed on the way, so it wasn't kept")
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        shutil.move(whole, bundle)
        print(f"Saved {bundle}", flush=True)
        ran_on.update(facts)

    args = [commit, onnxruntime_version(ROOT), "index", subject, folder]
    log = _run_job(archive, args, receive)
    if not ran_on:
        raise SystemExit("the job ended without a bundle")
    print("\n" + "\n".join(f"{key}: {value}" for key, value in ran_on.items()))
    print(f"Course: {bundle}\nImport it with: groundly import {bundle}")
    if failed := re.findall(r"^failed +(.+)$", log, re.MULTILINE):
        raise SystemExit("These files are not in it:\n" + "\n".join(failed))


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    extra: list[str] = []
    if "--" in argv:
        split = argv.index("--")
        argv, extra = argv[:split], argv[split + 1 :]
    parser = argparse.ArgumentParser(prog="python -m bench.colab")
    commands = parser.add_subparsers(dest="command", required=True)
    bench = commands.add_parser("bench", help="Run bench.retrieval.run on the APD course")
    bench.add_argument("--runs", type=int, default=3, help="Runs on the one machine")
    index = commands.add_parser("index", help="Index a folder and bring back its bundle")
    index.add_argument("folder", type=Path)
    index.add_argument("--name", required=True, help="The course's name in Groundly")
    args = parser.parse_args(argv)

    commit = commit_to_run(ROOT)
    if args.command == "bench":
        if args.runs < 1:
            raise SystemExit("--runs must be at least 1")
        if "--phase-5a" in extra:
            raise SystemExit("--phase-5a needs a memory reading that only macOS has: run it there")
        folder = CORPUS
        validate_corpus(folder)
    else:
        if extra:
            raise SystemExit("index takes no arguments after --")
        try:
            TypeAdapter(SubjectName).validate_python(args.name)
        except ValidationError:
            raise SystemExit(f"--name {args.name!r}: use letters, digits, '-' or '_'") from None
        folder = args.folder.expanduser().resolve()
        if not folder.is_dir():
            raise SystemExit(f"no folder at {folder}")
        refuse_groundlys_own(folder)
        bundle = RESULTS_DIR / f"{args.name}.groundly"
        if bundle.exists():
            raise SystemExit(f"{bundle} exists: move it, or choose another --name")
    with tempfile.TemporaryDirectory(prefix="groundly-colab-") as tmp:
        archive = Path(tmp) / "course.tgz"
        packed = pack(folder, archive)
        print(f"Commit {commit[:8]}, Tesla T4.")
        ask(folder, packed)
        if args.command == "bench":
            run_bench(archive, commit, args.runs, extra)
        else:
            run_index(archive, commit, args.name, folder.name, bundle)


if __name__ == "__main__":
    main()
