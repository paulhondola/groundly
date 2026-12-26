"""Whether two runs of one gate benchmark decided the same:

    uv run --locked python -m bench.acceptance.gate_decisions BASE NOW

BASE and NOW are result files in bench/results. Exits 1 on any difference. A difference is named
by keys and indexes only, never by a title, a file name or a passage."""

import argparse
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any


def _parts(base: Any, now: Any, name: str) -> Iterator[tuple[str, bool]]:
    """Every part of two runs' decisions, and whether it is equal. Dicts are walked by key and
    lists by index; a list inside a list is one part: a topic's rejection, a topic's passages,
    a query's hits."""
    if isinstance(base, dict) and isinstance(now, dict):
        for key in sorted(base.keys() | now.keys()):
            part = f"{name}.{key}" if name else key
            if key in base and key in now:
                yield from _parts(base[key], now[key], part)
            else:
                yield part, False
    elif isinstance(base, list) and isinstance(now, list) and base and len(base) == len(now):
        for i, (old, new) in enumerate(zip(base, now, strict=True)):
            if isinstance(old, dict):
                yield from _parts(old, new, f"{name}[{i}]")
            else:
                yield f"{name}[{i}]", old == new
    else:
        yield name, base == now


def differences(base: dict, now: dict) -> list[str]:
    """One line for each part of the two result files' `decisions` that differs."""
    return [name for name, equal in _parts(base["decisions"], now["decisions"], "") if not equal]


def _load(path: Path) -> dict:
    """A result file that can be compared: its run passed its bounds and saved its decisions."""
    result = json.loads(path.read_text())
    if result.get("failures") != []:
        raise SystemExit(f"{path.name}: this run didn't pass its bounds")
    if not result.get("decisions"):
        raise SystemExit(f"{path.name}: holds no decisions")
    return result


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Compare two runs of one gate benchmark.")
    ap.add_argument("base", type=Path)
    ap.add_argument("now", type=Path)
    args = ap.parse_args(argv)
    base, now = _load(args.base), _load(args.now)
    parts = list(_parts(base["decisions"], now["decisions"], ""))
    print(f"{sum(equal for _, equal in parts)} of {len(parts)} decisions equal")
    different = differences(base, now)
    for name in different:
        print(f"DIFFERS {name}")
    if different:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
