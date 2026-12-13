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
from groundly_contracts.api import FileOutcome, HitExplain, JobInfo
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


POLL_SECONDS = 0.5
_FINISHED = ("succeeded", "failed", "interrupted", "cancelled")


def _print_outcome(f: FileOutcome, verbose: bool) -> None:
    path = f"{f.source}/{f.relative_path}"
    if f.status == "unchanged" and not verbose:
        return
    if f.status == "indexed":
        pages = f"{f.pages} pages, " if f.pages is not None else ""
        typer.echo(f"indexed  {path}  ({pages}{f.chunks} chunks)")
    else:
        typer.echo(f"{f.status:<8} {path}" + (f"  — {f.error}" if f.error else ""))


def _summary(items: list[FileOutcome]) -> str:
    count = Counter(f.status for f in items)
    return (
        f"{count['indexed']} indexed, {count['unchanged']} unchanged, "
        f"{count['missing']} missing, {count['failed']} failed"
    )


def _cause(job: JobInfo) -> list[str]:
    """Why a job failed or was interrupted, ready to append after a dash."""
    cause = job.error or job.reason
    return [f"— {cause}"] if cause else []


def _print_unavailable(job: JobInfo) -> None:
    for source in job.unavailable_sources or []:
        typer.echo(
            f"source {source} is unavailable — its folder is missing or now leads elsewhere; its files are kept"
        )


def _follow(client: Client, job_id: int, verbose: bool) -> None:
    """Print each file as the job records it, then its summary and final state. Exits 0 only
    for a job that succeeded with no failed file; Ctrl-C leaves the job running."""
    seen = 0
    try:
        while True:
            job = client.job(job_id)
            for f in job.items[seen:]:
                _print_outcome(f, verbose)
            seen = len(job.items)
            if job.state in _FINISHED:
                break
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        typer.echo(f"still running — groundly jobs cancel {job_id}")
        raise typer.Exit(130) from None
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _print_unavailable(job)
    typer.echo(_summary(job.items))
    typer.echo(" ".join(["job", str(job_id), job.state, *_cause(job)]))
    if job.state != "succeeded" or any(f.status == "failed" for f in job.items):
        raise typer.Exit(1)


@app.command()
def index(
    subject: str,
    folder: Annotated[Path | None, typer.Argument()] = None,
    name: Annotated[str | None, typer.Option("--name", help="Source name for a new folder")] = None,
    verbose: Annotated[bool, typer.Option("-v", "--verbose", help="Also list unchanged")] = False,
) -> None:
    """Link FOLDER to SUBJECT (if new) and index it; without FOLDER, re-index every source."""
    client = Client()
    try:
        job = client.index(subject, folder, name)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"job {job.id} queued")
    if job.linked is not None and folder is not None:
        typer.echo(f"linked {job.linked} → {folder.resolve()}")
    _follow(client, job.id, verbose)


jobs_app = typer.Typer(help="List, cancel and retry indexing jobs.")
app.add_typer(jobs_app, name="jobs")


@jobs_app.callback(invoke_without_command=True)
def jobs(ctx: typer.Context) -> None:
    """List the newest 20 jobs."""
    if ctx.invoked_subcommand is not None:
        return
    client = Client()
    try:
        # ponytail: one request per listed job for its counts; add counts to JobInfo if slow.
        for job in client.jobs().jobs[:20]:
            items = client.job(job.id).items
            parts = [str(job.id), job.subject, job.state, _summary(items), *_cause(job)]
            typer.echo("  ".join(parts))
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc


@jobs_app.command("cancel")
def cancel_job(job_id: int) -> None:
    """Cancel job JOB_ID: a queued job at once, a running one after its current file."""
    try:
        job = Client().cancel_job(job_id)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"job {job.id} {job.state}")


@jobs_app.command("retry")
def retry_job(
    job_id: int,
    verbose: Annotated[bool, typer.Option("-v", "--verbose", help="Also list unchanged")] = False,
) -> None:
    """Retry a failed, interrupted or cancelled job, and follow the new one."""
    client = Client()
    try:
        job = client.retry_job(job_id)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"job {job.id} queued (retry of {job_id})")
    _follow(client, job.id, verbose)


def _format_explain(explain: HitExplain) -> str:
    parts = [
        f"{name} #{rank}" if rank is not None else f"{name} \u2014"
        for name, rank in explain.channels.items()
    ]
    parts.append(f"rrf {explain.fused_score:.4f} (#{explain.fused_rank})")
    if explain.rerank_score is not None:
        parts.append(f"rerank {explain.rerank_score:.2f}")
    return "   " + "   ".join(parts)


@app.command()
def search(
    subject: str,
    query: str,
    k: Annotated[int, typer.Option("-k", "--k")] = 8,
    explain: Annotated[
        bool, typer.Option("--explain", help="Show per-channel ranks and fused score")
    ] = False,
    no_rerank: Annotated[
        bool, typer.Option("--no-rerank", help="Return RRF order without cross-encoder reranking")
    ] = False,
) -> None:
    """Search SUBJECT's materials."""
    try:
        result = Client().search(subject, query, k, explain=explain, rerank=not no_rerank)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    explains = result.explain or []
    for n, hit in enumerate(result.hits, 1):
        mark = ("" if hit.available else "  [unavailable]") + ("  [stale]" if hit.stale else "")
        typer.echo(f"{n}. {hit.uri}  ({hit.score:.3f}){mark}")
        if explain and n - 1 < len(explains):
            typer.echo(_format_explain(explains[n - 1]))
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


models_app = typer.Typer(no_args_is_help=True, help="Inspect and manage local models.")
app.add_typer(models_app, name="models")


@models_app.command("unload")
def unload_models() -> None:
    """Stop the RAG service and free its model memory when idle."""
    try:
        result = Client().unload_models()
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    typer.echo("RAG stopped — its memory is free" if result.stopped else "RAG is not running")


def main() -> None:
    app()
