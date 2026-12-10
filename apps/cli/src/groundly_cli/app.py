"""The `groundly` command: start and stop the server, and talk to it over HTTP."""

import os
import signal
import subprocess
import sys
import time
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
    deadline = time.monotonic() + 20
    while start_path().exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    if start_path().exists():
        raise _fail("Groundly did not stop within 20 s")
    typer.echo("Groundly stopped")


@app.command()
def index(subject: str, path: Path) -> None:
    """Index a file or folder into SUBJECT."""
    try:
        result = Client().index(subject, path)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    for f in result.files:
        if f.status == "indexed":
            typer.echo(f"indexed  {f.relative_path}  ({f.pages} pages, {f.chunks} chunks)")
        else:
            typer.echo(f"{f.status:<8} {f.relative_path}  — {f.error}")
    if any(f.status == "failed" for f in result.files):
        raise typer.Exit(1)


@app.command()
def search(subject: str, query: str, k: Annotated[int, typer.Option("-k", "--k")] = 8) -> None:
    """Search SUBJECT's materials."""
    try:
        result = Client().search(subject, query, k)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    for n, hit in enumerate(result.hits, 1):
        typer.echo(f"{n}. {hit.uri}  ({hit.score:.3f})")
        if hit.heading_path:
            typer.echo(f"   {hit.heading_path}")
        typer.echo(f"   {hit.text[:300]}")


@app.command()
def mcp() -> None:
    """Serve Groundly's MCP tools on stdio, relayed to the running server."""
    os.execv(sys.executable, [sys.executable, "-m", "groundly_mcp"])


def main() -> None:
    app()
