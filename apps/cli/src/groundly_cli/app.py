"""The `groundly` command: start and stop the server, and talk to it over HTTP."""

import os
import signal
import subprocess
import sys
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import typer
from groundly_client import Client, GroundlyError, NotRunning
from groundly_contracts.api import (
    CacheUsage,
    FileOutcome,
    HitExplain,
    JobDetail,
    JobInfo,
    ModelInfo,
    ModelList,
    OtherCopy,
    RagStatus,
    RestorableCourse,
    RestoreChoice,
    RunInfo,
    ServiceStatus,
)
from groundly_contracts.runtime import home, read_start, stopped
from typer.core import TyperGroup

from groundly_cli.skill import skill_app

app = typer.Typer(no_args_is_help=True, add_completion=False)
app.add_typer(skill_app, name="skill")


def _inert(text: str) -> str:
    """Text the server sent can quote a bundle or a course file: no control character of it
    or direction override reaches the terminal. Line breaks and tabs become spaces, so words
    stay apart."""
    spaced = text.replace("\r\n", " ").translate(str.maketrans("\r\n\t", "   "))
    return "".join(
        c
        for c in spaced
        if unicodedata.category(c) != "Cc"
        and not ("\u202a" <= c <= "\u202e" or "\u2066" <= c <= "\u2069")
    )


def _echo(message: str, err: bool = False) -> None:
    """One line of output; every line goes through here."""
    typer.echo(_inert(message), err=err)


def _fail(message: str) -> typer.Exit:
    _echo(message, err=True)
    return typer.Exit(1)


@app.command()
def start() -> None:
    """Start Groundly in the background."""
    running = read_start()
    if running is not None:
        _echo(f"Groundly is already running at {running.url}")
        return
    log_path = home() / "logs" / "server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "ab") as log:
        proc = subprocess.Popen(
            [sys.executable, "-P", "-m", "groundly_server"],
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
                _echo(f"Groundly is running at {info.url}/")
                return
        time.sleep(0.2)
    raise _fail(f"Groundly did not start within 60 s — see {log_path}")


def _format_service(
    label: str, service: RagStatus | ServiceStatus, children: str, *extra: str
) -> str:
    """One service's line. A cause is shown in every state: a sandbox can run and still have
    none for this platform."""
    head = f"{label:<8}"
    if service.state == "not_answering":
        cause = f" ({service.cause})" if service.cause else ""
        return f"{head}not answering — run `groundly stop`, then `groundly start`{cause}"
    parts = [service.cause] if service.cause else []
    if service.memory_mb is not None:
        parts.append(f"{service.memory_mb} MB")
    if service.children_mb is not None:
        parts.append(f"{children} {service.children_mb} MB")
    return f"{head}{service.state:<10}{', '.join([*parts, *extra])}".rstrip()


@app.command()
def status() -> None:
    """Show whether Groundly and its services are running."""
    info = read_start()
    if info is None:
        raise _fail(str(NotRunning()))
    try:
        s = Client(info.url).status()
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _echo(f"Groundly {s.version} at {info.url}")
    core_mem = f"   {s.core.memory_mb} MB" if s.core.memory_mb is not None else ""
    _echo(f"Core    running{core_mem}")
    loaded = [f"{', '.join(s.rag.models)} loaded"] if s.rag.models else []
    _echo(_format_service("RAG", s.rag, "worker processes", *loaded))
    _echo(_format_service("Bridge", s.bridge, "worker processes"))
    _echo(_format_service("Sandbox", s.sandbox, "agents"))
    _echo(f"Jobs    {s.jobs.running} running, {s.jobs.queued} queued")


# Core's own longest end is about 21 s: 5 s for open requests, then 5 s for each service.
_STOP_SECONDS = 30


@app.command()
def stop() -> None:
    """Stop Groundly, its services and every agent."""
    info = read_start()
    if info is None:
        raise _fail(str(NotRunning()))
    os.kill(info.pid, signal.SIGTERM)
    deadline = time.monotonic() + _STOP_SECONDS
    while not stopped(info):
        if time.monotonic() >= deadline:
            raise _fail(
                f"Groundly did not stop within {_STOP_SECONDS} s — process {info.pid} is still"
                " ending. Wait before you start it again."
            )
        time.sleep(0.2)
    _echo("Groundly stopped")


POLL_SECONDS = 0.5
_FINISHED = ("succeeded", "failed", "interrupted", "cancelled")


def _print_outcome(f: FileOutcome, verbose: bool) -> None:
    path = f"{f.source}/{f.relative_path}"
    if f.status == "unchanged" and not verbose:
        return
    if f.status == "indexed":
        pages = f"{f.pages} pages, " if f.pages is not None else ""
        _echo(f"indexed  {path}  ({pages}{f.chunks} chunks)")
    else:
        _echo(f"{f.status:<8} {path}" + (f"  — {f.error}" if f.error else ""))


def _summary(items: list[FileOutcome]) -> str:
    count = Counter(f.status for f in items)
    return (
        f"{count['indexed']} indexed, {count['unchanged']} unchanged, "
        f"{count['ignored']} ignored, {count['missing']} missing, {count['failed']} failed"
    )


def _cause(job: JobInfo) -> list[str]:
    """Why a job failed or was interrupted, ready to append after a dash."""
    cause = job.error or job.reason
    return [f"— {cause}"] if cause else []


_LEFT_RULES = {
    "foreign_tool": "the agent used a tool outside the run's list",
    "outside_scope": "the agent reached outside the run's subject or tools",
}


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _run_line(job: JobInfo, run: RunInfo) -> list[str]:
    """A run's `jobs` line, after its id, subject and state."""
    parts = [f"{run.flow} run"]
    if run.topic_id is not None:
        parts.append(f"topic {run.topic_id}")
    # Counts so far while it works; None for a queued run and one that a crashed Core left.
    if (writes := run.gate_writes) is not None:
        stored = {"map": writes.maps, "write": writes.questions, "grade": writes.reviews}
        if job.state in ("running", "cancelling") and not stored[run.flow]:
            pass  # a working run that stored nothing yet shows no counts
        elif run.flow == "map":
            parts.append(_count(writes.maps, "map"))
        elif run.flow == "write":
            parts.append(f"{_count(writes.questions, 'question')}, {writes.rejected} rejected")
        else:
            parts.append(_count(writes.reviews, "review"))
    # A violation stands beside the cause, which may be another: a stop, or the time limit.
    cause = _cause(job)
    if cause and (broke := _LEFT_RULES.get(run.isolation or "")):
        cause = [f"{cause[0]}; {broke}"]
    return [*parts, *cause]


def _print_unavailable(job: JobInfo) -> None:
    for source in job.unavailable_sources or []:
        _echo(
            f"source {source} is unavailable — its folder is missing or now leads elsewhere; its files are kept"
        )


def _print_cache_warnings(job: JobDetail) -> None:
    for warning in job.cache_warnings:
        _echo(f"cache warning: {warning}", err=True)


def _after_reading(client: Client, job: JobInfo) -> list[str]:
    """Closing lines after an index job: waiting files left by a stopped run, and the active
    index when this run built another one."""
    if job.kind != "index" or job.state not in ("succeeded", "cancelled", "failed"):
        return []
    try:
        items = client.indexes(job.subject).items
    except GroundlyError:
        return []
    job_index = job.index or "default"
    built = next((i for i in items if i.name == job_index), None)
    active = next((i for i in items if i.active), None)
    lines: list[str] = []
    if job.state in ("cancelled", "failed") and built is not None and built.waiting:
        what = "file still waits" if built.waiting == 1 else "files still wait"
        flag = "" if built.active else f" --index {built.name}"
        lines.append(
            f"{built.waiting} {what} in {built.title}. Run `groundly index {job.subject}{flag}`."
        )
    if active is not None and active.name != job_index:
        if job.state == "succeeded":
            if built is not None and built.searchable:
                lines.append(
                    f"{active.title} still answers searches — run "
                    f"`groundly indexes use {job.subject} {built.name}` to use {built.title}"
                )
            else:
                lines.append(f"{active.title} still answers searches.")
        if active.waiting:
            what = "file" if active.waiting == 1 else "files"
            lines.append(
                f"{active.title} now has {active.waiting} {what} waiting — run "
                f"`groundly index {job.subject}`"
            )
    return lines


def _steps(verb: str) -> Callable[[int, int], None]:
    """Prints how far a transfer is, once for every tenth."""
    shown = -1

    def show(done: int, total: int) -> None:
        nonlocal shown
        if total and (tenth := done * 10 // total) > shown:
            shown = tenth
            _echo(f"{verb} {tenth * 10}% of {_format_bytes(total)}")

    return show


def _follow(client: Client, job_id: int, verbose: bool) -> None:
    """Print each file as the job records it, then its summary and final state. Exits 0 only
    for a job that succeeded with no failed file; Ctrl-C leaves the job running."""
    seen, unpacked = 0, _steps("unpacked")
    try:
        while True:
            job = client.job(job_id)
            if job.progress is not None:
                unpacked(job.progress.done, job.progress.total)
            for f in job.items[seen:]:
                _print_outcome(f, verbose)
            seen = len(job.items)
            if job.state in _FINISHED:
                break
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        _echo(f"still running — groundly jobs cancel {job_id}")
        raise typer.Exit(130) from None
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _print_unavailable(job)
    _print_cache_warnings(job)
    _echo(_summary(job.items))
    _echo(" ".join(["job", str(job_id), job.state, *_cause(job)]))
    for line in _after_reading(client, job):
        _echo(line)
    if job.state != "succeeded" or any(f.status == "failed" for f in job.items):
        raise typer.Exit(1)


@app.command()
def index(
    subject: str,
    folder: Annotated[Path | None, typer.Argument()] = None,
    name: Annotated[str | None, typer.Option("--name", help="Source name for a new folder")] = None,
    verbose: Annotated[bool, typer.Option("-v", "--verbose", help="Also list unchanged")] = False,
    copy: Annotated[
        bool, typer.Option("--copy", help="Copy FOLDER into SUBJECT instead of linking it")
    ] = False,
    index_name: Annotated[
        str | None,
        typer.Option(
            "--index",
            help="Which index to build or update; without it, the course's own. `fixed` splits "
            "text into equal windows: it keeps few of the headings of notes, so a map made from "
            "them is coarser, and an edit to a file marks a citation changed only when its own "
            "window was edited.",
        ),
    ] = None,
) -> None:
    """Link FOLDER to SUBJECT (if new) and index it; without FOLDER, re-index every source."""
    client = Client()
    try:
        job = client.index(subject, folder, name, copy, index=index_name)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _echo(f"job {job.id} queued")
    if copy and folder is not None:
        _echo(f"copying {folder.resolve()} into {subject}")
    elif job.linked is not None and folder is not None:
        _echo(f"linked {job.linked} → {folder.resolve()}")
    _follow(client, job.id, verbose)


class _SubjectGroup(TyperGroup):
    """Route subcommands like `clear`, `use` or `delete` while allowing `<group> <subject>`."""

    def parse_args(self, ctx: Any, args: list[str]) -> list[str]:
        if args and args[0] in self.commands:
            super().parse_args(ctx, [])
            ctx._protected_args, ctx.args = args[:1], args[1:]
            return ctx.args
        return super().parse_args(ctx, args)


indexes_app = typer.Typer(
    cls=_SubjectGroup,
    help="List, switch and delete a course's indexes.",
)
app.add_typer(indexes_app, name="indexes")


@indexes_app.callback(invoke_without_command=True)
def indexes(
    ctx: typer.Context,
    target: Annotated[str | None, typer.Argument()] = None,
    subject: Annotated[
        str | None,
        typer.Option("--subject", help="Course to list (use for a course named `use` or `delete`)"),
    ] = None,
) -> None:
    """List a course's indexes, and how many files each one can search."""
    if ctx.invoked_subcommand is not None:
        if target is not None or subject is not None:
            raise _fail("put `use` or `delete` first: `groundly indexes delete <course> <index>`")
        return
    if target is not None and subject is not None:
        raise _fail("pass either a positional course or --subject, never both")
    chosen = subject if subject is not None else target
    if chosen is None:
        raise _fail("name a course: `groundly indexes <course>`")
    try:
        listing = Client().indexes(chosen)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    if not listing.items:
        _echo(f"{chosen} has no index yet. Run `groundly index {chosen}`.")
    for i in listing.items:
        state = "active" if i.active else "not active"
        _echo(
            f"{i.name}  {i.title}  {state}  "
            f"{i.searchable} searchable, {i.waiting} waiting, {i.failed} failed"
        )


@indexes_app.command("use")
def use_index(subject: str, index: str) -> None:
    """Make INDEX the active index of SUBJECT."""
    try:
        info = Client().use_index(subject, index)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _echo(f"{info.title} now answers searches.")
    if info.waiting:
        what = "file waits" if info.waiting == 1 else "files wait"
        _echo(f"{info.waiting} {what}. Run `groundly index {subject}`.")


@indexes_app.command("delete")
def delete_index(
    subject: str,
    index: str,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Do not ask first")] = False,
) -> None:
    """Delete an inactive INDEX of SUBJECT."""
    client = Client()
    if not yes:
        try:
            listing = client.indexes(subject)
        except GroundlyError as exc:
            raise _fail(str(exc)) from exc
        found = next((i for i in listing.items if i.name == index), None)
        if found is None:
            present = sorted(i.name for i in listing.items)
            has = f" — it has {', '.join(f'`{name}`' for name in present)}" if present else ""
            raise _fail(f"{subject} has no index `{index}`{has}")
        if found.active:
            raise _fail(f"{found.title} is active — switch to another index first")
        question = (
            f"Delete the {found.title.lower()} index of {subject}? Building it again takes a new "
            "indexing run. The map, questions and tests stay."
        )
        typer.confirm(_inert(question), abort=True)
    try:
        client.delete_index(subject, index)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _echo(f"deleted the {index} index of {subject}")


jobs_app = typer.Typer(
    help="List, cancel and retry jobs: indexing, imports, backups and agent runs."
)
app.add_typer(jobs_app, name="jobs")


@jobs_app.callback(invoke_without_command=True)
def jobs(ctx: typer.Context) -> None:
    """List the newest 20 jobs."""
    if ctx.invoked_subcommand is not None:
        return
    client = Client()
    try:
        # ponytail: one request per index job for its counts; add counts to JobInfo if slow.
        for job in client.jobs(backups=True).jobs[:20]:  # Core lists them newest first, by id
            if job.run is not None:
                rest = _run_line(job, job.run)
            elif job.kind == "backup":
                lost = sum(f.status == "failed" for f in client.job(job.id).items)
                rest = [*([f"{_count(lost, 'file')} not copied"] if lost else []), *_cause(job)]
            else:
                index = (
                    [job.index]
                    if job.kind == "index" and job.index not in (None, "default")
                    else []
                )
                rest = [*index, _summary(client.job(job.id).items), *_cause(job)]
            _echo("  ".join([str(job.id), job.kind, job.subject, job.state, *rest]))
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc


@jobs_app.command("cancel")
def cancel_job(job_id: int) -> None:
    """Cancel job JOB_ID: a queued job at once, indexing or an import after its current file,
    a backup with the earlier one kept, a run by stopping its agent."""
    try:
        job = Client().cancel_job(job_id)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _echo(f"job {job.id} {job.state}")


@jobs_app.command("retry")
def retry_job(
    job_id: int,
    verbose: Annotated[bool, typer.Option("-v", "--verbose", help="Also list unchanged")] = False,
) -> None:
    """Retry a failed, interrupted or cancelled indexing or import job, and follow the new one.
    A run is started again from the page."""
    client = Client()
    try:
        job = client.retry_job(job_id)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _echo(f"job {job.id} queued (retry of {job_id})")
    _follow(client, job.id, verbose)


def _format_explain(explain: HitExplain, fusion: str) -> list[str]:
    """A hit's ranking: the used method's line, then the other methods' if there are any."""
    parts = [
        f"{name} #{rank}" if rank is not None else f"{name} \u2014"
        for name, rank in explain.channels.items()
    ]
    parts.append(f"{fusion} {explain.fused_score:.4f} (#{explain.fused_rank})")
    if explain.rerank_score is not None:
        parts.append(f"rerank {explain.rerank_score:.2f}")
    lines = ["   " + "   ".join(parts)]
    if explain.other_methods:
        others = (
            f"{name} {place.score:.4f} (#{place.rank})"
            for name, place in explain.other_methods.items()
        )
        lines.append("   other methods: " + "   ".join(others))
    return lines


def _left_out(waiting: int, failed: int) -> str | None:
    """The counts of files a read or a bundle lacks, as one sentence."""
    if not waiting:
        if not failed:
            return None
        return f"{failed} {'file' if failed == 1 else 'files'} failed to be indexed."
    what = "file is" if waiting == 1 else "files are"
    and_failed = f" and {failed} failed" if failed else ""
    return f"{waiting} {what} waiting to be indexed{and_failed}."


@app.command()
def search(
    subject: str,
    query: str,
    k: Annotated[int, typer.Option("-k", "--k")] = 8,
    explain: Annotated[
        bool, typer.Option("--explain", help="Show per-channel ranks and fused score")
    ] = False,
    no_rerank: Annotated[
        bool,
        typer.Option("--no-rerank", help="Return the fused order without cross-encoder reranking"),
    ] = False,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Search with this retrieval profile")
    ] = None,
) -> None:
    """Search SUBJECT's materials."""
    try:
        result = Client().search(
            subject, query, k, explain=explain, rerank=not no_rerank, profile=profile
        )
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    explains = result.explain or []
    for n, hit in enumerate(result.hits, 1):
        mark = "" if hit.available else "  [unavailable]"
        _echo(f"{n}. {hit.uri}  ({hit.score:.3f}){mark}")
        if explain and n - 1 < len(explains):
            for line in _format_explain(explains[n - 1], result.settings.fusion):
                _echo(line)
        if hit.heading_path:
            _echo(f"   {hit.heading_path}")
        _echo(f"   {hit.text[:300]}")
    if note := _left_out(result.waiting, result.failed):
        _echo(f"{note} Their text is not in these results. Run `groundly index {result.subject}`.")


@app.command()
def subjects() -> None:
    """List subjects with their titles, materials, unavailable sources and unindexed files."""
    try:
        result = Client().subjects()
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    for s in result.subjects:
        parts = [s.name, *([s.title] if s.title else []), f"{s.materials} materials"]
        if unavailable := [src.name for src in s.sources if not src.available]:
            parts.append(f"unavailable: {', '.join(unavailable)}")
        if s.waiting:
            parts.append(f"{s.waiting} waiting")
        if s.failed:
            parts.append(f"{s.failed} failed")
        _echo("  ".join(parts))
    for b in result.broken:
        _echo(f"{b.name}: {b.error}", err=True)


@app.command()
def title(subject: str, title: str) -> None:
    """Set SUBJECT's TITLE, a label shown beside its name."""
    try:
        info = Client().title(subject, title)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _echo(f"{info.name}: {info.title}")


@app.command()
def remove(
    subject: str,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Do not ask first")] = False,
) -> None:
    """Remove SUBJECT: its index, topic map, questions, test history and copied files.

    Linked folders are not touched.
    """
    if not yes:
        typer.confirm(
            f"Remove {subject}? Its index, topic map, questions, test history and copied files "
            "are deleted; linked folders are not touched.",
            abort=True,
        )
    try:
        result = Client().remove(subject)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _echo(f"removed {result.subject}")


_EXPORT_UNITS = {
    "materials": "files",
    "index": "passages",
    "map": "topics",
    "questions": "questions",
}


@app.command()
def export(
    subject: str,
    to: Annotated[
        str | None, typer.Option("--to", help="File or folder to write the bundle to")
    ] = None,
    parts: Annotated[
        str | None, typer.Option("--parts", help="Comma-separated: materials,index,map,questions")
    ] = None,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Do not ask first")] = False,
) -> None:
    """Write SUBJECT to one file, a bundle another Groundly can import."""
    into_folder = to is not None and os.path.isdir(to)
    if to is not None and not into_folder:
        # Read from the text: `Path` drops the ending that makes `backups/` name a folder.
        folder = Path(to) if os.path.basename(to) in ("", ".") else Path(to).parent
        if not os.path.isdir(folder):
            raise _fail(f"no folder at {folder} — check the path")
    client = Client()
    try:
        info = client.export_info(subject, parts)
        target = Path(info.file_name) if to is None else Path(to)
        if into_folder or os.path.isdir(target):
            target = target / info.file_name
        _echo(info.sentence)
        for part in info.parts:
            unit = _EXPORT_UNITS.get(part.name, "")
            size = "" if part.size is None else _format_bytes(part.size)
            _echo(f"  {part.name:<9}  {size:>9}  {part.count} {unit}")
        if note := _left_out(info.waiting, info.failed):
            _echo(f"{note} They are not in this bundle. Run `groundly index {info.subject}`.")
        replace = yes
        if not yes and os.path.lexists(target):
            typer.confirm(_inert(f"Replace {target}?"), abort=True)
            replace = True
        _echo("preparing the bundle")
        counts = client.export(subject, target, parts, replace, on_progress=_steps("received"))
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _echo(f"wrote {target}")
    if counts.marked == 1:
        _echo(
            "1 citation is marked as changed: this index doesn't hold its text. After an import, "
            "a question that rests only on it isn't drawn until an index holds the text again."
        )
    elif counts.marked:
        _echo(
            f"{counts.marked} citations are marked as changed: this index doesn't hold their "
            "text. After an import, a question that rests only on such citations isn't drawn "
            "until an index holds the text again."
        )
    if counts.unread == 1:
        _echo(
            "1 citation comes from a file this index could not read. That file isn't in the "
            "bundle, so after an import the citation reads as removed."
        )
    elif counts.unread:
        _echo(
            f"{counts.unread} citations come from files this index could not read. Those files "
            "aren't in the bundle, so after an import the citations read as removed."
        )


@app.command("import")
def import_bundle(
    file: Path,
    name: Annotated[str | None, typer.Option("--as", help="Import under this name")] = None,
    replace: Annotated[
        bool, typer.Option("--replace", help="Replace the subject that has that name")
    ] = False,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Do not ask first")] = False,
) -> None:
    """Import FILE, a bundle another Groundly exported, as a subject."""
    client = Client()
    path = file.resolve()
    try:
        info = client.import_info(path, name)
        title = f" — {info.title}" if info.title else ""
        _echo(f"{info.subject}{title}")
        _echo(f"written {info.written_at} by Groundly {info.groundly_version}")
        _echo(f"parts: {', '.join(info.parts)}")
        _echo(
            f"{info.files} files, {info.passages} passages, {info.topics} topics, "
            f"{info.questions} questions"
        )
        if replace and info.exists and not yes:
            question = (
                f"replace {info.target}? Its {info.existing_questions} questions, its test "
                "history and any copied files on this computer are deleted"
            )
            typer.confirm(_inert(question), abort=True)
        # The bundle can change while the question is open, so Core is given the subject the
        # question named. Where there was none, nothing was agreed to be replaced.
        job = client.import_bundle(path, info.target, replace and info.exists)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _echo(f"job {job.id} queued")
    _follow(client, job.id, verbose=False)
    if "index" not in info.parts:
        _echo(f"run `groundly index {info.target}` to index its {info.files} files")


_MISSING = {
    "unplugged": "its drive or folder isn't available",
    "gone": "the file isn't there any more",
    "changed": "it has changed since it was last read",
    "unreadable": "it can't be read",
}


def _why(reason: str | None) -> str:
    return _MISSING.get(reason or "", reason or "")


def _job_cause(job: JobInfo) -> str:
    return job.error or job.reason or job.state


def _wait(client: Client, jobs: dict[str, int], verb: str) -> dict[str, JobDetail]:
    """Follow each course's job to its end, however it ends. Ctrl-C leaves them working."""
    done: dict[str, JobDetail] = {}
    try:
        # The lane runs one at a time, in the order of the ids.
        for subject, job_id in sorted(jobs.items(), key=lambda job: job[1]):
            show = _steps(f"{subject}: {verb}")
            while True:
                job = client.job(job_id)
                if job.progress is not None:
                    show(job.progress.done, job.progress.total)
                if job.state in _FINISHED:
                    break
                time.sleep(POLL_SECONDS)
            done[subject] = job
    except KeyboardInterrupt:
        for subject, job_id in jobs.items():
            if subject not in done:
                _echo(f"still running — groundly jobs cancel {job_id}")
        raise typer.Exit(130) from None
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    return done


def _overwrite_question(subject: str, other: OtherCopy) -> str:
    if other.written_at is None:
        return f"the folder holds another copy of {subject} that can't be read — overwrite it?"
    return (
        f"the folder holds another copy of {subject}, written {other.written_at}, with "
        f"{_count(other.questions or 0, 'question')} and {_count(other.tests or 0, 'test')} "
        "— overwrite it?"
    )


@app.command()
def backup(
    to: Annotated[Path, typer.Option("--to", help="Folder to back every course up to")],
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Do not ask first")] = False,
) -> None:
    """Back up every course, with its test history, to a folder."""
    client = Client()
    folder = to.absolute()
    try:
        reply = client.back_up(folder)
        courses = {c.subject: c for c in reply.courses}
        left = reply.left
        asked = {c.subject: c.other for c in reply.courses if c.state == "other" and c.other}
        try:
            agreed = {
                subject: other.digest
                for subject, other in asked.items()
                if yes or typer.confirm(_inert(_overwrite_question(subject, other)))
            }
        except typer.Abort:
            _echo("")  # the question's line has no end of its own
            for course in reply.courses:
                if course.job is not None:
                    _echo(f"still running — groundly jobs cancel {course.job.id}")
            raise
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    refused = None  # why the second request failed; the first one's jobs are still working
    if agreed:
        try:
            reply = client.back_up(folder, agreed)
        except GroundlyError as exc:
            refused = str(exc)
        else:
            left = reply.left
            # A course whose first job is done by now would be called unchanged.
            courses |= {
                c.subject: c for c in reply.courses if c.subject in asked or c.job is not None
            }
    jobs = {s: c.job.id for s, c in courses.items() if c.state == "job" and c.job is not None}
    done = _wait(client, jobs, "copied")
    failed = False
    if not courses:
        _echo("nothing to back up")
    for subject, course in courses.items():
        missing = [(m.file, m.reason) for m in course.missing]
        match course.state:
            case "job":
                job = done[subject]
                if job.state == "succeeded":
                    line = "backed up"
                    missing = [
                        (f"{i.source}/{i.relative_path}", i.error)
                        for i in job.items
                        if i.status == "failed"
                    ]
                else:
                    line, failed = f"failed — {_job_cause(job)}", True
            case "unchanged":
                line = "unchanged"
            case "busy":
                line = "skipped — it is being read or imported, so it wasn't backed up this time"
            case "other" if subject in agreed and refused is not None:
                line, failed = f"failed — {refused}", True
            case "other" if subject in agreed:
                line = "skipped — another copy came into the folder meanwhile; run the backup again"
            case "other":
                line = "skipped — the other copy stays in the folder"
            case _:
                line, failed = f"failed — {course.cause}", True
        _echo(f"{subject}: {line}")
        for file, reason in missing:
            _echo(f"  {file} couldn't be copied: {_why(reason)}")
        for file in course.key_files:
            _echo(f"  {file} looks like a key or credentials file, so it isn't in the backup")
        for skipped in course.skipped:
            _echo(
                f"  {skipped.file} isn't in the backup: {skipped.reason or 'indexing skipped it'}"
            )
        for source in course.unread:
            _echo(
                f"  no file of {source} has been read yet, so none is in the backup — run "
                f"`groundly index {subject}`"
            )
    for name in left:
        _echo(f"{name} is still in the backup — delete its folder there if you don't want it")
    if failed:
        raise typer.Exit(1)


def _listing(course: RestorableCourse) -> str:
    if course.cause is not None:
        return f"{course.subject}: {course.cause}"
    return (
        f"{course.subject}: written {course.written_at}, {_format_bytes(course.size)}, "
        f"{_count(course.tests, 'test')}, {_count(len(course.missing), 'file')} missing, "
        f"{'already here' if course.exists else 'new'}"
    )


@app.command()
def restore(
    folder: Path,
    courses: Annotated[list[str] | None, typer.Argument()] = None,
    replace: Annotated[
        bool, typer.Option("--replace", help="Also restore over courses that are already here")
    ] = False,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Do not ask first")] = False,
) -> None:
    """Restore courses from a backup FOLDER: all of them, or only COURSES."""
    client = Client()
    folder = folder.absolute()
    try:
        held = client.restore_info(folder).courses
        if unknown := [n for n in courses or [] if n not in {c.subject for c in held}]:
            raise _fail(f"the backup holds no course {', '.join(unknown)}")
        for course in held:
            _echo(_listing(course))
        chosen = [c for c in held if not courses or c.subject in courses]
        causes: dict[str, str | None] = {c.subject: c.cause for c in chosen if c.cause is not None}
        skipped: dict[str, str] = {}
        picked: list[RestorableCourse] = []
        if new := [c for c in chosen if c.cause is None and not c.exists]:
            if yes or typer.confirm(_inert(f"restore {' and '.join(c.subject for c in new)}?")):
                picked += new
            else:
                skipped |= {c.subject: "you said no" for c in new}
        for course in (c for c in chosen if c.cause is None and c.exists):
            if not replace:
                skipped[course.subject] = "it is already here; add --replace to restore it"
                continue
            count = course.existing_questions
            questions = (
                "questions (they can't be counted)" if count is None else f"{count} questions"
            )
            question = (
                f"replace {course.subject}? Its {questions}, its test "
                "history and any copied files on this computer are deleted"
            )
            if yes or typer.confirm(_inert(question)):
                picked.append(course)
            else:
                skipped[course.subject] = "it stays as it is"
        jobs: dict[str, int] = {}
        if picked:
            choices = [
                # Only what was shown as here was agreed to be replaced.
                RestoreChoice(subject=c.subject, digest=c.digest or "", replace=c.exists)
                for c in picked
            ]
            for answer in client.restore(folder, choices).courses:
                if answer.job is not None:
                    jobs[answer.subject] = answer.job.id
                else:
                    causes[answer.subject] = answer.cause
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    done = _wait(client, jobs, "unpacked")
    failed = False
    for course in chosen:
        subject = course.subject
        if subject in skipped:
            _echo(f"{subject}: skipped — {skipped[subject]}")
        elif subject in done and done[subject].state == "succeeded":
            _echo(f"{subject}: restored")
            missing = {m.file for m in course.missing}
            for m in course.missing:
                _echo(f"  {m.file} is missing from the backup: {_why(m.reason)}")
            waiting = sum(
                i.status == "skipped" and f"{i.source}/{i.relative_path}" not in missing
                for i in done[subject].items
            )
            if waiting:
                what = "file waits" if waiting == 1 else "files wait"
                _echo(f"  {waiting} {what} to be indexed")
            if missing or waiting:
                _echo(f"  run `groundly index {subject}`")
        else:
            cause = _job_cause(done[subject]) if subject in done else causes.get(subject)
            _echo(f"{subject}: failed — {cause}")
            failed = True
    if failed:
        raise typer.Exit(1)
    if not picked:
        _echo("nothing to restore")


@app.command()
def mcp() -> None:
    """Serve Groundly's MCP tools on stdio, relayed to the running server."""
    os.execv(sys.executable, [sys.executable, "-P", "-m", "groundly_mcp"])


models_app = typer.Typer(help="Inspect and manage local models.")
app.add_typer(models_app, name="models")


def _format_bytes(size: int) -> str:
    if size >= 1_000_000_000:
        return f"{size / 1_000_000_000:.1f} GB"
    if size >= 1_000_000:
        return f"{size / 1_000_000:.1f} MB"
    if size >= 1_000:
        return f"{size / 1_000:.1f} KB"
    return f"{size} B"


def _format_model_line(m: ModelInfo, name_width: int) -> str:
    head = f"{m.name:<{name_width}}  {m.revision[:12]:<12}"
    if m.state == "installed":
        return f"{head}  {'installed':<11}  {_format_bytes(m.size)}"
    if m.state == "downloading":
        pct = int(m.downloaded * 100 // m.total) if m.total > 0 else 0
        return f"{head}  {'downloading':<11}  {pct}% of {_format_bytes(m.total)}"
    if m.state == "optional":
        return f"{head}  {m.state:<11}  {_format_bytes(m.total)} to download"
    return f"{head}  {m.state}"


def _format_model_lines(listing: ModelList) -> list[str]:
    width = max((len(m.name) for m in listing.models), default=0)
    return [_format_model_line(m, width) for m in listing.models]


@models_app.callback(invoke_without_command=True)
def models(ctx: typer.Context) -> None:
    """Show each model's revision, state and size on disk."""
    if ctx.invoked_subcommand is not None:
        return
    try:
        listing = Client().models()
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    for line in _format_model_lines(listing):
        _echo(line)


@models_app.command("install")
def install_models(
    name: Annotated[
        str | None,
        typer.Argument(help="An optional model to install instead, such as an engine's"),
    ] = None,
) -> None:
    """Download and verify every model Groundly needs, or one optional model by name."""
    try:
        client = Client()
        initial = client.models()
    except KeyboardInterrupt:
        raise typer.Exit(130) from None
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    # A name is always Core's to judge: only it knows which names are offered.
    if name is None and all(m.state in ("installed", "optional") for m in initial.models):
        _echo("all models are installed")
        return

    width = max((len(m.name) for m in initial.models), default=0)
    last: dict[str, tuple[str, int]] = {
        m.name: (m.state, -1) for m in initial.models if m.state != "downloading"
    }
    done = threading.Event()
    error: list[BaseException] = []
    base_url = getattr(client, "base_url", None)

    def _run() -> None:
        try:
            Client(base_url).install_models(name)
        except BaseException as exc:  # noqa: BLE001
            error.append(exc)
        finally:
            done.set()

    threading.Thread(target=_run, daemon=True).start()
    try:
        while True:
            finished = done.wait(POLL_SECONDS)
            if finished and error:
                exc = error[0]
                if isinstance(exc, GroundlyError):
                    raise _fail(str(exc)) from exc
                raise exc
            current = client.models()
            for m in current.models:
                if name is not None and m.name != name:
                    continue
                pct = int(m.downloaded * 100 // m.total) if m.total > 0 else 0
                key = (m.state, pct // 10 if m.state == "downloading" else -1)
                if last.get(m.name) != key:
                    last[m.name] = key
                    _echo(_format_model_line(m, width))
            if finished:
                break
    except KeyboardInterrupt:
        _echo("still downloading — see `groundly models`")
        raise typer.Exit(130) from None
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    if name is not None:
        _echo(f"`{name}` is installed")


@models_app.command("uninstall")
def uninstall_models(
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Do not ask first")] = False,
) -> None:
    """Delete everything under models/ to free disk space."""
    client = Client()
    try:
        listing = client.models()
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    if all(m.state in ("missing", "optional") for m in listing.models) and listing.disk == 0:
        _echo("no models are installed")
        return
    for line in _format_model_lines(listing):
        _echo(line)
    _echo(f"disk  {_format_bytes(listing.disk)}")
    if not yes:
        typer.confirm(
            f"Delete {_format_bytes(listing.disk)} under models/? "
            "The next index or search will download the required models again; "
            "an optional model has to be installed again by name.",
            abort=True,
        )
    try:
        result = client.uninstall_models()
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _echo(
        f"deleted {_format_bytes(result.freed)} — "
        "the next index or search downloads the required models again. "
        "Install an optional model again with `groundly models install <name>`"
    )


@models_app.command("unload")
def unload_models() -> None:
    """Stop the RAG service and free its model memory when idle."""
    try:
        result = Client().unload_models()
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    _echo("RAG stopped — its memory is free" if result.stopped else "RAG is not running")


cache_app = typer.Typer(
    cls=_SubjectGroup,
    help="Inspect and clear subject extraction caches.",
)
app.add_typer(cache_app, name="cache")


def _entry_word(count: int) -> str:
    return "entry" if count == 1 else "entries"


def _format_cache_lines(items: list[CacheUsage]) -> list[str]:
    if not items:
        return ["no extraction cache entries"]
    width = max(len("total"), *(len(item.subject) for item in items))
    lines = [
        f"{item.subject:<{width}}  {item.entries} {_entry_word(item.entries)}  "
        f"{_format_bytes(item.bytes)}"
        for item in items
    ]
    total_entries = sum(item.entries for item in items)
    total_bytes = sum(item.bytes for item in items)
    lines.append(
        f"{'total':<{width}}  {total_entries} {_entry_word(total_entries)}  "
        f"{_format_bytes(total_bytes)}"
    )
    return lines


@cache_app.callback(invoke_without_command=True)
def cache(
    ctx: typer.Context,
    target: Annotated[str | None, typer.Argument()] = None,
    subject: Annotated[
        str | None,
        typer.Option("--subject", help="Subject to inspect (use for a subject named 'clear')"),
    ] = None,
) -> None:
    """Show extraction cache entry counts and disk usage."""
    if ctx.invoked_subcommand is not None:
        return
    if target is not None and subject is not None:
        raise _fail("pass either a positional subject or --subject, never both")
    chosen = subject if subject is not None else target
    try:
        listing = Client().cache(chosen)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    for line in _format_cache_lines(listing.items):
        _echo(line)


@cache_app.command("clear")
def clear_cache(
    subject: Annotated[str | None, typer.Argument()] = None,
    all_subjects: Annotated[
        bool, typer.Option("--all", help="Clear every subject's extraction cache")
    ] = False,
    yes: Annotated[bool, typer.Option("-y", "--yes", help="Do not ask first")] = False,
) -> None:
    """Clear SUBJECT's extraction cache, or all subjects' caches with --all."""
    if (subject is not None) == all_subjects:
        raise _fail("pass a subject or --all, never both")
    if not yes:
        target_desc = (
            "all subjects' extraction caches" if all_subjects else f"{subject}'s extraction cache"
        )
        typer.confirm(
            f"Clear {target_desc}? Next indexing will re-extract changed or uncached files; "
            "indexes, models and linked folders are not touched.",
            abort=True,
        )
    try:
        result = Client().clear_cache(subject=subject, all_subjects=all_subjects)
    except GroundlyError as exc:
        raise _fail(str(exc)) from exc
    if result.cleared:
        for line in _format_cache_lines(result.cleared):
            _echo(f"cleared  {line}")
    elif not result.failures:
        _echo("no extraction cache entries cleared")
    if result.failures:
        for subj, reason in sorted(result.failures.items()):
            _echo(f"failed  {subj}: {reason}", err=True)
        raise typer.Exit(1)


def main() -> None:
    app()
