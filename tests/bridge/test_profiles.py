import json
import os
import re
from importlib.metadata import requires
from pathlib import Path

import pytest
from groundly_bridge import profiles
from groundly_bridge.profiles import (
    Launch,
    Profile,
    SignIn,
    Unavailable,
    claude_profile,
    provider,
)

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
    claude = claude_profile(platform="darwin")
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
    listed = provider(claude_profile(platform="darwin"), path)
    assert (listed.available, listed.install_command) == (False, INSTALL)


def test_a_missing_adapter_names_its_install_command(home):
    path = install(home / "p")
    (home / "p/bin/claude-agent-acp").unlink()
    listed = provider(claude_profile(platform="darwin"), path)
    assert listed.cause == "Claude Code is installed — it needs the claude-agent-acp adapter"
    assert (listed.available, listed.install_command) == (False, INSTALL)


def test_a_missing_claude_or_node_is_named(home):
    path = install(home / "p")
    (home / "p/bin/node").unlink()
    assert "Node.js" in (provider(claude_profile(platform="darwin"), path).cause or "")
    (home / "p/bin/claude").unlink()
    listed = provider(claude_profile(platform="darwin"), path)
    assert (listed.cause, listed.install_command) == ("Claude Code isn't installed", None)


def test_the_allowances_are_real_paths_and_never_the_home(home):
    install(home / "p")
    # Every name on the PATH is a link to somewhere else.
    links = home / "links"
    links.mkdir()
    for name in ("claude", "claude-agent-acp", "node"):
        (links / name).symlink_to(home / "p" / "bin" / name)
    launch = claude_profile(platform="darwin").resolve(str(links))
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
    launch = claude_profile(platform="darwin").resolve(os.pathsep.join([str(home / "shims"), path]))
    assert launch.env["PATH"].split(os.pathsep)[0] == str(home / "p/bin")
    assert str(home / "p") in launch.read
    assert str(shim.parents[1]) not in launch.read
    # Without a node in the prefix, the PATH's is what there is.
    (home / "p/bin/node").unlink()
    launch = claude_profile(platform="darwin").resolve(os.pathsep.join([str(home / "shims"), path]))
    assert str(shim.parents[1]) in launch.read


def test_a_set_config_dir_holds_the_sign_in_and_is_not_the_runs_config(home, monkeypatch):
    # As the student spells it: the Keychain item is named after this text.
    config = f"{home / 'config'}/"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", config)
    launch = claude_profile(platform="darwin").resolve(install(home / "p"))
    assert set(launch.write) == written(home, home / "config")
    assert launch.env["CLAUDE_SECURESTORAGE_CONFIG_DIR"] == config
    assert launch.env["CLAUDE_CONFIG_DIR"] == "{folder}/config"


def test_the_claude_session_is_hardened():
    claude = claude_profile(platform="darwin")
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


SWITCHES = {
    "DISABLE_TELEMETRY": "1",
    "DISABLE_ERROR_REPORTING": "1",
    "DISABLE_AUTOUPDATER": "1",
    "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
    "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
}
BAD_NODE = "Groundly can't use this Node.js — install version 22 or later with nvm or fnm"


def native(path: Path, text: str = "") -> Path:
    """A stand-in for a native program: it starts as one and is never run."""
    program(path)
    path.write_bytes(b"\x7fELF" + text.encode())
    return path


@pytest.fixture
def versions(monkeypatch) -> list[str]:
    """Stands in for running `node --version`: what was asked. A test sets what a path answers
    by writing it after the ELF start of its file."""
    asked: list[str] = []

    def run(node: str, env: dict[str, str]) -> bytes:
        asked.append(node)
        return Path(node).read_bytes()[4:] or b"v22.0.0\n"

    monkeypatch.setattr(profiles, "_run_node", run)
    return asked


def linux_install(prefix: Path) -> str:
    path = install(prefix)
    native(prefix / "bin" / "node")
    return path


def with_node(home: Path, node: Path, linked: str | None = None) -> str:
    """A PATH whose only `node` is this one, which the adapter's prefix does not hold."""
    path = install(home / "adapter")
    (home / "adapter/bin/node").unlink()
    if linked is None:
        return os.pathsep.join([str(node.parent), path])
    (home / linked).mkdir(parents=True)
    (home / linked / "node").symlink_to(node)
    return os.pathsep.join([str(home / linked), path])


def linux(path: str) -> Launch:
    return claude_profile(platform="linux").resolve(path)


@pytest.mark.parametrize("own", [None, "config", "config/"])
def test_the_linux_launch_opens_exactly_what_it_names(home, monkeypatch, versions, own):
    config = str(home / ".claude")
    if own:
        config = f"{home}/{own}"
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", config)
    path = linux_install(home / "p")
    launch = linux(path)
    package = home / "p/lib/node_modules" / ADAPTER
    node = home / "p/bin/node"
    credentials = f"{config.rstrip('/')}/.credentials.json"
    assert launch == Launch(
        argv=(str(package / "dist/index.js"),),
        env={
            "CLAUDE_CODE_TMPDIR": "{folder}",
            "ENABLE_TOOL_SEARCH": "false",
            "CLAUDE_CONFIG_DIR": "{folder}/config",
            "CLAUDE_SECURESTORAGE_CONFIG_DIR": config,
            "PATH": f"{node.parent}{os.pathsep}{path}",
            **SWITCHES,
        },
        read=tuple(dict.fromkeys((str(package), str(node), *profiles._relay_reads(), credentials))),
        write=(),
        hosts=("api.anthropic.com",),
        sign_in=SignIn(str(home / "p/bin/claude"), config),
    )


def test_the_sandbox_opens_every_groundly_package_the_relay_needs():
    needed, left = set(), ["groundly-mcp"]
    while left:
        package = left.pop()
        if package not in needed:
            needed.add(package)
            left += re.findall(r"^groundly-\w+", "\n".join(requires(package) or ()), re.MULTILINE)
    assert {name.replace("_", "-") for name in profiles._RELAY} == needed


def test_these_nodes_are_accepted(home, monkeypatch, versions):
    nvm = native(home / "nvm/versions/node/v22.1.0/bin/node")
    fnm = native(home / "fnm/node-versions/v24.0.0/installation/bin/node", "v24.0.0\n")
    debian = native(home / "usr/bin/node", "v22.12.0\n")
    monkeypatch.setattr(profiles, "_USR", str(home / "fedora/usr"))
    fedora = native(home / "fedora/usr/bin/node-22")
    (fedora.parent / "node").symlink_to(fedora)
    for name, node, linked in (
        ("nvm", nvm, None),
        ("fnm", fnm, "multishell"),
        ("debian", debian, None),
        ("fedora", fedora, None),
    ):
        scene = home / name / "scene"
        launch = linux(with_node(scene, node, linked and f"../{linked}"))
        assert str(node) in launch.read, name
        assert launch.env["PATH"].split(os.pathsep)[0] == str(node.parent), name
        assert launch.links == {}, name


@pytest.mark.parametrize(
    "real",
    [
        "opt/node/bin/node-22",
        "opt/node/bin/node-22.11.0",
        "usr/local/lib/nodejs/node-22",  # in /usr, and found through a link outside it
    ],
)
def test_a_versioned_node_outside_usr_gets_a_link_named_node(home, monkeypatch, versions, real):
    monkeypatch.setattr(profiles, "_USR", str(home / "usr"))
    node = native(home / real)
    launch = linux(with_node(home, node, "links"))
    assert launch.links == {"bin/node": str(node)}
    assert launch.env["PATH"].split(os.pathsep)[0] == "{folder}/bin"
    assert str(node.parent) not in launch.env["PATH"].split(os.pathsep)
    assert str(node) in launch.read


@pytest.mark.parametrize(
    "name, text",
    [
        ("volta-shim", ""),
        ("node-22.1.2.3", ""),
        ("nodejs", ""),
        ("node", "v20.19.0\n"),
        ("node", "nonsense"),
    ],
)
def test_these_nodes_are_refused(home, versions, name, text):
    node = native(home / "other/bin" / name, text)
    path = with_node(home, node, None if name == "node" else "links")
    listed = provider(claude_profile(platform="linux"), path)
    assert (listed.available, listed.cause, listed.install_command) == (False, BAD_NODE, None)
    assert bool(versions) == bool(text), "only a program that passes the rest is run"


def test_a_script_named_node_is_refused_and_never_run(home, versions):
    path = install(home / "p")
    listed = provider(claude_profile(platform="linux"), path)
    assert (listed.cause, versions) == (BAD_NODE, [])


@pytest.mark.parametrize("root", ["nix", "linuxbrew"])
def test_a_node_under_nix_or_homebrew_is_refused(home, monkeypatch, versions, root):
    assert profiles._REFUSED_ROOTS == ("/nix", "/home/linuxbrew")
    node = native(home / root / "bin/node")
    path = with_node(home, node)
    assert str(node) in linux(path).read  # nothing but where it lies is wrong with it
    monkeypatch.setattr(profiles, "_REFUSED_ROOTS", (str(home / root),))
    versions.clear()
    listed = provider(claude_profile(platform="linux"), path)
    assert (listed.cause, versions) == (BAD_NODE, [])


def test_a_node_that_never_answers_is_refused(home, monkeypatch):
    sleeper = program(home / "sleeper", "#!/bin/sh\nexec sleep 60\n")
    run = profiles._run_node
    monkeypatch.setattr(profiles, "_run_node", lambda node, env: run(str(sleeper), env))
    monkeypatch.setattr(profiles, "_VERSION_SECONDS", 0.2)
    listed = provider(claude_profile(platform="linux"), linux_install(home / "p"))
    assert (listed.available, listed.cause, listed.install_command) == (False, BAD_NODE, None)


def test_a_missing_node_keeps_its_sentence_on_linux(home, versions):
    path = linux_install(home / "p")
    (home / "p/bin/node").unlink()
    cause = provider(claude_profile(platform="linux"), path).cause
    assert cause == "claude-agent-acp needs Node.js, which isn't on your PATH"


def test_claude_is_run_under_the_name_it_was_found(home, versions):
    path = linux_install(home / "p")
    mise = program(home / "mise/bin/mise")
    (home / "shims").mkdir()
    (home / "shims/claude").symlink_to(mise)
    launch = linux(os.pathsep.join([str(home / "shims"), path]))
    assert launch.sign_in is not None
    assert launch.sign_in.claude == str(home / "shims/claude")
    assert not any("mise" in part for part in launch.read)


def test_the_version_is_asked_once_for_one_file(home, versions):
    path = linux_install(home / "p")
    linux(path)
    linux(path)
    assert versions == [str(home / "p/bin/node")]
    native(home / "p/bin/node", "v24.0.0\n")
    linux(path)
    assert len(versions) == 2


def test_node_is_asked_with_a_short_environment(home, monkeypatch):
    record = home / "record"
    script = program(
        home / "script", f'#!/bin/sh\n/usr/bin/env > "{record}"\necho "$@" >> "{record}"\n'
    )
    monkeypatch.setenv("CANARY", "canary-value")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key-value")
    monkeypatch.setenv("LANG", "C.UTF-8")
    profiles._run_node(str(script), profiles.short_env("/a/bin:/bin"))
    seen = record.read_text().splitlines()
    assert {f"HOME={home}", "LANG=C.UTF-8", "PATH=/a/bin:/bin", "--version"} <= set(seen)
    assert not any("canary-value" in line or "key-value" in line for line in seen)
