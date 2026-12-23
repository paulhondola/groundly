"""ACP bridge DTOs: neutral of ACP's own types, so Core validates every event against these."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Flow = Literal["map", "write", "grade"]
ToolState = Literal["started", "finished", "failed"]
ViolationCode = Literal["foreign_tool", "outside_scope"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Provider(_Strict):
    id: str
    label: str
    available: bool
    cause: Annotated[str, Field(max_length=200)] | None
    install_command: str | None


class Providers(_Strict):
    providers: list[Provider]


class Address(_Strict):
    url: str
    token: str


class BridgeRunRequest(_Strict):
    """`core` is Core's /mcp URL and the run token; `sandbox` is the Sandbox service."""

    run_id: int
    agent: str
    skill: Literal["groundly-map", "groundly-questions", "groundly-grade"]
    prompt: Annotated[str, Field(max_length=2000)]
    tools: list[str]
    core: Address
    sandbox: Address
    deny: list[str]


class BridgeEvent(_Strict):
    seq: int
    type: Literal["started", "tool", "violation", "ended"]
    tool: str | None = None
    state: ToolState | None = None
    code: ViolationCode | None = None
    outcome: Literal["completed", "stopped", "failed", "violated"] | None = None
    cause: Annotated[str, Field(max_length=200)] | None = None
    summary: Annotated[str, Field(max_length=2000)] | None = None


class BridgeEvents(_Strict):
    events: list[BridgeEvent]


class BridgeHealth(_Strict):
    working: list[str]
