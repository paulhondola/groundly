"""Back up every course to a folder and restore one: batch verbs over core/backup and
core/restore."""

from datetime import datetime
from pathlib import Path
from typing import Annotated

import typer
from rich.text import Text

from groundly.cli.app import _fail, _safe, _visible, app, console

_YES = typer.Option("--yes", "-y", help="Skip confirmation prompts.")


def _local_time(stamp: str) -> str:
    """A backup's ISO time in this computer's time zone, as the page shows it; the raw
    text when it does not parse."""
    try:
        return datetime.fromisoformat(stamp).astimezone().strftime("%d %b %Y, %H:%M")
    except ValueError:
        return stamp


@app.command()
def backup(
    to: Annotated[
        Path | None, typer.Option("--to", help="Backup folder; default is backup.dir.")
    ] = None,
    yes: Annotated[bool, _YES] = False,
) -> None:
    """Copy every course, your test history and settings into a folder a drive client syncs."""
    from groundly.core import backup as core
    from groundly.core.config import load_settings
    from groundly.core.paths import discover_subjects

    dest = to or (Path(d) if (d := load_settings().backup.dir) else None)
    if dest is None:
        _fail("no backup folder — pass --to DIR or run: groundly config set backup.dir DIR")

    replace = False
    while True:
        with console.status("backing up…") as status:

            def on_course(name: str) -> None:
                status.update(Text(f"backing up {_visible(name)}…"))

            try:
                result = core.run_backup(dest, replace_foreign=replace, on_course=on_course)
            except core.ForeignBackupError as exc:
                foreign = exc
            except core.BackupError as exc:
                _fail(str(exc))
            else:
                break
        if replace:  # a second refusal is not ours to override
            _fail(str(foreign))
        if not yes:
            console.print(
                _safe(
                    f"this folder holds a backup from {foreign.machine}, {foreign.courses} "
                    f"courses, made {_local_time(foreign.created_at)} — replace it with this "
                    f"computer's {len(discover_subjects())} courses?"
                )
            )
            typer.confirm("replace?", abort=True)
        replace = True

    for label, names in (
        ("backed up", result.written),
        ("unchanged", result.unchanged),
        ("removed", result.removed),
    ):
        for name in names:
            console.print(f"{label} [bold]{_safe(name)}[/bold]")
    for name, why in result.failed.items():
        console.print(f"[red]failed[/red] [bold]{_safe(name)}[/bold]: {_safe(why)}")
    console.print(f"backup folder: {_safe(dest)}")
    if result.failed:
        raise typer.Exit(code=1)


@app.command()
def restore(
    paths: Annotated[list[Path], typer.Argument(help="Backup folder, or Drive's zip files.")],
    replace: Annotated[
        bool, typer.Option("--replace", help="Overwrite courses that already exist here.")
    ] = False,
    yes: Annotated[bool, _YES] = False,
) -> None:
    """Restore courses from a backup folder or the zips Drive downloads."""
    from groundly.core import restore as core
    from groundly.core.backup import BackupError

    try:
        with core.open_source(paths) as source:
            previews, problems = core.inspect(source)
            for p in previews:
                tests = "" if p.tests is None else f" · {p.tests} tests"
                pin = "" if p.pin_matches else " · built with a different embedding model"
                status = "new" if p.status == "new" else "already here"
                console.print(
                    _safe(f"{p.name} — {status} · {core.format_size(p.bytes)}{tests}{pin}")
                )
            for problem in problems:
                console.print(f"[yellow]problem:[/yellow] {_safe(problem)}")

            replacing: set[str] = set()
            courses: list[str] = []
            declined_pin: list[str] = []
            for p in previews:
                if p.status == "exists" and replace:
                    if not yes and not typer.confirm(
                        f"course '{_visible(p.name)}' exists — replace it? Replacing deletes "
                        "this course's questions and test history on this computer."
                    ):
                        courses.append(p.name)  # restore() names it skipped
                        continue
                    replacing.add(p.name)
                if (
                    not p.pin_matches
                    and not (p.status == "exists" and p.name not in replacing)
                    and not yes
                    and not typer.confirm(
                        f"embedding pin mismatch — re-embed {_visible(p.name)} locally now? "
                        "(free, takes a few minutes)"
                    )
                ):
                    declined_pin.append(p.name)
                    continue
                courses.append(p.name)

            restore_config = (source.root / "config.toml").is_file() and (
                yes or typer.confirm("also restore course settings ([ingestion], [retrieval])?")
            )

            with console.status("restoring…") as status:

                def on_course(name: str, step: str) -> None:
                    status.update(Text(f"{_visible(name)}: {_visible(step)}"))

                def reembed(store_db: Path) -> None:
                    from groundly.core import bundle
                    from groundly.llm.embeddings import shared_embedder

                    def on_step(done: int, total: int) -> None:
                        status.update(f"re-embedding {done}/{total} chunks…")

                    bundle.re_embed(store_db, shared_embedder(), on_step=on_step)

                result = core.restore(
                    source,
                    courses,
                    replace=replacing,
                    restore_config=restore_config,
                    reembed=reembed if any(not p.pin_matches for p in previews) else None,
                    on_course=on_course,
                )
    except BackupError as exc:
        _fail(str(exc))

    for name in declined_pin:
        result.skipped[name] = core.PIN_SKIPPED
    for name in result.restored:
        console.print(f"restored [bold]{_safe(name)}[/bold]")
    for name, why in result.skipped.items():
        console.print(f"skipped [bold]{_safe(name)}[/bold]: {_safe(why)}")
    for name, why in result.failed.items():
        console.print(f"[red]failed[/red] [bold]{_safe(name)}[/bold]: {_safe(why)}")
    if result.failed or problems:
        raise typer.Exit(code=1)
