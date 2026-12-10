"""The `groundly` command: start and stop the server, and talk to it over HTTP."""

import os
import signal
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Annotated

import typer
from groundly_client import Client, GroundlyError, NotRunning
from groundly_contracts.runtime import home, read_start, start_path

app = typer.Typer(no_args_is_help=True, add_completion=False)


def _fail(message: str) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(1)


@app.command()
def start() -> None:
    """Start Groundly in the background."""
    running = read_start()
    if running is not None:
        typer.echo(f"Groundly is already running at {running.url}")
        return
    log_path = home() / "logs" / "server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "ab") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "groundly_server"],
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            lines = log_path.read_text(errors="replace").strip().splitlines()
            raise _fail(lines[-1] if lines else f"Groundly exited with code {proc.returncode}")
        info = read_start()
        if info is not None:
            try:
                Client(info.url).status()
            except NotRunning:
                pass
            else:
                typer.echo(f"Groundly is running at {info.url}/")
                return
        time.sleep(0.2)
    raise _fail(f"Groundly did not start within 60 s — see {log_path}")


@app.command()
def status() -> None:
    """Show whether Groundly and its RAG service are running."""
    info = read_start()
    try:
        s = Client().status()
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    assert info is not None
    typer.echo(f"Groundly {s.version} at {info.url} — RAG {s.rag}")


@app.command()
def stop() -> None:
    """Stop Groundly and its RAG service."""
    info = read_start()
    if info is None:
        raise _fail(str(NotRunning()))
    os.kill(info.pid, signal.SIGTERM)

    # On Windows SIGTERM terminates Core outright, so it never removes start.json itself.
    def running() -> bool:
        return read_start() is not None if os.name == "nt" else start_path().exists()

    deadline = time.monotonic() + 20
    while running() and time.monotonic() < deadline:
        time.sleep(0.2)
    if running():
        raise _fail("Groundly did not stop within 20 s")
    start_path().unlink(missing_ok=True)
    typer.echo("Groundly stopped")


@app.command()
def index(
    subject: str,
    folder: Annotated[Path | None, typer.Argument()] = None,
    name: Annotated[str | None, typer.Option("--name", help="Source name for a new folder")] = None,
    verbose: Annotated[bool, typer.Option("-v", "--verbose", help="Also list unchanged")] = False,
) -> None:
    """Link FOLDER to SUBJECT (if new) and index it; without FOLDER, re-index every source."""
    if name is not None and folder is None:
        raise _fail("--name names a new folder — pass the FOLDER to link too")
    try:
        result = Client().index(subject, folder, name)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    if result.linked is not None and folder is not None:
        typer.echo(f"linked {result.linked} → {folder.resolve()}")
    for source in result.unavailable_sources:
        typer.echo(f"source {source} is unavailable — its folder is missing; its files are kept")
    for f in result.files:
        path = f"{f.source}/{f.relative_path}"
        if f.status == "unchanged" and not verbose:
            continue
        if f.status == "indexed":
            typer.echo(f"indexed  {path}  ({f.pages} pages, {f.chunks} chunks)")
        else:
            typer.echo(f"{f.status:<8} {path}" + (f"  — {f.error}" if f.error else ""))
    count = Counter(f.status for f in result.files)
    typer.echo(
        f"{count['indexed']} indexed, {count['unchanged']} unchanged, "
        f"{count['missing']} missing, {count['failed']} failed"
    )
    if count["failed"]:
        raise typer.Exit(1)


@app.command()
def search(subject: str, query: str, k: Annotated[int, typer.Option("-k", "--k")] = 8) -> None:
    """Search SUBJECT's materials."""
    try:
        result = Client().search(subject, query, k)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    for n, hit in enumerate(result.hits, 1):
        mark = "" if hit.available else "  [unavailable]"
        typer.echo(f"{n}. {hit.uri}  ({hit.score:.3f}){mark}")
        if hit.heading_path:
            typer.echo(f"   {hit.heading_path}")
        typer.echo(f"   {hit.text[:300]}")


@app.command()
def subjects() -> None:
    """List subjects with their titles, materials and unavailable sources."""
    try:
        result = Client().subjects()
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    for s in result.subjects:
        parts = [s.name, *([s.title] if s.title else []), f"{s.materials} materials"]
        if unavailable := [src.name for src in s.sources if not src.available]:
            parts.append(f"unavailable: {', '.join(unavailable)}")
        typer.echo("  ".join(parts))
    for b in result.broken:
        typer.echo(f"{b.name}: {b.error}", err=True)


@app.command()
def title(subject: str, title: str) -> None:
    """Set SUBJECT's TITLE, a label shown beside its name."""
    try:
        info = Client().title(subject, title)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"{info.name}: {info.title}")


@app.command()
def remove(
    subject: str,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Do not ask first")] = False,
) -> None:
    """Remove SUBJECT: its index, questions and progress. Linked folders are not touched."""
    if not yes:
        typer.confirm(
            f"Remove {subject}? Its index, questions and progress are deleted; "
            "linked folders are not touched.",
            abort=True,
        )
    try:
        result = Client().remove(subject)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"removed {result.subject}")


@app.command()
def mcp() -> None:
    """Serve Groundly's MCP tools on stdio, relayed to the running server."""
    os.execv(sys.executable, [sys.executable, "-m", "groundly_mcp"])


def main() -> None:
    app()
