"""What is specific to one agent: the binaries it must be, the session options, the environment
and what the sandbox opens for it."""

import importlib.util
import json
import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from groundly_contracts.acp import Provider

NOT_ISOLATED = "this agent's profile does not enforce isolation"
_ADAPTER = "claude-agent-acp"
_PACKAGE = f"@agentclientprotocol/{_ADAPTER}"
_INSTALL = f"npm install -g {_PACKAGE}"
_MAX_METADATA = 1_048_576
# What the relay imports from this install. Named, never imported: the bridge may not import it.
_RELAY = ("groundly_mcp", "groundly_client", "groundly_contracts")
# All that Claude writes in the student's config folder to stay signed in: the locks around a
# token refresh and around a save, and the credentials file it falls back to. Nothing a later
# session loads or runs may join them.
_SIGN_IN = (
    ".oauth_refresh.lock",
    ".oauth_refresh.lock.owner",
    ".storage-write",
    ".credentials.json",
)
# The tools of the Claude Code in claude-agent-acp 0.115.1, their other names included. A
# tool's name is the agent's writing: a log takes it only if it is one of these.
CLAUDE_TOOLS = frozenset(
    """
    Agent Artifact AskUserQuestion Bash ClaudeDesign CronCreate CronDelete CronList Edit
    EndConversation EnterPlanMode EnterWorktree ExitPlanMode ExitWorktree Glob Grep ListAgents
    ListMcpResourcesTool LSP Monitor NotebookEdit OfferChromeSetup PowerShell Projects
    propose_skills PushNotification Read ReadMcpResourceDirTool ReadMcpResourceTool
    ReadNotifications RemoteTrigger ReportFindings ScheduleWakeup SendFeedback SendMessage
    SendUserFile SendUserMessage SetGoal ShareOnboardingGuide ShowOnboardingRolePicker Skill
    SubagentHandback TaskCreate TaskGet TaskList TaskStop TaskUpdate TodoWrite ToolSearch
    WaitForMcpServers WebFetch WebSearch Workflow Write
    Task KillShell KillBash ListPeers Brief ListMcpResources ReadMcpResource ReadMcpResourceDir
    ProposeGoal DeferredToolPlaceholder
    """.split()  # noqa: SIM905
)


@dataclass(frozen=True)
class Launch:
    argv: tuple[str, ...]
    env: dict[str, str]  # a value may hold "{folder}"; the sandbox fills in the run's folder
    read: tuple[str, ...]
    write: tuple[str, ...]


@dataclass(frozen=True)
class Profile:
    id: str
    label: str
    enforces_isolation: bool
    session_meta: dict[str, object]
    resolve: Callable[[str], Launch]  # takes PATH; raises Unavailable


class Unavailable(RuntimeError):
    def __init__(self, cause: str, install_command: str | None = None) -> None:
        super().__init__(cause)
        self.cause = cause
        self.install_command = install_command


def provider(profile: Profile, path_env: str) -> Provider:
    cause, command = None, None
    if not profile.enforces_isolation:
        cause = NOT_ISOLATED
    else:
        try:
            profile.resolve(path_env)
        except Unavailable as exc:
            cause, command = exc.cause[:200], exc.install_command
    return Provider(
        id=profile.id,
        label=profile.label,
        available=cause is None,
        cause=cause,
        install_command=command,
    )


def _found(name: str, path_env: str) -> Path | None:
    found = shutil.which(name, path=path_env)
    return Path(os.path.realpath(found)) if found else None


def _is_adapter(entry: Path) -> bool:
    """Whether `entry` is the bin that the adapter's own npm package declares."""
    for parent in entry.parents[:6]:
        if parent.name == "node_modules":
            return False
        meta = parent / "package.json"
        if not meta.is_file() or meta.is_symlink() or meta.stat().st_size > _MAX_METADATA:
            continue
        try:
            data = json.loads(meta.read_bytes())
            # An ESM package commonly holds a dist/package.json of only {"type": "module"}.
            if not isinstance(data.get("name"), str):
                continue
            declared = data["bin"] if isinstance(data["bin"], str) else data["bin"][_ADAPTER]
            return data["name"] == _PACKAGE and Path(os.path.realpath(parent / declared)) == entry
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return False
    return False


def _package_root(entry: Path) -> Path:
    for parent in entry.parents:
        meta = parent / "package.json"
        if meta.is_file() and b'"name"' in meta.read_bytes():
            return parent
    return entry.parent


def installed(launch: Launch) -> tuple[str, str]:
    """The agent's program as it is installed now: its path and its package's version, so that
    an update in place is told from what was there before."""
    try:
        meta = _package_root(Path(launch.argv[0])) / "package.json"
        version = str(json.loads(meta.read_bytes())["version"])
    except (OSError, ValueError, KeyError, TypeError):
        version = ""
    return launch.argv[0], version


def _node(package: Path, path_env: str) -> Path | None:
    """The node of the npm prefix the adapter is installed in, else the one on the PATH. The
    PATH's may be a version manager's shim, which cannot be followed inside the sandbox."""
    for folder in package.parents:
        if folder.name == "node_modules" and folder.parent.name == "lib":
            node = folder.parent.parent / "bin" / "node"
            if node.is_file() and os.access(node, os.X_OK):
                return Path(os.path.realpath(node))
    return _found("node", path_env)


def _relay_reads() -> list[str]:
    # As Python spells them, links and all: the sandbox opens each link it is shown.
    paths = [sys.executable, sys.prefix, sys.base_prefix]
    for name in _RELAY:
        spec = importlib.util.find_spec(name)
        assert spec and spec.origin, f"{name} is installed beside the bridge"
        entry = Path(spec.origin).parent.parent
        if not entry.is_relative_to(sys.prefix):
            paths.append(str(entry))
    return paths


def _claude(path_env: str) -> Launch:
    claude = _found("claude", path_env)
    if claude is None or not claude.is_file():
        raise Unavailable("Claude Code isn't installed")
    adapter = _found(_ADAPTER, path_env)
    if adapter is None:
        raise Unavailable(f"Claude Code is installed — it needs the {_ADAPTER} adapter", _INSTALL)
    if not _is_adapter(adapter):
        raise Unavailable(f"the {_ADAPTER} on your PATH isn't the {_PACKAGE} package", _INSTALL)
    package = _package_root(adapter)
    node = _node(package, path_env)
    if node is None:
        raise Unavailable(f"{_ADAPTER} needs Node.js, which isn't on your PATH")

    home = Path.home()
    own = os.environ.get("CLAUDE_CONFIG_DIR", "")
    env = {
        "CLAUDE_CODE_TMPDIR": "{folder}",
        # Claude defers MCP tools behind a tool-search tool, which no run is given.
        "ENABLE_TOOL_SEARCH": "false",
        # The adapter's `#!/usr/bin/env node` must find the node that is opened for it.
        "PATH": f"{node.parent}{os.pathsep}{path_env}",
        # The run's own config folder, so that it can plant nothing in the student's.
        "CLAUDE_CONFIG_DIR": "{folder}/config",
        # Where the sign-in stays. Claude names its Keychain item after this text, and after
        # nothing when it is empty, so it is passed on as the student spells it.
        "CLAUDE_SECURESTORAGE_CONFIG_DIR": own,
    }
    config = Path(own or home / ".claude")
    write = (*(str(config / name) for name in _SIGN_IN), str(home / "Library" / "Keychains"))
    read = dict.fromkeys(
        (str(package), str(node.parent.parent), str(claude.parent), *_relay_reads())
    )
    return Launch((str(adapter),), env, tuple(read), write)


def claude_profile() -> Profile:
    return Profile(
        id="claude",
        label="Claude",
        enforces_isolation=True,
        session_meta={
            "claudeCode": {
                "options": {
                    "settingSources": [],
                    "tools": [],
                    "strictMcpConfig": True,
                    "persistSession": False,
                }
            }
        },
        resolve=_claude,
    )
