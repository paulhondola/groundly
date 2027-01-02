"""How many of `default`'s passages on PDFs and images each engine's index holds, from saved
homes. The result holds counts only, never a file's name or text."""

import argparse
import contextlib
import json
import platform
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from groundly_rag.extraction.extract_worker import PAGED_SUFFIXES
from groundly_rag.index_store import IndexStore

from bench.prepared import COURSES, _check
from bench.retrieval.citations import survival
from bench.retrieval.run import RESULTS_DIR, _git


def _copy_index(home: Path, course: str, preset: str, folder: Path) -> Path:
    """A saved home is never opened in place: opening a database can write beside it."""
    source = home / "subjects" / course / "representations" / preset / "index.db"
    folder.mkdir(parents=True)
    # `copy` keeps no dates: macOS removes temporary files that look older than 3 days.
    shutil.copy(source, folder / source.name)
    # The manifest says what the index was built with: it isn't opened without one.
    shutil.copy(source.with_name("manifest.json"), folder / "manifest.json")
    if (wal := source.with_name("index.db-wal")).is_file():
        shutil.copy(wal, folder / wal.name)
    return folder / source.name


def _in_missing_files(held: Path, other: Path) -> int:
    """`held`'s passages on PDFs and images of files that `other` doesn't hold."""
    with (
        contextlib.closing(IndexStore(held, read_only=True)) as mine,
        contextlib.closing(IndexStore(other, read_only=True)) as theirs,
    ):
        holds = {(f.source, f.relative_path, f.sha256) for f in theirs.indexed()}
        return sum(
            len(mine.file_passages(f.source, f.relative_path, f.sha256))
            for f in mine.indexed()
            if Path(f.relative_path).suffix.lower() in PAGED_SUFFIXES
            and (f.source, f.relative_path, f.sha256) not in holds
        )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--default", type=Path, required=True, help="Saved home of `default`")
    parser.add_argument(
        "--other", action="append", required=True, metavar="PRESET=HOME", help="Saved home"
    )
    args = parser.parse_args(argv)
    others = {name: Path(home) for name, _, home in (o.partition("=") for o in args.other)}
    for preset, home in {"default": args.default, **others}.items():
        _check(home, preset)

    engines: dict[str, dict[str, dict[str, int]]] = {}
    with tempfile.TemporaryDirectory(prefix="groundly-bench-") as tmp:
        for course in COURSES:
            held = _copy_index(args.default, course, "default", Path(tmp, course, "default"))
            for preset, home in others.items():
                other = _copy_index(home, course, preset, Path(tmp, course, "other", preset))
                engines.setdefault(preset, {})[course] = {
                    **survival(held, other, PAGED_SUFFIXES),
                    "in_missing_files": _in_missing_files(held, other),
                }

    report = {"commit": _git("rev-parse", "HEAD"), "platform": platform.platform()}
    text = json.dumps({**report, "engines": engines}, indent=2)
    print(text)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (RESULTS_DIR / f"{stamp}-engines-citations.json").write_text(text + "\n")


if __name__ == "__main__":
    main()
