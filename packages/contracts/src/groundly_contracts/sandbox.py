"""Sandbox service DTOs, and the one place that decides whether this platform has a sandbox."""

import os
import sys
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

_SEATBELT = "/usr/bin/sandbox-exec"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SandboxSupport(_Strict):
    supported: bool
    cause: Annotated[str, Field(max_length=200)] | None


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


class Launched(_Strict):
    """`folder` is the run's folder and working directory; `socket` (folder + "/mcp.sock") is
    the one unix socket the run may connect to."""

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
    if sys.platform != "darwin":
        name = {"linux": "Linux", "win32": "Windows"}.get(sys.platform, sys.platform)
        cause = f"agent runs need a sandbox, and Groundly has none for {name} yet"
    elif not os.access(_SEATBELT, os.X_OK):
        cause = f"agent runs need {_SEATBELT}, which this Mac does not have"
    else:
        return SandboxSupport(supported=True, cause=None)
    return SandboxSupport(supported=False, cause=cause)
