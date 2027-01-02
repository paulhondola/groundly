"""What is specific to one agent: the binaries it must be, the session options, the environment
and what the sandbox opens for it."""

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from groundly_contracts.acp import Provider

NOT_ISOLATED = "this agent's profile does not enforce isolation"
_ADAPTER = "claude-agent-acp"
_PACKAGE = f"@agentclientprotocol/{_ADAPTER}"
_INSTALL = f"npm install -g {_PACKAGE}"
_MAX_METADATA = 1_048_576
# What the relay imports from this install. Named, never imported: the bridge may not import it.
_RELAY = ("groundly_mcp", "groundly_contracts")
# All that Claude writes in the student's config folder to stay signed in: the locks around a
# token refresh and around a save, and the credentials file it falls back to. Nothing a later
# session loads or runs may join them.
_SIGN_IN = (
    ".oauth_refresh.lock",
    ".oauth_refresh.lock.owner",
    ".storage-write",
    ".credentials.json",
)
# The tools of the Claude Code in claude-agent-acp 0.120.1, their other names included, and
# those of older adapters a student may still have. A tool's name is the agent's writing: a log
# takes it only if it is one of these.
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
    ProposeGoal DeferredToolPlaceholder RefreshMcpTools
    """.split()  # noqa: SIM905
)
# Claude's optional traffic, switched off where a run or a check may reach only its provider.
SWITCHES = {
    # Not Claude's one switch for all optional traffic: that one also turns off what the limit
    # is read with.
    "DISABLE_TELEMETRY": "1",
    "DISABLE_ERROR_REPORTING": "1",
    "DISABLE_AUTOUPDATER": "1",
    "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
    "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
}
_HOSTS = ("api.anthropic.com",)
# What a command of the bridge's own is given of its environment, besides PATH.
_SHORT_ENV = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE")
_BAD_NODE = "Groundly can't use this Node.js — install version 22 or later with nvm or fnm"
_USR = "/usr"
_REFUSED_ROOTS = ("/nix", "/home/linuxbrew")
_NODE_MAJOR = 22
_VERSION_SECONDS = 5.0
# A node's major version, by its path, modification time and size.
_versions: dict[tuple[str, int, int], int] = {}
SIGNED_OUT = (
    "Claude isn't signed in — run `claude` in a terminal, sign in with /login, then try again"
)
# A failed turn or a refused request is named from its error's code and `data.errorKind` alone:
# the message is the agent's text.
_AUTH_REQUIRED = -32000
# For a login that had just passed the sign-in check.
_REFUSED_SIGN_IN = (
    "Claude's sign-in was refused — start the run again; if that fails too, run `claude` in a "
    "terminal and sign in with /login"
)
_BILLING = "Claude's account has a billing problem — check your plan"
_UNAVAILABLE = "Claude's service is unavailable — try again in a few minutes"
_ERROR_KINDS = {
    "rate_limit": "Claude's rate or usage limit is reached — try again later",
    "billing_error": _BILLING,
    "account_on_hold": _BILLING,
    "overloaded": _UNAVAILABLE,
    "server_error": _UNAVAILABLE,
}


@dataclass(frozen=True)
class Failure:
    """An error the agent answered with. `message` is the agent's text: a talk may compare it,
    and it goes into no event, log or span."""

    code: object
    data: object = None
    message: str = ""
    meta: object = None


@dataclass(frozen=True)
class Talk:
    """How the bridge speaks with one agent."""

    adapter: str  # named in "update <adapter>"
    mode: str  # the mode a run must stay in
    tools: frozenset[str]  # the names a log may hold
    call_name: Callable[[Any], str | None]  # takes a tool call update or a permission's call
    # The sentence for a failure it knows; the flag says that a sign-in check came first.
    cause: Callable[[Failure, bool], str | None]
    general_pool: str  # the quota pool that covers every model
    paid_pool: str  # the one of paid usage
    model_pool: str  # what the ID of a pool for one model starts with
    capabilities: dict[str, object] | None = None  # sent with `initialize`
    startup: str | None = None  # the title of the report that Groundly's tools didn't start
    advice: str = ""  # follows the skill in a run's system prompt
    own_allowance: bool = False  # a model's pool stands in place of the general one


def _claude_name(call: Any) -> str | None:
    return call.name if "name" in call.model_fields_set else None


def _claude_cause(failure: Failure, checked: bool) -> str | None:
    if failure.code == _AUTH_REQUIRED:
        return _REFUSED_SIGN_IN if checked else SIGNED_OUT
    data = failure.data
    kind = data.get("errorKind") if isinstance(data, dict) else None
    return _ERROR_KINDS.get(kind) if isinstance(kind, str) else None


CLAUDE_TALK = Talk(
    _ADAPTER,
    "default",
    CLAUDE_TOOLS,
    _claude_name,
    _claude_cause,
    general_pool="plan",
    paid_pool="extra_usage",
    model_pool="seven_day_",
)


@dataclass(frozen=True)
class SignIn:
    """The student's installed Claude and the folder their sign-in is in."""

    claude: str
    folder: str


@dataclass(frozen=True)
class CodexSignIn:
    """Codex's server, run outside the sandbox to renew the sign-in, and what it is linked to."""

    argv: tuple[str, ...]
    file: str  # the student's auth.json, by its real path; never read
    settings: str
    env: dict[str, str] = field(default_factory=dict)
    limit: float = 20.0


AnySignIn = SignIn | CodexSignIn


@dataclass(frozen=True)
class Launch:
    argv: tuple[str, ...]
    env: dict[str, str]  # a value may hold "{folder}"; the sandbox fills in the run's folder
    read: tuple[str, ...]
    write: tuple[str, ...]
    hosts: tuple[str, ...] = ()
    sign_in: AnySignIn | None = None
    links: dict[str, str] = field(default_factory=dict)  # a name in the run's folder -> target
    # The cause if the install is no longer the one that was resolved.
    recheck: Callable[[], str | None] | None = field(default=None, compare=False)


@dataclass(frozen=True)
class Profile:
    id: str
    label: str
    enforces_isolation: bool
    session_meta: dict[str, object]
    resolve: Callable[[str], Launch]  # takes PATH; raises Unavailable
    talk: Talk = CLAUDE_TALK
    # Brings an adapter too old to say its limit up to date; None when there is no newer one.
    update_command: str | None = None


class Unavailable(RuntimeError):
    def __init__(self, cause: str, install_command: str | None = None) -> None:
        super().__init__(cause)
        self.cause = cause
        self.install_command = install_command


def provider(profile: Profile, path_env: str) -> Provider:
    cause, command, install = None, None, None
    if not profile.enforces_isolation:
        cause = NOT_ISOLATED
    else:
        try:
            found = "\0".join(installed(profile.resolve(path_env)))
            install = hashlib.sha256(found.encode("utf-8", "surrogateescape")).hexdigest()[:16]
        except Unavailable as exc:
            cause, command = exc.cause[:200], exc.install_command
    return Provider(
        id=profile.id,
        label=profile.label,
        available=cause is None,
        cause=cause,
        install_command=command,
        install=install,
    )


def _found(name: str, path_env: str) -> Path | None:
    found = shutil.which(name, path=path_env)
    return Path(os.path.realpath(found)) if found else None


def _is_adapter(entry: Path, adapter: str, package: str) -> bool:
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
            declared = data["bin"] if isinstance(data["bin"], str) else data["bin"][adapter]
            return data["name"] == package and Path(os.path.realpath(parent / declared)) == entry
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return False
    return False


def _package_root(entry: Path) -> Path:
    for parent in entry.parents:
        meta = parent / "package.json"
        if meta.is_file() and b'"name"' in meta.read_bytes():
            return parent
    return entry.parent


def _version(package: Path) -> str | None:
    try:
        return str(json.loads((package / "package.json").read_bytes())["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def installed(launch: Launch) -> tuple[str, str]:
    """The agent's program as it is installed now: its path and its package's version, so that
    an update in place is told from what was there before."""
    try:
        version = _version(_package_root(Path(launch.argv[0])))
    except OSError:
        version = None
    return launch.argv[0], version or ""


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


def short_env(path_env: str) -> dict[str, str]:
    env = {name: os.environ[name] for name in _SHORT_ENV if name in os.environ}
    return env | {"PATH": path_env}


def _run_node(node: str, env: dict[str, str]) -> bytes:
    return subprocess.run(
        [node, "--version"],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=_VERSION_SECONDS,
        check=True,
    ).stdout


def _usable(node: Path, path_env: str) -> bool:
    """Whether this node can run the adapter inside the Linux sandbox."""
    if not re.fullmatch(r"node(-\d+(\.\d+){0,2})?", node.name):
        return False
    if any(node.is_relative_to(root) for root in _REFUSED_ROOTS):
        return False
    try:
        with node.open("rb") as file:
            if file.read(4) != b"\x7fELF":
                return False
        found = node.stat()
        key = (str(node), found.st_mtime_ns, found.st_size)
        if (major := _versions.get(key)) is None:
            answer = re.match(rb"v(\d+)\.", _run_node(str(node), short_env(path_env)))
            if answer is None:
                return False
            major = _versions[key] = int(answer[1])
    except (OSError, subprocess.SubprocessError):
        return False
    return major >= _NODE_MAJOR


def _linux_node(node: Path, path_env: str) -> tuple[str, dict[str, str]]:
    """The folder a Linux run's PATH starts with, so that `#!/usr/bin/env node` finds this node,
    and the links the run's folder needs for that."""
    if not _usable(node, path_env):
        raise Unavailable(_BAD_NODE)
    if node.name != "node":
        # The sandbox opens /usr with its links, and no link to the node outside it.
        first = shutil.which("node", path=path_env)
        inside = (
            first and Path(first).is_relative_to(_USR) and Path(os.path.realpath(first)) == node
        )
        if not inside:
            return "{folder}/bin", {"bin/node": str(node)}
    return str(node.parent), {}


def _programs(path_env: str) -> tuple[Path, Path, Path, Path]:
    """Claude, the adapter's entry, its package and the node that runs it."""
    claude = _found("claude", path_env)
    if claude is None or not claude.is_file():
        raise Unavailable("Claude Code isn't installed")
    adapter = _found(_ADAPTER, path_env)
    if adapter is None:
        raise Unavailable(f"Claude Code is installed — it needs the {_ADAPTER} adapter", _INSTALL)
    if not _is_adapter(adapter, _ADAPTER, _PACKAGE):
        raise Unavailable(f"the {_ADAPTER} on your PATH isn't the {_PACKAGE} package", _INSTALL)
    package = _package_root(adapter)
    node = _node(package, path_env)
    if node is None:
        raise Unavailable(f"{_ADAPTER} needs Node.js, which isn't on your PATH")
    return claude, adapter, package, node


def _env(node_dir: str, path_env: str, sign_in: str) -> dict[str, str]:
    return {
        "CLAUDE_CODE_TMPDIR": "{folder}",
        # Claude defers MCP tools behind a tool-search tool, which no run is given.
        "ENABLE_TOOL_SEARCH": "false",
        # The adapter's `#!/usr/bin/env node` must find the node that is opened for it.
        "PATH": f"{node_dir}{os.pathsep}{path_env}",
        # The run's own config folder, so that it can plant nothing in the student's.
        "CLAUDE_CONFIG_DIR": "{folder}/config",
        # Where the sign-in stays. Claude names its Keychain item after this text, and after
        # nothing when it is empty, so it is passed on as the student spells it.
        "CLAUDE_SECURESTORAGE_CONFIG_DIR": sign_in,
    }


def _claude(path_env: str) -> Launch:
    claude, adapter, package, node = _programs(path_env)
    home = Path.home()
    own = os.environ.get("CLAUDE_CONFIG_DIR", "")
    env = _env(str(node.parent), path_env, own)
    config = Path(own or home / ".claude")
    write = (*(str(config / name) for name in _SIGN_IN), str(home / "Library" / "Keychains"))
    read = dict.fromkeys(
        (str(package), str(node.parent.parent), str(claude.parent), *_relay_reads())
    )
    return Launch((str(adapter),), env, tuple(read), write)


def _claude_linux(path_env: str) -> Launch:
    """Everything is opened read-only: the sign-in is renewed before the run, outside it."""
    _, adapter, package, node = _programs(path_env)
    node_dir, links = _linux_node(node, path_env)
    # As found, links and all: a version manager's link runs under its own name only.
    claude = shutil.which("claude", path=path_env)
    assert claude, "it was just found"
    config = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    read = dict.fromkeys(
        (str(package), str(node), *_relay_reads(), str(Path(config) / ".credentials.json"))
    )
    return Launch(
        (str(adapter),),
        _env(node_dir, path_env, config) | SWITCHES,
        tuple(read),
        (),
        hosts=_HOSTS,
        sign_in=SignIn(str(Path(claude).absolute()), config),
        links=links,
    )


def claude_profile(platform: str = sys.platform) -> Profile:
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
        resolve=_claude_linux if platform == "linux" else _claude,
        update_command=_INSTALL,
    )
