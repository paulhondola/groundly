"""Test stub for the model fetch subprocess: logs argv and env, then acts by model name."""

import json
import os
import signal
import sys
import time
from pathlib import Path

from groundly_rag.embedding.mlx_xlmr import mlx_available
from groundly_rag.lifeline import exit_at_eof
from groundly_rag.models.catalog import catalog

DEFAULT_REVISION = "000000000001"


def _target_folder(root: Path, name: str) -> str:
    folders_file = root / "folders.json"
    if folders_file.is_file():
        mapping = json.loads(folders_file.read_text(encoding="utf-8"))
        if name in mapping:
            return mapping[name]
    specs = catalog(mlx=mlx_available())
    if name in specs:
        return specs[name].folder
    return DEFAULT_REVISION


def _wait_if_held(root: Path, name: str) -> None:
    started = root / f"{name}.started"
    started.write_text(str(os.getpid()), encoding="utf-8")
    hold = root / f"{name}.hold"
    if hold.exists():
        deadline = time.monotonic() + 10.0
        while hold.exists():
            if time.monotonic() >= deadline:
                raise RuntimeError(f"timed out waiting for {hold.name} to be released")
            time.sleep(0.01)


def _install(root: Path, name: str) -> None:
    folder = _target_folder(root, name)
    dest = root / name / folder
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "marker.txt").write_text(name, encoding="utf-8")


def main() -> int:
    exit_at_eof(sys.stdin.buffer, grace=0)
    name = sys.argv[1]
    root = Path(sys.argv[2])

    calls_dir = root / "calls"
    calls_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "name": name,
        "argv": sys.argv[1:],
        "env": dict(os.environ),
        "pid": os.getpid(),
    }
    (calls_dir / f"{time.monotonic_ns()}-{os.getpid()}.json").write_text(
        json.dumps(record), encoding="utf-8"
    )

    if name == "kill":
        os.kill(os.getpid(), signal.SIGKILL)
        return 1

    if name == "bad":
        once = root / ".bad-failed-once"
        if not once.exists():
            once.touch()
            print("boom", file=sys.stderr)
            return 1
        _install(root, name)
        return 0

    if name in ("pair-a", "pair-b"):
        other = "pair-b" if name == "pair-a" else "pair-a"
        (root / f"{name}.started").write_text(str(os.getpid()), encoding="utf-8")
        deadline = time.monotonic() + 10.0
        while not (root / f"{other}.started").exists():
            if time.monotonic() >= deadline:
                print(f"timed out waiting for {other}", file=sys.stderr)
                return 1
            time.sleep(0.01)
        _install(root, name)
        return 0

    if name == "slow-fail":
        _wait_if_held(root, name)
        print("boom", file=sys.stderr)
        return 1

    if name.startswith("slow-"):
        _wait_if_held(root, name)
        _install(root, name)
        return 0

    if (root / f"{name}.hold").exists():
        _wait_if_held(root, name)

    fail = root / f"{name}.fail"
    if fail.exists():
        reason = fail.read_text(encoding="utf-8").strip() or "boom"
        print(reason, file=sys.stderr)
        return 1

    _install(root, name)
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
