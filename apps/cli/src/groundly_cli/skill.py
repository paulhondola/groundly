"""`groundly skill`: install the packaged skills into ~/.agents/skills/ and any present host
(~/.claude, ~/.codex, ~/.gemini/config). Each installed copy is compared byte for byte with the
packaged one, so an edited or older copy is never silently overwritten or silently trusted, and
no link planted at a skill file is ever written through or removed. Needs no server."""

from importlib.resources import files
from pathlib import Path
from typing import Annotated

import typer

skill_app = typer.Typer(help="Install the Groundly skills into your agents.")

CONNECT_COMMAND = "claude mcp add --scope user groundly -- groundly mcp"
CODEX_CONNECT_COMMAND = "codex mcp add groundly -- groundly mcp"
CODEX_TIMEOUT_HINT = (
    "in ~/.codex/config.toml add `tool_timeout_sec = 300` under [mcp_servers.groundly]"
)
ANTIGRAVITY_CONNECT_HINT = (
    'add "groundly": {"command": "groundly", "args": ["mcp"]} to mcpServers in '
    "~/.gemini/config/mcp_config.json"
)
NAMES = ("groundly-map", "groundly-questions", "groundly-grade")
HOSTS = (".claude", ".codex", ".gemini/config")


def _fail(message: str) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(1)


def _all_dirs() -> list[Path]:
    home = Path.home()
    return [home / ".agents/skills", *(home / h / "skills" for h in HOSTS)]


def _active_dirs() -> list[Path]:
    home = Path.home()
    return [
        home / ".agents/skills",
        *(home / h / "skills" for h in HOSTS if (home / h).exists() or (home / h).is_symlink()),
    ]


def _packaged(name: str) -> bytes:
    return files("groundly_cli").joinpath("skills", name, "SKILL.md").read_bytes()


def _refuse_symlinks() -> None:
    """Never write through or unlink a link planted at a skill file: it could point anywhere
    the user can write. Checked for every path before anything is written; `is_symlink` also
    catches a dangling link. A linked skill folder or host root is allowed, but not one whose
    destination is gone: nothing could be written there."""
    for skills_dir in _all_dirs():
        for p in (skills_dir.parent, skills_dir):
            if p.is_symlink() and not p.exists():
                raise _fail(
                    f"{p} links to {p.readlink()}, which does not exist — fix or remove "
                    "the link, then re-run"
                )
    for target in (d / n / "SKILL.md" for d in _all_dirs() for n in NAMES):
        if target.is_symlink():
            raise _fail(
                f"{target} is a symlink to {target.readlink()} — remove it yourself, then re-run"
            )
        folder = target.parent
        if folder.is_symlink() and not folder.exists():
            raise _fail(
                f"{folder} links to {folder.readlink()}, which does not exist — fix or remove "
                "the link, then re-run"
            )


def _remove(target: Path) -> None:
    if target.exists():
        target.unlink()
    # keep a folder that still holds the user's files, is linked to by another skill folder,
    # or is itself a linked folder
    folder = target.parent
    if not folder.exists() or folder.is_symlink() or any(folder.iterdir()):
        return
    resolved = folder.resolve()
    linked_folders = [
        d / n for d in _all_dirs() for n in NAMES if (d / n).is_symlink() and (d / n).exists()
    ]
    if any(lf.resolve() == resolved for lf in linked_folders):
        return
    folder.rmdir()


@skill_app.callback(invoke_without_command=True)
def skill(ctx: typer.Context) -> None:
    """Show whether each Groundly skill is installed across active agent directories."""
    if ctx.invoked_subcommand is not None:
        return
    for skills_dir in _active_dirs():
        for name in NAMES:
            target = skills_dir / name / "SKILL.md"
            if not target.exists():
                state = "not installed — run: groundly skill install"
            elif target.read_bytes() == _packaged(name):
                state = "installed"
            else:
                state = "out of date — run: groundly skill install"
            typer.echo(f"{name}: {state}  ({target})")


@skill_app.command()
def install(
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Skip the confirmation prompts.")
    ] = False,
) -> None:
    """Install the Groundly skills into ~/.agents/skills/ and detected agent directories."""
    _refuse_symlinks()
    skipped: list[Path] = []
    declined: set[Path] = set()
    current = False
    for skills_dir in _active_dirs():
        for name in NAMES:
            target, packaged = skills_dir / name / "SKILL.md", _packaged(name)
            if target.exists():
                if target.read_bytes() == packaged:
                    typer.echo(f"{name}: already installed  ({target})")
                    current = True
                    continue
                if target.resolve() in declined:
                    continue
                if not yes and not typer.confirm(f"replace the different copy at {target}?"):
                    skipped.append(target)
                    declined.add(target.resolve())
                    continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(packaged)
            typer.echo(f"installed {target}")
            current = True

    for target in skipped:
        typer.echo(f"skipped {target}")
    if not current:
        typer.echo("nothing was installed")
        return
    typer.echo(f"Connect Claude Code to Groundly: {CONNECT_COMMAND}")
    typer.echo(f"Connect Codex to Groundly: {CODEX_CONNECT_COMMAND}")
    typer.echo(f"Then, for Codex, {CODEX_TIMEOUT_HINT}")
    typer.echo(f"Connect Antigravity to Groundly: {ANTIGRAVITY_CONNECT_HINT}")
    typer.echo("Then, in your agent, say: map my course")
    typer.echo("Once the map is stored, say: write questions on <topic>")
    typer.echo("After you take a test on the page, say: grade my test")


@skill_app.command()
def uninstall(
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Skip the confirmation prompt.")] = False,
) -> None:
    """Remove the Groundly skills from all agent directories."""
    _refuse_symlinks()
    present: list[Path] = []
    seen: set[Path] = set()
    for target in (d / n / "SKILL.md" for d in _all_dirs() for n in NAMES):
        if target.exists() and target.resolve() not in seen:
            present.append(target)
            seen.add(target.resolve())
    if not present:
        typer.echo("not installed — nothing to do")
        return
    if not yes:
        for target in present:
            typer.echo(f"  {target}")
        typer.confirm(f"remove these {len(present)} Groundly skill files?", abort=True)
    for target in present:
        _remove(target)
        typer.echo(f"removed {target}")
