"""Runs the retrieval benchmark, or indexes a course, on a rented Google Colab T4.

    uv run --locked python -m bench.colab bench --runs 3 [-- ARGS for bench.retrieval.run]
    uv run --locked python -m bench.colab index FOLDER --name NAME

Needs the `colab` command, signed in. It sends course files to Google, so it asks every time.
The machine runs the commit checked out here, which must be on GitHub, and is always stopped."""

import argparse
import contextlib
import os
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from groundly_contracts.rag import SubjectName
from pydantic import TypeAdapter, ValidationError

from bench.retrieval.run import ROOT, validate_corpus

CORPUS = ROOT / "bench" / "reference" / "apd-materials"
RETRY_S = 5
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
    _git(root, "fetch", "-q", "origin")
    commit = _git(root, "rev-parse", "HEAD")
    if not _git(root, "branch", "-r", "--contains", commit):
        raise SystemExit(f"commit {commit[:8]} isn't on GitHub, where the machine gets it: push it")
    return commit


def pack(folder: Path, archive: Path) -> Packed:
    """Every regular file of `folder`, under the folder's own name. Python's tarfile, because
    macOS `tar` adds `._` files, which would change the APD digest."""

    def anonymous(member: tarfile.TarInfo) -> tarfile.TarInfo:
        member.uid = member.gid = 0
        member.uname = member.gname = ""
        return member

    files = size = links = 0
    with tarfile.open(archive, "w:gz") as out:
        for here, folders, names in os.walk(folder):
            for path in sorted(Path(here, name) for name in [*folders, *names]):
                if path.is_symlink():
                    links += 1
                elif path.is_file():
                    out.add(path, Path(folder.name, path.relative_to(folder)), filter=anonymous)
                    files += 1
                    size += path.stat().st_size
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
    def __init__(self, name: str) -> None:
        self.name = name
        self.endpoint: str | None = None

    def run(self, code: str) -> str:
        return _colab("exec", "-s", self.name, code=code, timeout=120)

    def send(self, local: Path, remote: str) -> None:
        _colab("upload", "-s", self.name, str(local), remote)

    def fetch(self, remote: str, local: Path) -> None:
        _colab("download", "-s", self.name, remote, str(local))

    def stop(self) -> None:
        """Stops the machine and checks that it is gone. An empty list alone proves nothing:
        `colab` also prints one when its sign-in has expired."""
        for attempt in range(3):
            if attempt:
                time.sleep(RETRY_S)
            with contextlib.suppress(ColabError):
                if self._told_to_stop():
                    listed = _machines()
                    if self.endpoint not in listed and self.name not in listed.values():
                        return
        target = self.endpoint or self.name
        raise SystemExit(
            f"The machine {self.name} ({target}) may still be running and costing compute units. "
            f"Stop it with: colab stop -s {target}"
        )

    def _told_to_stop(self) -> bool:
        unknown = False
        for target in filter(None, (self.name, self.endpoint)):
            try:
                _colab("stop", "-s", target, timeout=60)
                return True
            except ColabError as exc:
                unknown = "not found" in str(exc)
        return unknown


def _create(name: str) -> None:
    before = _machines()
    try:
        _colab("new", "-s", name, "--gpu", "T4")
    except ColabError as exc:
        left = ""
        with contextlib.suppress(ColabError):
            for endpoint in _machines().keys() - before.keys():
                left += f"\nA new machine is listed. If it is yours: colab stop -s {endpoint}"
        raise SystemExit(f"No machine: {exc}{left}") from None


@contextlib.contextmanager
def rented(name: str) -> Iterator[Machine]:
    """A Colab T4 that is stopped however the block ends, also by Ctrl-C or a closed terminal."""
    before = {number: signal.signal(number, _interrupt) for number in STOP_SIGNALS}
    machine = None
    try:
        with _uninterrupted():
            _create(name)
            machine = Machine(name)
        print(f"Machine {name} is running. If this computer dies: colab stop -s {name}", flush=True)
        machine.endpoint = next((e for e, n in _machines().items() if n == name), None)
        yield machine
    finally:
        try:
            if machine is not None:
                with _uninterrupted():
                    machine.stop()
                print("Machine stopped.", flush=True)
        finally:
            for number, handler in before.items():
                signal.signal(number, handler)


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
    with tempfile.TemporaryDirectory(prefix="groundly-colab-") as tmp:
        archive = Path(tmp) / "course.tgz"
        packed = pack(folder, archive)
        print(f"Commit {commit[:8]}, Tesla T4.")
        ask(folder, packed)


if __name__ == "__main__":
    main()
