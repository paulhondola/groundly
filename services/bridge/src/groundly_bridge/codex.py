"""What is specific to Codex: how the bridge speaks with its adapter, codex-acp."""

import asyncio
import contextlib
import json
import os
import signal
import sys
import tomllib
from pathlib import Path
from typing import Any

from groundly_bridge.profiles import (
    CodexSignIn,
    Failure,
    Launch,
    Profile,
    Talk,
    Unavailable,
    _found,
    _is_adapter,
    _linux_node,
    _node,
    _package_root,
    _relay_reads,
    short_env,
)

__all__ = ["CodexSignIn", "codex_profile", "version_cause"]

ADAPTER_VERSION = "2.18.0"
CODEX_VERSION = "0.180.0"
_ADAPTER = "codex-acp"
_PACKAGE = f"@agentclientprotocol/{_ADAPTER}"
_CODEX = Path("node_modules", "@openai", "codex")  # inside the adapter's package
INSTALL = f"npm install -g --before 2026-12-31 {_PACKAGE}@{ADAPTER_VERSION}"
SETTINGS = Path(__file__).with_name("codex.toml")
UNCHECKED = "Codex's sign-in could not be checked — check your connection, then try again"
_HOSTS = ("chatgpt.com",)
_ELSEWHERE = (
    "Codex's sign-in isn't kept in a file — set cli_auth_credentials_store = \"file\" in "
    "Codex's config.toml, then run codex login"
)
DEAD_RENEWAL = "http://127.0.0.1:9/groundly-no-renewal"
# The tools Codex keeps with its settings. A tool's name is the agent's writing: a log takes it
# only if it is one of these.
CODEX_TOOLS = frozenset(
    {
        "apply_patch",
        "exec_command",
        "write_stdin",
        "request_permissions",
        "mcp__codex__list_mcp_resources",
        "mcp__codex__list_mcp_resource_templates",
        "mcp__groundly__read_mcp_resource",
    }
)
SIGNED_OUT = "Codex isn't signed in — run `codex login` in a terminal, then try again"
REFUSED = "Codex's sign-in is no longer accepted — run `codex login` in a terminal, then try again"
ENDED = "Codex's sign-in ended — start again; if that fails too, run `codex login` in a terminal"
LIMIT = "Codex's usage limit is reached — try again later"
OUTAGE = "Codex's service is unavailable — try again in a few minutes"
_AUTH_REQUIRED = -32000
_USAGE_LIMIT = -32003
OTHER_LOGIN = (
    "Agent runs need Codex signed in with ChatGPT — run `codex login` in a terminal, then try again"
)
_MAX_ANSWERS = 1 << 20
# How long a server that has answered may take to end, within the check's limit.
_EXIT_GRACE = 5.0
# All that Codex's server is ever written: no thread and no prompt.
_QUESTIONS = (
    {
        "id": 1,
        "method": "initialize",
        "params": {"clientInfo": {"name": "groundly-bridge", "version": "2.0.0"}},
    },
    {"method": "initialized"},
    {"id": 2, "method": "account/read", "params": {"refreshToken": False}},
    {
        "id": 3,
        "method": "getAuthStatus",
        "params": {"includeToken": False, "refreshToken": False},
    },
)
# The adapter says why a turn failed only to a client that announces it reads this.
_CAPABILITIES: dict[str, object] = {
    "_meta": {"jetbrains": {"air": {"version": 1, "capabilities": ["sessionFailure"]}}}
}


def _call_name(call: Any) -> str | None:
    named = call.name if "name" in call.model_fields_set else None
    if named is None and (call.field_meta or {}).get("is_mcp_tool_call") is True:
        # Only under that mark: without it, `rawInput` may be arguments the model wrote.
        raw = call.raw_input if isinstance(call.raw_input, dict) else {}
        server, tool = raw.get("server"), raw.get("tool")
        if isinstance(server, str) and isinstance(tool, str):
            return f"mcp__{server}__{tool}"
    if named is None and call.kind == "edit":
        return "apply_patch"
    return named


def _category(meta: object) -> str | None:
    for key in ("jetbrains", "air", "sessionFailure", "category"):
        meta = meta.get(key) if isinstance(meta, dict) else None
    return meta if isinstance(meta, str) else None


def _cause(failure: Failure, checked: bool) -> str | None:
    # The dead renewal address in a message: the run's sign-in expired and could not be renewed.
    if failure.code == _AUTH_REQUIRED or DEAD_RENEWAL in failure.message:
        return ENDED if checked else SIGNED_OUT
    category = _category(failure.meta)
    if failure.code == _USAGE_LIMIT or category == "limit":
        return LIMIT
    return OUTAGE if category in ("connection", "service") else None


# Codex cuts what one call shows the model at 10,000 tokens, its default, which is left alone.
# The largest reply Groundly gives is longer, and a tool that writes must not be called again.
_LARGE_REPLIES = (
    "A call shows about 30,000 characters and cuts the rest. Keep a larger reply with store() "
    "and print it from load() in parts, in separate calls. Never repeat a Groundly call only "
    "because its reply was cut."
)

TALK = Talk(
    "codex-acp",
    "read-only",
    CODEX_TOOLS,
    _call_name,
    _cause,
    general_pool="codex",
    paid_pool="credits",
    model_pool="",
    capabilities=_CAPABILITIES,
    startup="mcp__groundly__startup",
    advice=_LARGE_REPLIES,
    own_allowance=True,
)


def _verdict(account_answer: dict, status_answer: dict) -> str | None:
    """None for a ChatGPT sign-in, else the sentence. Two fields are read, and no other."""
    if "error" in account_answer or "error" in status_answer:
        return UNCHECKED
    try:
        account = account_answer["result"]["account"]
        if account is None:
            return SIGNED_OUT if status_answer["result"]["authMethod"] is None else REFUSED
        kind = account["type"]
    except (KeyError, TypeError):
        return UNCHECKED
    return None if kind == "chatgpt" else OTHER_LOGIN


async def _answers(stdout: asyncio.StreamReader) -> tuple[dict, dict] | None:
    """The answers 2 and 3, or None if the output ends, or grows too long, before both."""
    found: dict[int, dict] = {}
    pending, read = b"", 0
    while chunk := await stdout.read(4096):
        read += len(chunk)
        if read > _MAX_ANSWERS:
            return None
        *lines, pending = (pending + chunk).split(b"\n")
        for line in lines:
            message = json.loads(line)
            if not isinstance(message, dict):
                return None
            if "method" not in message and message.get("id") in (2, 3):
                found[message["id"]] = message
        if len(found) == 2:
            return found[2], found[3]
    return None


async def _drain(stdout: asyncio.StreamReader) -> None:
    while await stdout.read(4096):
        pass


async def exited(process: asyncio.subprocess.Process) -> None:
    # Not `wait()`: it also waits for the pipes, which what the process started can hold open.
    while process.returncode is None:
        await asyncio.sleep(0.05)


async def renew(sign_in: CodexSignIn, folder: str) -> str | None:
    """Have Codex's server renew an expired sign-in, outside the sandbox, in the empty private
    `folder`: None when a run may start, else the sentence. The answers hold the student's email
    address: nothing of them is kept, logged or traced."""
    if not os.path.exists(sign_in.file):
        return SIGNED_OUT
    os.symlink(sign_in.file, os.path.join(folder, "auth.json"))
    os.symlink(sign_in.settings, os.path.join(folder, "config.toml"))
    env = short_env(os.environ.get("PATH", os.defpath))
    env |= {"HOME": folder, "CODEX_HOME": folder, "TMPDIR": folder} | sign_in.env
    process = drain = answers = None
    try:
        async with asyncio.timeout(sign_in.limit):
            process = await asyncio.create_subprocess_exec(
                *sign_in.argv,
                "app-server",
                cwd=folder,
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,  # so that what it started is killed with it
            )
            assert process.stdin and process.stdout
            process.stdin.write("".join(json.dumps(q) + "\n" for q in _QUESTIONS).encode())
            await process.stdin.drain()
            answers = await _answers(process.stdout)
            if answers is not None:
                process.stdin.close()
                drain = asyncio.create_task(_drain(process.stdout))  # unread output holds it up
                async with asyncio.timeout(_EXIT_GRACE):
                    await exited(process)
    except (OSError, ValueError, RecursionError):  # a TimeoutError is an OSError
        pass  # once both answers are in, the verdict stands
    finally:
        if drain:
            drain.cancel()
        if process:
            # Even after a good answer: what it started may outlive it.
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            await exited(process)
            # Our ends of the pipes, which a process of another group may still hold.
            process._transport.close()  # pyrefly: ignore[missing-attribute]
    return UNCHECKED if answers is None else _verdict(*answers)


def _version(package: Path) -> str | None:
    try:
        return str(json.loads((package / "package.json").read_bytes())["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def version_cause(package: Path) -> str | None:
    """The cause, when the adapter at `package` or the Codex inside it isn't the tested one."""
    if _version(package) != ADAPTER_VERSION:
        return (
            f"Groundly was tested with {_ADAPTER} {ADAPTER_VERSION}, "
            "and another version is installed"
        )
    if _version(package / _CODEX) != CODEX_VERSION:
        return (
            f"Groundly was tested with Codex {CODEX_VERSION} inside {_ADAPTER}, "
            "and another version is installed"
        )
    return None


def _changed(package: Path) -> str | None:
    """`version_cause` just before a launch, where no install command stands beside it."""
    cause = version_cause(package)
    return cause and f"{cause} — run `{INSTALL}`"


def _kept_in_a_file(folder: Path) -> bool:
    try:
        settings = tomllib.loads((folder / "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return True  # Codex's default
    return settings.get("cli_auth_credentials_store", "file") == "file"


def _resolve(
    path_env: str, platform: str, settings: Path, renewal_env: dict[str, str] | None
) -> Launch:
    folder = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    sign_in = os.path.realpath(folder / "auth.json")
    adapter = _found(_ADAPTER, path_env)
    if adapter is None:
        if _found("codex", path_env) is None and not os.path.exists(sign_in):
            raise Unavailable("Codex isn't installed")
        raise Unavailable(f"Codex is installed — it needs the {_ADAPTER} adapter", INSTALL)
    if not _is_adapter(adapter, _ADAPTER, _PACKAGE):
        raise Unavailable(f"the {_ADAPTER} on your PATH isn't the {_PACKAGE} package", INSTALL)
    package = _package_root(adapter)
    if cause := version_cause(package):
        raise Unavailable(cause, INSTALL)
    if not _kept_in_a_file(folder):
        raise Unavailable(_ELSEWHERE)
    node = _node(package, path_env)
    if node is None:
        raise Unavailable(f"{_ADAPTER} needs Node.js, which isn't on your PATH")
    if platform == "linux":
        (node_dir, links), opened, hosts = _linux_node(node, path_env), node, _HOSTS
    else:
        node_dir, links, opened, hosts = str(node.parent), {}, node.parent.parent, ()
    read = dict.fromkeys((str(package), str(opened), *_relay_reads(), sign_in, str(settings)))
    return Launch(
        (str(adapter),),
        {
            # The run's own, empty but for the two links: nothing else of the student's gets in.
            "CODEX_HOME": "{folder}/codex",
            "INITIAL_AGENT_MODE": TALK.mode,
            "NO_BROWSER": "1",
            "CODEX_REFRESH_TOKEN_URL_OVERRIDE": DEAD_RENEWAL,
            "PATH": f"{node_dir}{os.pathsep}{path_env}",
        },
        tuple(read),
        (),
        hosts=hosts,
        sign_in=CodexSignIn(
            (str(node), str(package / _CODEX / "bin" / "codex.js")),
            sign_in,
            str(settings),
            renewal_env or {},
        ),
        links=links | {"codex/auth.json": sign_in, "codex/config.toml": str(settings)},
        recheck=lambda: _changed(package),
    )


def codex_profile(
    platform: str = sys.platform,
    settings: Path = SETTINGS,
    renewal_env: dict[str, str] | None = None,
) -> Profile:
    def resolve(path_env: str) -> Launch:
        # No run with a real account has succeeded on Linux yet. The tests there call
        # `_resolve`, so that what a launch would be stays held to its promises.
        if platform == "linux":
            raise Unavailable("Codex runs on Linux aren't ready yet")
        return _resolve(path_env, platform, settings, renewal_env)

    return Profile(
        id="codex",
        label="Codex",
        enforces_isolation=True,
        session_meta={},
        resolve=resolve,
        talk=TALK,
    )
