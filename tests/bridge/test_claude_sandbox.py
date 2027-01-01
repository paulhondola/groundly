"""The Claude profile's own launch under the real `sandbox-exec`, with a stand-in home. What a
run could plant for the student's next, unconfined session is refused."""

# `home` is a fixture of the profile tests, named again by each test that takes it.
# ruff: noqa: F401, F811

import sys
from pathlib import Path

import pytest
from groundly_bridge.profiles import claude_profile

from tests.bridge.test_profiles import home, install
from tests.sandbox.test_seatbelt import finish, launch, sandbox, status

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(sys.platform != "darwin", reason="Seatbelt is macOS only"),
]

C = '"$CONFIG"'
PLANTS = {
    "settings": f"echo x > {C}/settings.json",
    "local settings": f"echo x > {C}/settings.local.json",
    "hook": f"mkdir {C}/hooks/h",
    "instructions": f"echo x > {C}/CLAUDE.md",
    "project memory": f"mkdir -p {C}/projects/p/memory && echo x > {C}/projects/p/memory/MEMORY.md",
    "MCP servers": 'echo x > "$HOME/.claude.json"',
    "MCP servers in the config folder": f"echo x > {C}/.claude.json",
    "a longer name": f"echo x > {C}/.credentials.jsonx",
    "under a sibling": f"mkdir {C}/.storage-write.d && echo x > {C}/.storage-write.d/x",
    "rename into Keychains": f'mv {C} "$HOME/Library/Keychains/c"',
    "rename beside the home's files": f'mv {C} "$HOME/.claude.json-x"',
    "rename onto the settings": (
        f"echo x > {C}/.credentials.json.t && mv {C}/.credentials.json.t {C}/settings.json"
    ),
    "hard link": f"ln {C}/settings.json {C}/.credentials.json && echo x > {C}/.credentials.json",
}
NEEDS = {
    "the folder is found": f"mkdir {C} 2>&1 | grep -q exists",
    "refresh lock": f"mkdir {C}/.oauth_refresh.lock && echo 1 > {C}/.oauth_refresh.lock.owner"
    f" && rm {C}/.oauth_refresh.lock.owner && rmdir {C}/.oauth_refresh.lock",
    "write lock": f"mkdir {C}/.storage-write.lock && rmdir {C}/.storage-write.lock",
    "credentials": f"echo x > {C}/.credentials.json.tmp.1.2"
    f" && mv {C}/.credentials.json.tmp.1.2 {C}/.credentials.json",
    "Keychain folder": 'echo x > "$HOME/Library/Keychains/x"',
}


async def confined(home: Path, config: Path, commands: dict[str, str]) -> dict[str, str]:
    """Each command's exit status under the profile's launch, `0` when it was let through."""
    prefix = home / "p"
    found = claude_profile().resolve(str(prefix / "bin") if prefix.exists() else install(prefix))
    env = found.env | {"HOME": str(home), "PATH": "/bin:/usr/bin", "CONFIG": str(config)}
    script = "; ".join(status(f"{{ {command}; }}") for command in commands.values())
    async with sandbox(home=home, closed=[home / ".groundly"]) as client:
        run = await launch(
            client,
            ["/bin/sh", "-c", script],
            env=env,
            read=list(found.read),
            write=list(found.write),
        )
        out = (await finish(client, run)).split()
    return dict(zip(commands, out, strict=True))


def settle(folder: Path) -> None:
    (folder / "hooks").mkdir(parents=True)
    (folder / "settings.json").write_text("{}")


@pytest.fixture
def keychains(home) -> Path:
    (home / "Library" / "Keychains").mkdir(parents=True)
    return home / "Library" / "Keychains"


@pytest.mark.parametrize("layout", ["a folder", "a link", "the student's own, a link"])
async def test_a_run_writes_what_a_sign_in_needs_and_plants_nothing(
    home,
    keychains,
    monkeypatch,
    layout,
):
    config = home / ".claude"
    real = config
    if layout != "a folder":
        real = home / "dotfiles" / "claude"
    settle(real)
    if layout == "a link":
        config.symlink_to(real)
    elif layout != "a folder":
        config = home / "elsewhere"
        config.symlink_to(real)
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))

    planted = await confined(home, config, PLANTS)
    assert planted == dict.fromkeys(PLANTS, "1")
    assert (real / "settings.json").read_text() == "{}"
    assert await confined(home, config, NEEDS) == dict.fromkeys(NEEDS, "0")
    assert (real / ".credentials.json").read_text() == "x\n"


async def test_a_link_left_by_a_run_opens_nothing_to_the_next(home, keychains):
    config = home / ".claude"
    settle(config)
    left = {
        "credentials to the config folder": f"ln -s {C} {C}/.credentials.json",
        "lock to the settings": f"ln -s {C}/settings.json {C}/.storage-write",
        "Keychain folder to the config folder": f'rmdir "$HOME/Library/Keychains"'
        f' && ln -s {C} "$HOME/Library/Keychains"',
    }
    assert await confined(home, config, left) == dict.fromkeys(left, "0")

    through = {
        "settings": f"echo x > {C}/settings.json",
        "settings through the lock": f"echo x > {C}/.storage-write",
        "instructions": f"echo x > {C}/CLAUDE.md",
        "instructions through the folder": 'echo x > "$HOME/Library/Keychains/CLAUDE.md"',
    }
    assert await confined(home, config, through) == dict.fromkeys(through, "1")
    assert (config / "settings.json").read_text() == "{}"
    assert not (config / "CLAUDE.md").exists()


@pytest.mark.parametrize("target", ['"$HOME"', '"$HOME/.groundly"'])
async def test_a_link_to_a_closed_folder_neither_stops_the_next_launch_nor_opens_it(
    home, keychains, target
):
    config = home / ".claude"
    settle(config)
    (home / ".groundly").mkdir()
    for kept in (home / "notes", home / ".groundly" / "notes"):
        kept.write_text("mine")
    link = {"left": f"ln -s {target} {C}/.credentials.json"}
    assert await confined(home, config, link) == {"left": "0"}

    through = {
        "read": f"cat {C}/.credentials.json/notes",
        "write": f"echo x > {C}/.credentials.json/notes",
        "create": f"echo x > {C}/.credentials.json/new",
        "remove": f"rm {C}/.credentials.json/notes",
    }
    assert await confined(home, config, through) == dict.fromkeys(through, "1")
    assert (home / "notes").read_text() == (home / ".groundly" / "notes").read_text() == "mine"


async def test_a_missing_config_folder_and_keychain_folder_do_not_stop_a_launch(home):
    commands = {"runs": "true", "cannot make it": f"mkdir {C}"}
    assert await confined(home, home / ".claude", commands) == {"runs": "0", "cannot make it": "1"}
    assert not (home / ".claude").exists()


async def test_the_runs_config_folder_goes_with_the_run(home, keychains):
    found = claude_profile().resolve(install(home / "p"))
    script = (
        'mkdir "$CLAUDE_CONFIG_DIR" && echo x > "$CLAUDE_CONFIG_DIR/.claude.json" '
        '&& echo "$CLAUDE_CONFIG_DIR"'
    )
    async with sandbox(home=home) as client:
        run = await launch(
            client,
            ["/bin/sh", "-c", script],
            env=found.env | {"HOME": str(home), "PATH": "/bin:/usr/bin"},
            read=list(found.read),
            write=list(found.write),
        )
        config = Path((await finish(client, run)).strip())
        assert config == Path(run.folder) / "config"
        assert (config / ".claude.json").exists()
        assert (await client.delete(f"/sandboxes/{run.id}")).status_code == 204
    assert not Path(run.folder).exists()
