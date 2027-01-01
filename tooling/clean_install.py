"""Installs one Groundly into an empty folder and uses it from `start` to `stop`.

python clean_install.py <wheel or requirement> --version V [--python 3.14] [--corpus FOLDER]
    [--models FOLDER] [--start-only]

It needs only the standard library and runs from any folder.
"""

import argparse
import contextlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

PACKAGES = ["cli", "mcp", "server", "client", "contracts", "telemetry", "bridge", "rag", "sandbox"]
MODELS = ("bge-m3", "bge-reranker-v2-m3", "docling")
SKILLS = ("groundly-map", "groundly-questions", "groundly-grade")
QUERY = "circular wait deadlock conditions"
PAGE = "groundly://demo/corpus/Lectures/01-processes.pdf#page=3"
# Run by the installed Python, which has fastmcp.
RELAY = """\
import asyncio, json, os, sys
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

async def main():
    transport = StdioTransport(command="groundly", args=["mcp"], env=dict(os.environ))
    async with Client(transport) as relay:
        result = await relay.call_tool("get_page", {"uri": sys.argv[1]})
    print(json.dumps(result.structured_content["result"]))

asyncio.run(main())
"""
OWN = """\
import json
from importlib.metadata import distributions
from importlib.util import find_spec

found = {n: getattr(find_spec("groundly_" + n), "origin", None) for n in PACKAGES}
names = {d.metadata["Name"] for d in distributions()}
print(json.dumps([found, sorted(n for n in names if n.startswith("groundly"))]))
"""


def _processes(folders: tuple[Path, ...]) -> list[tuple[int, str]]:
    """Every process whose command line contains one of the folders, but this one and its
    parents."""
    listing = subprocess.run(
        ["ps", "-axww", "-o", "pid=,ppid=,command="], capture_output=True, text=True, check=True
    ).stdout
    rows = {}
    for line in listing.splitlines():
        pid, parent, command = line.split(None, 2)
        rows[int(pid)] = (int(parent), command)
    mine, pid = set(), os.getpid()
    while pid in rows and pid not in mine:
        mine.add(pid)
        pid = rows[pid][0]
    return [
        (pid, command)
        for pid, (_, command) in rows.items()
        if pid not in mine and any(str(folder) in command for folder in folders)
    ]


def left_over(*folders: Path) -> list[str]:
    """The command lines of running processes that contain one of these paths."""
    return [command for _, command in _processes(folders)]


def check(ok: object, cause: str) -> None:
    if not ok:
        raise RuntimeError(cause)


def run(command: list[str], env: dict[str, str], cwd: Path) -> str:
    result = subprocess.run(
        command,
        env=env,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1800,
        check=False,
    )
    said = (result.stderr.strip() or result.stdout.strip()).splitlines()
    check(
        result.returncode == 0,
        f"`{' '.join(command[:3])}` exited with {result.returncode}: {said[-1] if said else ''}",
    )
    return result.stdout


def free_port() -> int:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        return server.getsockname()[1]


def pages(port: int) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(path: str) -> tuple[str, str]:
        with opener.open(f"http://127.0.0.1:{port}{path}", timeout=30) as response:
            check(response.status == 200, f"{path} gave {response.status}")
            return response.headers.get_content_type(), response.read().decode("utf-8", "replace")

    for path in ("/", "/s/demo"):
        kind, body = get(path)
        check(kind == "text/html", f"{path} is {kind}, not HTML")
        assets = set(re.findall(r"""/_app/[^"'\s)]+""", body))
        check(assets, f"{path} names nothing under /_app/")
        for asset in sorted(assets):
            # Core answers a missing file with the page, and 200.
            check(get(asset)[0] != "text/html", f"{asset} is missing: the page answers for it")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("what", help="a wheel or a requirement")
    parser.add_argument("--version", required=True)
    parser.add_argument("--python", default="3.14")
    parser.add_argument("--corpus", type=Path)
    parser.add_argument("--models", type=Path)
    parser.add_argument("--start-only", action="store_true")
    args = parser.parse_args()
    if not args.start_only and not args.corpus:
        parser.error("--corpus is required without --start-only")
    # Every command runs in the temporary folder.
    what = str(Path(args.what).resolve()) if Path(args.what).is_file() else args.what
    corpus = args.corpus and args.corpus.resolve()
    models = args.models and args.models.resolve()

    # Resolved, because macOS links /var to /private/var.
    root = Path(tempfile.mkdtemp()).resolve()
    tools, bin_, home = root / "tools", root / "bin", root / "home"
    home.mkdir()
    port = free_port()
    installing = {
        name: value
        for name, value in os.environ.items()
        if name not in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME")
        and not name.startswith("UV_PROJECT")
    } | {"UV_TOOL_DIR": str(tools), "UV_TOOL_BIN_DIR": str(bin_)}
    env = {
        "PATH": f"{bin_}:/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(home),
        "GROUNDLY_HOME": str(home / ".groundly"),
        "GROUNDLY_PORT": str(port),
        "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        "LANG": os.environ.get("LANG", "en_US.UTF-8"),
    }
    python = str(tools / "groundly/bin/python")
    step = "install"

    def groundly(*argv: str) -> str:
        return run([str(bin_ / "groundly"), *argv], env, root)

    def passed(next_step: str) -> None:
        nonlocal step
        print(f"passed: {step}", flush=True)
        step = next_step

    try:
        uv = shutil.which("uv")
        check(uv, "uv is not on PATH")
        # With another Python, `ps` can show that one's path alone, and `left_over` finds nothing.
        install = [uv, "tool", "install", "--no-config", "--managed-python"]
        run([*install, "--python", args.python, what], installing, root)
        listed = run([uv, "tool", "list", "--no-config"], installing, root)
        line = next((x for x in listed.splitlines() if x.startswith("groundly ")), "nothing")
        check(line == f"groundly v{args.version}", f"installed {line}, not {args.version}")
        passed("start")

        groundly("start")
        answer = groundly("status").partition("\n")[0]
        expected = f"Groundly {args.version} at http://127.0.0.1:{port}"
        check(answer == expected, f"status says `{answer}`, not `{expected}`")
        passed("own packages")

        code = f"PACKAGES = {PACKAGES!r}\n{OWN}"
        found, ours = json.loads(run([python, "-P", "-c", code], env, root))
        elsewhere = [
            f"groundly_{name}"
            for name, origin in found.items()
            if not origin or not Path(origin).resolve().is_relative_to(tools)
        ]
        check(not elsewhere, f"not installed by this wheel: {', '.join(elsewhere)}")
        check(ours == ["groundly"], f"installed distributions of ours: {', '.join(ours)}")

        if not args.start_only:
            passed("models")
            for name in MODELS:
                if models and (models / name).is_dir():
                    shutil.copytree(models / name, home / ".groundly/models" / name)
            groundly("models", "install")
            passed("index")

            shutil.copytree(corpus, root / "corpus", ignore=lambda *_: ["expected.json"])
            groundly("index", "demo", str(root / "corpus"))
            passed("search")

            first = groundly("search", "demo", QUERY).partition("\n")[0]
            check(first.startswith(f"1. {PAGE}"), f"the first hit is `{first}`, not {PAGE}")
            passed("relay")

            chunks = json.loads(run([python, "-P", "-c", RELAY, PAGE], env, root))
            check(chunks, f"get_page gave no passage of {PAGE}")
            check(all(c["page"] == 3 for c in chunks), "get_page gave passages of other pages")
            check(
                any("circular wait" in c["text"].lower() for c in chunks),
                'no passage of the page says "circular wait"',
            )
            passed("skills")

            (home / ".claude").mkdir()
            groundly("skill", "install", "-y")
            states = groundly("skill").splitlines()
            wanted = [
                f"{name}: installed  ({home / folder / 'skills' / name / 'SKILL.md'})"
                for folder in (".agents", ".claude")
                for name in SKILLS
            ]
            check(sorted(states) == sorted(wanted), f"`groundly skill` says: {'; '.join(states)}")
            passed("page")

            pages(port)
        passed("stop")

        check(left_over(tools, home), "no running process is visible, so none would be found")
        groundly("stop")
        deadline = time.monotonic() + 10
        while (still := left_over(tools, home)) and time.monotonic() < deadline:
            time.sleep(0.5)
        check(not still, f"still running: {'; '.join(still)}")
        passed("")
    except Exception as exc:  # noqa: BLE001
        for log in sorted((home / ".groundly/logs").glob("*")):
            print(f"--- {log.name}")
            print("\n".join(log.read_text("utf-8", "replace").splitlines()[-20:]))
        print(f"failed: {step}: {' '.join(str(exc).split())}", flush=True)
        sys.exit(1)
    finally:
        # After a pass these find nothing to do.
        if (bin_ / "groundly").exists():
            with contextlib.suppress(Exception):
                groundly("stop")
        for pid, _ in _processes((tools, home)):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
