"""Runs the retrieval benchmark, or indexes a course, on a rented Google Colab T4.

    uv run --locked python -m bench.colab bench --runs 3 [-- ARGS for bench.retrieval.run]
    uv run --locked python -m bench.colab index FOLDER --name NAME

Needs the `colab` command, signed in. It sends course files to Google, so it asks every time.
The machine runs the commit checked out here, which must be on GitHub, and is always stopped."""

import argparse
import os
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

from groundly_contracts.rag import SubjectName
from pydantic import TypeAdapter, ValidationError

from bench.retrieval.run import ROOT, validate_corpus

CORPUS = ROOT / "bench" / "reference" / "apd-materials"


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
