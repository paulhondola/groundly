"""Strict Pydantic v2 request and response schemas for Groundly's local web API."""

import os
import re
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

from groundly.agents import quiz

_TOKEN = re.compile(r"[A-Za-z0-9-]{8,64}")


def _check_sqlite_id(value: int) -> int:
    if not quiz.is_id(value):
        raise ValueError("id is outside SQLite 64-bit integer range")
    return value


SqliteId = Annotated[int, AfterValidator(_check_sqlite_id)]


class ErrorResponse(BaseModel):
    """Structured JSON error payload returned by Groundly's local web API."""

    error: str
    detail: str | None = None


class SubjectSummary(BaseModel):
    """One subject entry returned by GET /api/subjects."""

    subject: str
    title: str
    has_tree: bool
    can_map: bool | None = None
    error: str | None = None
    topics: int | None = None
    leaves: int | None = None
    leaves_mastered: int | None = None
    last_test_at: str | None = None


class SourceItem(BaseModel):
    """One cited material chunk attached to a topic or answer."""

    chunk_id: int
    material_id: int
    filename: str
    page: int | None
    heading_path: str | None
    text: str
    pdf: bool


class TopicProgress(BaseModel):
    """Mastery and bank counters for a topic node."""

    questions: int
    answered: int
    recent: int
    recent_correct: int
    state: Literal["not_started", "in_progress", "mastered"]
    subtopics: int | None
    subtopics_mastered: int | None


class TopicNode(BaseModel):
    """One node in a subject's topic tree."""

    id: int
    title: str
    summary: str
    sources: list[SourceItem]
    subtopics: list["TopicNode"]
    progress: TopicProgress | None


class TreeResponse(BaseModel):
    """Topic map and mastery payload returned by GET /api/subjects/{subject}/tree."""

    title: str
    tree: list[TopicNode]


class QuestionOption(BaseModel):
    """One answer option shown in a drawn test (never includes correctness)."""

    id: int
    text: str


class DrawnQuestion(BaseModel):
    """One question in a drawn test, stripped of keys and reference answers."""

    id: int
    topic_id: int
    kind: Literal["single", "multiple", "open"]
    stem: str
    code: str | None
    options: list[QuestionOption]


class DrawTestResponse(BaseModel):
    """Drawn test payload returned by GET /api/subjects/{subject}/test."""

    questions: list[DrawnQuestion]


class CheckAnswerRequest(BaseModel):
    """Strict request body for POST /api/subjects/{subject}/questions/{id}/check."""

    model_config = ConfigDict(strict=True)

    selected: list[SqliteId]


class CheckAnswerResponse(BaseModel):
    """One choice answer graded before submit: whether it is right, the key, and the
    question's cited sources. Nothing is recorded."""

    correct: bool
    key: list[int]
    sources: list[SourceItem]


class ExportInfoResponse(BaseModel):
    """What a subject's bundle would hold: its file name and the on-disk bytes of store.db
    and of the materials it ships (the zip itself is compressed, so smaller)."""

    filename: str
    store_bytes: int
    materials_bytes: int


class ActivityHost(BaseModel):
    """One live MCP host: who it is, how it connects, and what the orb shows for it. `done` is
    not a state: the page shows it briefly when `last_done_at` moves on."""

    client: str | None
    transport: Literal["stdio", "http"]
    started_at: str
    last_call_at: str | None
    subject: str | None
    orb: Literal["listening", "reading", "mapping", "writing"]
    last_done_at: str | None


class ActivityIndexing(BaseModel):
    """One `groundly index` run still going."""

    subject: str
    done: int
    total: int
    current_file: str | None
    started_at: str


class ActivityRecent(BaseModel):
    """One recent result: a map built, questions written, answers graded or files indexed."""

    at: str
    subject: str | None
    text: str


class ActivityResponse(BaseModel):
    """What Groundly's processes are doing, read from activity.db by GET /api/activity."""

    hosts: list[ActivityHost]
    indexing: list[ActivityIndexing]
    recent: list[ActivityRecent]


class SubmitAttemptRequest(BaseModel):
    """Strict request body for POST /api/subjects/{subject}/attempts."""

    model_config = ConfigDict(strict=True)

    token: str
    topic_id: SqliteId | None = None
    answers: list[dict[str, Any]]

    @field_validator("token")
    @classmethod
    def _validate_token(cls, value: str) -> str:
        if not _TOKEN.fullmatch(value):
            raise ValueError("token must match [A-Za-z0-9-]{8,64}")
        return value


class SubmittedChoiceAnswer(BaseModel):
    """OpenAPI schema for one submitted single/multiple-choice answer."""

    question_id: SqliteId
    selected: list[SqliteId]


class SubmittedOpenAnswer(BaseModel):
    """OpenAPI schema for one submitted open-ended text answer."""

    question_id: SqliteId
    text: str


class SubmitAttemptOpenAPIBody(BaseModel):
    """OpenAPI-only request body schema for POST /api/subjects/{subject}/attempts."""

    token: str
    topic_id: SqliteId | None = None
    answers: list[SubmittedChoiceAnswer | SubmittedOpenAnswer]


class SubmitAttemptResponse(BaseModel):
    """Created attempt identifier returned by POST /api/subjects/{subject}/attempts."""

    id: int


class AttemptScore(BaseModel):
    """Graded and awaiting answer counts for an attempt."""

    correct: int
    graded: int
    awaiting: int


class AttemptSummary(BaseModel):
    """One past attempt entry returned by GET /api/subjects/{subject}/attempts."""

    id: int
    submitted_at: str
    scope_topic_id: int | None
    scope_title: str | None
    score: AttemptScore
    provisional: bool


class AttemptOption(QuestionOption):
    """One option in a graded attempt result, with key and student selection."""

    correct: bool
    selected: bool


class AttemptAnswer(BaseModel):
    """One graded or awaiting answer in an attempt result."""

    answer_id: int
    question_id: int
    kind: Literal["single", "multiple", "open"]
    state: Literal["correct", "wrong", "awaiting", "unreviewable"]
    removed: bool
    stem: str | None
    code: str | None
    options: list[AttemptOption]
    text: str | None
    reference_answer: str | None
    comment: str | None
    sources: list[SourceItem]


class AttemptTopicSummary(TopicProgress):
    """Topic mastery summary for one topic touched by an attempt."""

    id: int
    title: str


class AttemptResultResponse(BaseModel):
    """Detailed attempt result returned by GET /api/subjects/{subject}/attempts/{id}."""

    id: int
    submitted_at: str
    scope_topic_id: int | None
    score: AttemptScore
    provisional: bool
    answers: list[AttemptAnswer]
    topics: list[AttemptTopicSummary]


class RunErrorDetail(BaseModel):
    """Structured error reason and detail for a failed page run."""

    reason: str
    detail: str


_PROVIDER_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")


def _check_provider_id(value: str) -> str:
    if not _PROVIDER_ID.fullmatch(value):
        raise ValueError("provider id must match ^[a-z0-9][a-z0-9_-]{0,31}$")
    return value


ProviderId = Annotated[
    str,
    Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$", min_length=1, max_length=32),
    AfterValidator(_check_provider_id),
]

PoolId = Annotated[
    str,
    Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$", min_length=1, max_length=32),
]


class RunSelection(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    provider: ProviderId
    model: str | None = None
    effort: str | None = None


class ModelInfo(BaseModel):
    id: str
    label: str
    efforts: list[str]


class UsageWindow(BaseModel):
    """One host subscription quota window (5-hour or weekly)."""

    window: Literal["5h", "weekly"]
    used_percent: int = Field(ge=0, le=100)
    resets_at: str | None = None
    resets_label: str | None = None


class UsagePool(BaseModel):
    """Normalized quota windows for one model pool (default or host-grouped)."""

    id: PoolId
    label: str | None = None
    model_labels: list[str] = Field(default_factory=list)
    five_hour: UsageWindow | None = None
    weekly: UsageWindow | None = None
    exhausted: bool = False
    resets_at: str | None = None
    resets_label: str | None = None


class ProviderUsage(BaseModel):
    """Privacy-safe quota snapshot across one provider's model pools."""

    pools: list[UsagePool]
    exhausted: bool
    resets_at: str | None = None
    resets_label: str | None = None
    checked_at: str


class ProviderInfo(BaseModel):
    id: ProviderId
    label: str
    available: bool
    reason: str | None
    detail: str | None = None
    install_command: str | None = None
    supports_default_model: bool
    models: list[ModelInfo] | None
    default_model: str | None = None
    usage: ProviderUsage | None = None


class HostOutcome(BaseModel):
    """Host lifecycle outcome recorded when a page run attempt settles or fails pre-launch."""

    status: Literal[
        "completed",
        "stopped",
        "timeout",
        "aborted",
        "failed",
        "not_launched",
        "missing_terminal",
    ]
    reason: str | None = None
    detail: str | None = None
    exit_code: int | None = None


class IsolationResult(BaseModel):
    """Per-attempt non-Groundly tool isolation outcome."""

    status: Literal["pending", "clean", "violated", "failed", "not_launched"]
    denied: list[str]
    unasked: list[str]


class SubmitTreeGateWrite(BaseModel):
    """Confirmed topic tree submission recorded during a page run."""

    execution_id: str | None = None
    call_id: str | None = None
    tool: Literal["submit_tree"]
    accepted: bool


class SubmitQuestionsGateWrite(BaseModel):
    """Confirmed question batch submission recorded during a page run."""

    execution_id: str | None = None
    call_id: str | None = None
    tool: Literal["submit_questions"]
    accepted_count: int
    rejected_count: int
    accepted: list[Any]


class ReviewAnswersGateWrite(BaseModel):
    """Confirmed grading verdict submission recorded during a page run."""

    execution_id: str | None = None
    call_id: str | None = None
    tool: Literal["review_answers"]
    recorded_count: int
    recorded: list[Any]


GateWrite = Annotated[
    SubmitTreeGateWrite | SubmitQuestionsGateWrite | ReviewAnswersGateWrite,
    Field(discriminator="tool"),
]


class RunSnapshot(BaseModel):
    """In-memory state snapshot of the current or most recent headless page run."""

    id: int
    attempt_id: str
    kind: Literal["write", "grade", "map"]
    subject: str
    topic_id: int | None
    selection: RunSelection
    map_written: bool = False
    status: Literal["queued", "running", "done", "failed", "stopped"]
    phase: Literal["starting", "thinking", "reading", "writing"] | None
    active_tool: str | None
    thought: str
    thought_channel: Literal["thinking", "text"] | None
    steps: list[str]
    summary: str | None
    error: RunErrorDetail | None
    host_outcome: HostOutcome | None
    isolation_result: IsolationResult
    gate_writes: list[GateWrite]
    started_at: str


class RunsInfoResponse(BaseModel):
    """Host availability, run state, queue and recent outcomes returned by GET /api/runs."""

    available: bool
    providers: list[ProviderInfo]
    reason: str | None
    target: int
    run: RunSnapshot | None
    queue: list[RunSnapshot]
    recent: list[RunSnapshot]


class EmptyRequest(BaseModel):
    """JSON object for page actions with no request fields."""

    model_config = ConfigDict(strict=True)


def _default_run_selection() -> RunSelection | None:
    from groundly.web.run_providers import default_selection

    return default_selection()


class StartRunRequest(BaseModel):
    """Strict request body for POST /api/subjects/{subject}/runs."""

    model_config = ConfigDict(strict=True, extra="forbid")

    kind: Literal["write", "grade", "map"]
    topic_id: SqliteId | None = None
    selection: RunSelection | None = Field(default_factory=_default_run_selection)

    @field_validator("selection", mode="before")
    @classmethod
    def _reject_null_selection(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("selection must not be null")
        return value

    @model_validator(mode="after")
    def _validate_scope(self) -> "StartRunRequest":
        if self.kind == "write" and self.topic_id is None:
            raise ValueError('topic_id is required when kind is "write"')
        if self.kind != "write" and self.topic_id is not None:
            raise ValueError("topic_id is only valid for writing questions")
        return self


class StopRunRequest(BaseModel):
    """Strict request body for stopping the displayed run."""

    model_config = ConfigDict(strict=True, extra="forbid")

    id: SqliteId
    started_at: str


class StopRunResponse(BaseModel):
    """Run state returned by POST /api/runs/stop."""

    run: RunSnapshot | None


class RemoveQueuedRequest(BaseModel):
    """Strict request body for POST /api/runs/queue/remove."""

    model_config = ConfigDict(strict=True, extra="forbid")

    id: SqliteId


class RemoveQueuedResponse(BaseModel):
    """Runs still waiting after a removal."""

    queue: list[RunSnapshot]


class AuthStatusResponse(BaseModel):
    """Socket access mode, pairing state, and paired device count returned by GET /api/auth."""

    access: Literal["loopback", "tailscale"]
    paired: bool
    tailscale_enabled: bool
    paired_devices: int


class PairDeviceRequest(BaseModel):
    """Strict request body for POST /api/pair."""

    model_config = ConfigDict(strict=True, extra="forbid")

    token: str = Field(min_length=16, max_length=128)


class PairDeviceResponse(BaseModel):
    """Confirmation returned by POST /api/pair once the session cookie is set."""

    paired: Literal[True]


class PairedDevice(BaseModel):
    """One active paired Tailscale device session."""

    id: int
    label: str
    peer_ip: str
    last_seen_at: int


class RemoteInfoResponse(BaseModel):
    """Loopback-only Tailscale runtime state, QR matrix, and paired devices."""

    active: bool
    pairing_url: str | None
    qr_matrix: list[list[bool]] | None
    devices: list[PairedDevice]


class RevokeDeviceResponse(BaseModel):
    """Outcome returned by POST /api/remote/devices/{id}/revoke."""

    revoked: bool


class RevokeAllResponse(BaseModel):
    """Revoked device count returned by POST /api/remote/revoke-all."""

    revoked: int


class BackupLast(BaseModel):
    """The outcome of the last backup on this computer, from any process."""

    finished_at: str | None
    ok: bool | None
    error: str | None
    blocked_machine: str | None


class BackupInfoResponse(BaseModel):
    """Backup settings and state returned by GET /api/backup."""

    dir: str | None
    auto: bool
    suggested_dir: str | None
    courses: int
    running: bool
    error: str | None  # why this page's last backup could not start, when no run recorded it
    last: BackupLast | None


class BackupSettingsRequest(BaseModel):
    """Strict request body for POST /api/backup/settings."""

    model_config = ConfigDict(strict=True, extra="forbid")

    dir: str | None = Field(max_length=4096)
    auto: bool


class RunBackupRequest(BaseModel):
    """Strict request body for POST /api/backup/run."""

    model_config = ConfigDict(strict=True, extra="forbid")

    replace_foreign: bool = False


class StartedResponse(BaseModel):
    """A background backup or restore job has started."""

    started: Literal[True]


class ForeignBackupErrorResponse(ErrorResponse):
    """A refusal; for `foreign_backup`, the other machine's backup the folder holds."""

    machine: str | None = None
    courses: int | None = None
    created_at: str | None = None


def _absolute(path: str) -> str:
    if not os.path.isabs(path):
        raise ValueError("a backup path must be absolute")
    return path


class RestoreInspectRequest(BaseModel):
    """Strict request body for POST /api/restore/inspect: one folder or every zip part."""

    model_config = ConfigDict(strict=True, extra="forbid")

    paths: list[Annotated[str, Field(max_length=4096), AfterValidator(_absolute)]] = Field(
        min_length=1, max_length=20
    )


class CoursePreview(BaseModel):
    """One course a restore would bring."""

    name: str
    status: Literal["new", "exists"]
    bytes: int
    tests: int | None
    pin_matches: bool


class RestoreInspectResponse(BaseModel):
    """What a backup holds, returned by POST /api/restore/inspect."""

    machine: str
    created_at: str
    courses: list[CoursePreview]
    problems: list[str]


class StartRestoreRequest(BaseModel):
    """Strict request body for POST /api/restore."""

    model_config = ConfigDict(strict=True, extra="forbid")

    courses: list[str]
    replace: list[str] = []
    restore_config: bool = False


class RestoreStatusResponse(BaseModel):
    """The page's restore job, returned by GET /api/restore."""

    running: bool
    current: str | None
    restored: list[str]
    skipped: dict[str, str]
    failed: dict[str, str]
    error: str | None  # why the restore as a whole could not run
