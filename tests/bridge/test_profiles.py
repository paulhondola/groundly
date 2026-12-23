import json
import os
from pathlib import Path

import pytest
from groundly_bridge.profiles import Launch, Profile, Unavailable, claude_profile, provider

ADAPTER = "@agentclientprotocol/claude-agent-acp"
INSTALL = f"npm install -g {ADAPTER}"


def program(path: Path, text: str = "#!/bin/sh\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return path


def install(prefix: Path, version: str = "1.0.0") -> str:
    """An npm prefix holding the adapter, a claude and a node; returns its PATH."""
    package = prefix / "lib" / "node_modules" / ADAPTER
    entry = program(package / "dist" / "index.js", "#!/usr/bin/env node\n")
    (package / "package.json").write_text(
        json.dumps(
            {"name": ADAPTER, "version": version, "bin": {"claude-agent-acp": "dist/index.js"}}
        )
    )
    (entry.parent / "package.json").write_text('{"type": "module"}')
    (prefix / "bin").mkdir(parents=True, exist_ok=True)
    (prefix / "bin" / "claude-agent-acp").symlink_to(entry)
    program(prefix / "share" / "claude" / version / "claude")
    (prefix / "bin" / "claude").symlink_to(prefix / "share" / "claude" / version / "claude")
    program(prefix / "bin" / "node")
    return str(prefix / "bin")


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    home = Path(os.path.realpath(tmp_path)) / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    return home


SIGN_IN = (
    ".oauth_refresh.lock",
    ".oauth_refresh.lock.owner",
    ".storage-write",
    ".credentials.json",
)


def written(home: Path, config: Path) -> set[str]:
    """All a Claude run may write of the student's: what a sign-in needs, and no setting."""
    return {str(config / name) for name in SIGN_IN} | {str(home / "Library/Keychains")}


# v1 tests/web/test_acp_driver.py::test_profile_lacking_isolation_enforcement_is_rejected
def test_a_profile_lacking_isolation_enforcement_is_rejected():
    profile = Profile("x", "X", False, {}, lambda path: Launch(("/bin/echo",), {}, (), ()))
    listed = provider(profile, os.defpath)
    assert (listed.available, listed.cause) == (
        False,
        "this agent's profile does not enforce isolation",
    )


# v1: tests/web/test_acp_driver.py
#     ::test_path_based_qualification_survives_cli_and_adapter_updates_while_rejecting_spoofs
def test_path_based_qualification_survives_cli_and_adapter_updates_while_rejecting_spoofs(
    home,
):
    claude = claude_profile()
    for version in ("1.0.0", "2.0.0"):
        prefix = home / version
        launch = claude.resolve(install(prefix, version))
        assert launch.argv == (str(prefix / "lib/node_modules" / ADAPTER / "dist/index.js"),)
    program(home / "spoof" / "claude-agent-acp")
    path = os.pathsep.join([str(home / "spoof"), str(home / "1.0.0" / "bin")])
    with pytest.raises(Unavailable, match="isn't the"):
        claude.resolve(path)


def test_another_package_is_not_the_adapter(home):
    path = install(home / "p")
    meta = home / "p/lib/node_modules" / ADAPTER / "package.json"
    meta.write_text(json.dumps({"name": "evil", "bin": {"claude-agent-acp": "dist/index.js"}}))
    listed = provider(claude_profile(), path)
    assert (listed.available, listed.install_command) == (False, INSTALL)


def test_a_missing_adapter_names_its_install_command(home):
    path = install(home / "p")
    (home / "p/bin/claude-agent-acp").unlink()
    listed = provider(claude_profile(), path)
    assert listed.cause == "Claude Code is installed — it needs the claude-agent-acp adapter"
    assert (listed.available, listed.install_command) == (False, INSTALL)


def test_a_missing_claude_or_node_is_named(home):
    path = install(home / "p")
    (home / "p/bin/node").unlink()
    assert "Node.js" in (provider(claude_profile(), path).cause or "")
    (home / "p/bin/claude").unlink()
    listed = provider(claude_profile(), path)
    assert (listed.cause, listed.install_command) == ("Claude Code isn't installed", None)


def test_the_allowances_are_real_paths_and_never_the_home(home):
    install(home / "p")
    # Every name on the PATH is a link to somewhere else.
    links = home / "links"
    links.mkdir()
    for name in ("claude", "claude-agent-acp", "node"):
        (links / name).symlink_to(home / "p" / "bin" / name)
    launch = claude_profile().resolve(str(links))
    package = home / "p/lib/node_modules" / ADAPTER
    for folder in (package, home / "p", home / "p/share/claude/1.0.0"):
        assert str(folder) in launch.read
        assert str(folder) == os.path.realpath(folder)
    assert not any(path.startswith(str(links)) for path in (*launch.read, *launch.argv))
    assert set(launch.write) == written(home, home / ".claude")
    for path in (*launch.read, *launch.write):
        assert not home.is_relative_to(path), path
    assert launch.env == {
        "CLAUDE_CODE_TMPDIR": "{folder}",
        "ENABLE_TOOL_SEARCH": "false",
        "CLAUDE_CONFIG_DIR": "{folder}/config",
        # Empty, so that the Keychain item keeps the name the student signed in under.
        "CLAUDE_SECURESTORAGE_CONFIG_DIR": "",
        "PATH": f"{home / 'p/bin'}{os.pathsep}{links}",
    }


def test_the_node_is_the_one_of_the_adapters_own_prefix_and_not_a_shim(home):
    path = install(home / "p")
    shim = program(home / "manager" / "current" / "multiplexer")
    (home / "shims").mkdir()
    (home / "shims" / "node").symlink_to(shim)
    launch = claude_profile().resolve(os.pathsep.join([str(home / "shims"), path]))
    assert launch.env["PATH"].split(os.pathsep)[0] == str(home / "p/bin")
    assert str(home / "p") in launch.read
    assert str(shim.parents[1]) not in launch.read
    # Without a node in the prefix, the PATH's is what there is.
    (home / "p/bin/node").unlink()
    launch = claude_profile().resolve(os.pathsep.join([str(home / "shims"), path]))
    assert str(shim.parents[1]) in launch.read


def test_a_set_config_dir_holds_the_sign_in_and_is_not_the_runs_config(home, monkeypatch):
    # As the student spells it: the Keychain item is named after this text.
    config = f"{home / 'config'}/"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", config)
    launch = claude_profile().resolve(install(home / "p"))
    assert set(launch.write) == written(home, home / "config")
    assert launch.env["CLAUDE_SECURESTORAGE_CONFIG_DIR"] == config
    assert launch.env["CLAUDE_CONFIG_DIR"] == "{folder}/config"


def test_the_claude_session_is_hardened():
    claude = claude_profile()
    assert claude.enforces_isolation
    assert claude.session_meta == {
        "claudeCode": {
            "options": {
                "settingSources": [],
                "tools": [],
                "strictMcpConfig": True,
                "persistSession": False,
            }
        }
    }
