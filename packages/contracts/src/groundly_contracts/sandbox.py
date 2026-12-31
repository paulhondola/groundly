"""Sandbox service DTOs, and the one place that decides whether this platform has a sandbox."""

import contextlib
import os
import sys
from platform import freedesktop_os_release, machine, release
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

_SEATBELT = "/usr/bin/sandbox-exec"
_BWRAP = "/usr/bin/bwrap"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SandboxSupport(_Strict):
    supported: bool
    cause: Annotated[str, Field(max_length=200)] | None
    install_command: str | None = None


class SandboxHealth(_Strict):
    working: list[str]
    support: SandboxSupport


class LaunchRequest(_Strict):
    argv: Annotated[list[str], Field(min_length=1)]
    env: dict[str, str] = Field(
        description="A value may hold `{folder}`; the sandbox fills in the run's folder."
    )
    read: list[str]
    write: list[str]
    deny: list[str]
    hosts: list[str] = Field(default=[], description="Names the run may reach.")
    links: dict[str, str] = Field(
        default={},
        description="Links to make in the run's folder: a name in it, and the opened path it "
        "leads to.",
    )


class Launched(_Strict):
    """`folder` is the working folder; `socket` is the one unix socket the run may connect to,
    a path of its own that need not lie in `folder`."""

    id: str
    folder: str
    socket: str


class Stdin(_Strict):
    data: str


class Output(_Strict):
    """`next` is the offset to ask for next; `exit_code` is set once the process has exited and
    `data` is drained."""

    next: int
    data: str
    exit_code: int | None


def platform_support() -> SandboxSupport:
    """What can be told without starting a program; looked at again on each call."""
    if sys.platform == "linux":
        return _linux_support()
    if sys.platform != "darwin":
        name = {"win32": "Windows"}.get(sys.platform, sys.platform)
        cause = f"agent runs need a sandbox, and Groundly has none for {name} yet"
    elif not os.access(_SEATBELT, os.X_OK):
        cause = f"agent runs need {_SEATBELT}, which this Mac does not have"
    else:
        return SandboxSupport(supported=True, cause=None)
    return SandboxSupport(supported=False, cause=cause)


def _linux_support() -> SandboxSupport:
    command = None
    if machine() not in ("x86_64", "aarch64"):
        cause = "agent runs need an x86-64 or arm64 processor"
    elif "microsoft" in release().lower():
        cause = "agent runs aren't supported on WSL yet"
    elif not os.access(_BWRAP, os.X_OK):
        cause = "agent runs need bubblewrap, which isn't installed"
        with contextlib.suppress(OSError):
            if freedesktop_os_release().get("ID") in ("debian", "ubuntu"):
                command = "sudo apt install bubblewrap"
    else:
        return SandboxSupport(supported=True, cause=None)
    return SandboxSupport(supported=False, cause=cause, install_command=command)
