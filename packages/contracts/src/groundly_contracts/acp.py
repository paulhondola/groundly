"""ACP bridge DTOs: neutral of ACP's own types, so Core validates every event against these."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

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
    """The body of a reading, of an agent's options and of its limit."""

    sandbox: Address
    deny: list[str]


# The ISO 8601 length of a limit's window: days, weeks, months, hours or minutes.
WINDOW_PATTERN = r"^P(\d{1,4}[DWM]|T\d{1,4}[HM])$"


class Meter(_Strict):
    """`used` is the share of the limit, from 0 to 100."""

    label: _Name
    used: Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)] | None
    window: Annotated[str, Field(pattern=WINDOW_PATTERN)] | None
    resets_at: AwareDatetime | None


class Pool(_Strict):
    """`models` are the IDs of the offered models it covers: None is a pool that isn't for one
    model, an empty list is one that matched none. `own_allowance` says that those models use it
    in place of the general pool, not beside it."""

    label: _Name
    paid: bool
    models: Annotated[list[_Name], Field(max_length=50)] | None
    own_allowance: bool = False
    state: Literal["available", "exhausted", "unknown"]
    meters: Annotated[list[Meter], Field(max_length=10)]


class AgentUsage(_Strict):
    """The limit can't be read when no unpaid pool is exhausted and no unpaid meter has a share.
    `update_command` is there only for an adapter that is too old."""

    pools: Annotated[list[Pool], Field(max_length=20)] = []
    update_command: str | None = None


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
