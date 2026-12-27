"""ACP bridge DTOs: neutral of ACP's own types, so Core validates every event against these."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Flow = Literal["map", "write", "grade"]
ToolState = Literal["started", "finished", "failed"]
ViolationCode = Literal["foreign_tool", "outside_scope"]


# An id or a label as an agent writes it: data, kept short.
_Name = Annotated[str, Field(min_length=1, max_length=100)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Provider(_Strict):
    id: str
    label: str
    available: bool
    cause: Annotated[str, Field(max_length=200)] | None
    install_command: str | None
    install: str | None = None  # never leaves Core


class Providers(_Strict):
    providers: list[Provider]


class Address(_Strict):
    url: str
    token: str


class Option(_Strict):
    id: _Name
    label: _Name


_Efforts = Annotated[list[Option], Field(max_length=20)]


class ModelOption(Option):
    efforts: _Efforts


class AgentOptions(_Strict):
    """`efforts` are those of the agent's default model."""

    efforts: _Efforts
    models: Annotated[list[ModelOption], Field(max_length=50)]


class OptionsRequest(_Strict):
    sandbox: Address
    deny: list[str]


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
    model: Option | None = None  # None leaves the agent's default, as for the effort
    effort: _Name | None = None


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
