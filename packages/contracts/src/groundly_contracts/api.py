"""Core's public HTTP DTOs: what the CLI, the page and the relay exchange with Core."""

from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    field_validator,
    model_validator,
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IndexBody(_Strict):
    """With a path, link that folder (if new) and index it; without, re-index every source.
    With `copy`, the folder is copied into the subject instead of linked. `index` names the
    index to build; without it, the subject's own."""

    # A field named `copy` would shadow BaseModel.copy, so it travels under that alias only.
    model_config = ConfigDict(extra="forbid", validate_by_name=True)

    path: str | None = None
    name: str | None = None
    # A factory puts no default in the schema, so the generated types keep `copy` optional.
    as_copy: bool = Field(default_factory=bool, alias="copy")
    index: str | None = None


CacheWarning = Literal[
    "cache_read_failed",
    "cache_corrupt",
    "cache_write_failed",
    "cache_unsafe_path",
    "prune_failed",
]


class CacheStats(_Strict):
    hits: int = Field(default=0, ge=0, strict=True)
    misses: int = Field(default=0, ge=0, strict=True)
    corrupt: int = Field(default=0, ge=0, strict=True)
    write_failures: int = Field(default=0, ge=0, strict=True)


class FileOutcome(_Strict):
    source: str
    relative_path: str
    status: Literal["indexed", "failed", "skipped", "unchanged", "missing", "returned", "ignored"]
    pages: int | None
    chunks: int
    error: str | None
    cache: CacheStats = Field(default_factory=CacheStats)
    cache_warnings: list[CacheWarning] = Field(default_factory=list)


class IndexResult(_Strict):
    subject: str
    linked: str | None
    files: list[FileOutcome]
    unavailable_sources: list[str]


# Mirrors Core's job states; contracts never import Core.
JobState = Literal[
    "queued", "running", "succeeded", "failed", "interrupted", "cancelling", "cancelled"
]


RunFlow = Literal["map", "write", "grade"]
Isolation = Literal["held", "foreign_tool", "outside_scope"]


# A model's or an effort's id, as the agent's list has it.
_ChoiceId = Annotated[str, Field(min_length=1, max_length=100)]


class RunRequest(_Strict):
    flow: RunFlow
    topic_id: Annotated[int, Field(ge=1)] | None = None
    agent: Annotated[str, Field(pattern=r"^[a-z0-9-]{1,40}$")] = "claude"
    model: _ChoiceId | None = None  # None leaves the agent's default, as for the effort
    effort: _ChoiceId | None = None


class GateWrites(_Strict):
    maps: int = 0
    questions: int = 0
    rejected: int = 0
    reviews: int = 0


class RunStep(_Strict):
    tool: str
    state: Literal["started", "finished", "failed"]


class RunInfo(_Strict):
    """`gate_writes` holds a working run's counts so far in the job list and detail, and its
    final counts once it ends. `isolation` is None until the run ends. Both are None for a run a
    crashed Core left."""

    flow: RunFlow
    topic_id: int | None
    agent: str
    model: str | None = None  # None is the agent's default, as for the effort
    model_label: str | None = None
    effort: str | None = None
    gate_writes: GateWrites | None
    isolation: Isolation | None


class RunDetail(RunInfo):
    steps: list[RunStep]
    summary: str | None


class AgentInfo(_Strict):
    id: str
    label: str
    available: bool
    cause: str | None
    install_command: str | None


class AgentList(_Strict):
    agents: list[AgentInfo]


class FileCounts(_Strict):
    read: int
    failed: int


class JobProgress(_Strict):
    """Bytes done and in all."""

    done: int
    total: int


class JobInfo(_Strict):
    """`sources` None means every source of the subject. `linked` names the source the index
    request created, on that request's answer only."""

    id: int
    kind: Literal["index", "import", "run", "backup"]
    subject: str
    sources: list[str] | None
    state: JobState
    created_at: str
    started_at: str | None
    finished_at: str | None
    retry_of: int | None
    error: str | None
    reason: str | None
    unavailable_sources: list[str] | None = Field(
        default=None,
        description="The sources whose folder the run could not reach, as it found them; "
        "None until the job finishes.",
    )
    linked: str | None = None
    index: str | None = None  # the index an index job works on; None for an import or a run
    run: RunInfo | None = None
    files: FileCounts | None = None  # index jobs, in the list and the detail
    progress: JobProgress | None = Field(
        default=None,
        description="How far a working import is with its files; null while that isn't known "
        "and once the job has ended.",
    )


class JobDetail(JobInfo):
    """The job with its per-file outcomes in the order recorded."""

    items: list[FileOutcome]
    cache: CacheStats = Field(default_factory=CacheStats)
    cache_warnings: list[CacheWarning] = Field(default_factory=list)
    run: RunDetail | None = None  # pyrefly: ignore [bad-override-mutable-attribute]


class JobList(_Strict):
    """Newest first."""

    jobs: list[JobInfo]


class JobEvent(_Strict):
    id: int
    kind: Literal["index", "import", "run"]
    subject: str
    state: JobState


class RunEvent(_Strict):
    id: int
    tool: str | None = None
    state: Literal["started", "finished", "failed"] | None = None
    summary: str | None = None


class SearchHit(_Strict):
    uri: str
    handle: str = Field(description="Names this passage; `submit_questions` cites it.")
    source: str
    relative_path: str
    page: int | None
    heading_path: str | None
    text: str
    score: float
    available: bool


class FusedPlace(_Strict):
    """A passage's total and 1-based place in one fusion method's whole list."""

    score: float = Field(allow_inf_nan=False)
    rank: int = Field(ge=1)


class SearchSettings(_Strict):
    """What a single search used."""

    profile: str
    channels: list[str]
    depth: int
    fusion: str
    rerank_pool: int | None = Field(
        description="How many fused passages go to the reranker, fewer when the search finds "
        "fewer; null without reranking."
    )


class HitExplain(_Strict):
    """Per-hit ranking breakdown: 1-based channel ranks, the fused score and rank, what every
    other fusion method gives the passage, and the rerank score."""

    channels: dict[str, int | None]
    fused_score: float
    fused_rank: int = Field(ge=1)
    other_methods: dict[str, FusedPlace]
    rerank_score: float | None = None


class SearchResult(_Strict):
    subject: str
    query: str
    hits: list[SearchHit]
    explain: list[HitExplain] | None = None
    waiting: int = Field(description="Files whose text is not in this result yet.")
    failed: int = Field(description="Files whose text could not be read.")
    settings: SearchSettings


class CourseHits(_Strict):
    """What the MCP tool `search` returns."""

    hits: list[SearchHit]
    waiting: int = Field(description="Files whose text is not in `hits` yet.")
    failed: int = Field(description="Files whose text could not be read.")


class PageChunk(_Strict):
    uri: str
    handle: str = Field(description="Names this passage; `submit_questions` cites it.")
    page: int | None
    heading_path: str | None
    text: str
    available: bool


class PageResult(_Strict):
    uri: str
    chunks: list[PageChunk]


class CoreStatus(_Strict):
    memory_mb: int | None


# How a stopped service got there: put to sleep, or gone without being asked.
Ended = Literal["asleep", "failed"]


class RagStatus(_Strict):
    state: Literal["stopped", "starting", "running", "not_answering"]
    cause: Annotated[str, Field(max_length=200)] | None
    memory_mb: int | None
    children_mb: int | None
    models: list[str]
    ended: Ended | None = None


class ServiceStatus(_Strict):
    state: Literal["stopped", "starting", "running", "not_answering"]
    cause: Annotated[str, Field(max_length=200)] | None
    memory_mb: int | None
    children_mb: int | None
    ended: Ended | None = None


class JobCounts(_Strict):
    running: int
    queued: int


class Status(_Strict):
    version: str
    core: CoreStatus
    rag: RagStatus
    jobs: JobCounts
    bridge: ServiceStatus
    sandbox: ServiceStatus


class Unloaded(_Strict):
    stopped: bool


class ModelInfo(_Strict):
    name: str
    revision: str
    state: Literal["installed", "missing", "downloading", "optional"]
    size: int
    downloaded: int
    total: int


class ModelList(_Strict):
    models: list[ModelInfo]
    disk: int


class InstallModelsBody(_Strict):
    """Without a name, every model Groundly needs; with one, that engine's optional model."""

    name: str | None = None  # any text: the service answers one it doesn't offer in words


class Uninstalled(_Strict):
    freed: int


class SourceInfo(_Strict):
    name: str
    available: bool
    mode: Literal["linked", "copied"] = "linked"


class SubjectInfo(_Strict):
    name: str
    title: str | None
    materials: int
    sources: list[SourceInfo]
    indexed: bool
    mapped: bool
    created_at: str  # from the manifest: tells a course from an earlier one of the same name
    waiting: int = Field(description="Files not indexed yet: search leaves their text out.")
    failed: int = Field(description="Files whose text could not be read.")


class BrokenSubject(_Strict):
    """A subject that cannot be read. `error` names a known fault, and says only that the data
    can't be read for any other."""

    name: str
    error: str


class SubjectList(_Strict):
    subjects: list[SubjectInfo]
    broken: list[BrokenSubject]


class IndexInfo(_Strict):
    name: str
    title: str
    active: bool
    searchable: int
    waiting: int
    failed: int


class IndexList(_Strict):
    """A course's indexes; empty for a course without one."""

    items: list[IndexInfo]


class TitleBody(_Strict):
    """A subject's title is a label shown beside its name, never accepted in its place."""

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Empty(_Strict):
    """The JSON body of a write route that takes no parameters."""


class Removed(_Strict):
    subject: str


class ExportPart(_Strict):
    name: str
    size: int | None  # the course files' bytes; null for a part that isn't prepared yet
    count: int


class ExportInfo(_Strict):
    file_name: str
    subject: str
    parts: list[ExportPart]
    sentence: str
    waiting: int  # files the bundle lacks
    failed: int


class ExportBody(_Strict):
    parts: str | None = None


class PreparedExport(_Strict):
    id: str  # good for one download
    file_name: str
    size: int
    marked: int  # citations the bundle carries as changed
    unread: int  # citations of files the index failed to read


class ImportInfoBody(_Strict):
    path: str
    name: str | None = None


class ImportBody(_Strict):
    path: str
    name: str | None = None
    replace: bool = False


class ImportInfo(_Strict):
    subject: str
    title: str | None
    target: str
    parts: list[str]
    files: int
    passages: int
    topics: int
    questions: int
    written_at: str
    groundly_version: str
    exists: bool
    existing_questions: int


class OutlineNode(_Strict):
    name: str
    kind: Literal["source", "folder", "file"]
    available: bool
    pages: int | None = None
    status: str | None = None
    children: list["OutlineNode"] = []


class FailedFile(_Strict):
    source: str
    path: str
    error: str | None


class SubjectOutline(_Strict):
    subject: str
    title: str | None
    sources: list[OutlineNode]
    failed: list[FailedFile] = []


class PageHeading(_Strict):
    page: int | None
    heading_path: str


class FileHeadings(_Strict):
    """One file's page headings. `path` is written as in the outline: source, then file."""

    path: str
    headings: list[PageHeading]


class HeadingList(_Strict):
    """`omitted` names the files whose headings did not fit in this reply, to be asked for next.
    `not_indexed` names files whose text can't be read yet. `truncated`: some names did not fit."""

    files: list[FileHeadings]
    omitted: list[str]
    not_indexed: list[str]
    truncated: bool


class CourseOutline(_Strict):
    """What the MCP `outline` tool returns. Without a path: `sources` and the map in `topics`;
    with one: only `headings` and the files `omitted` from them."""

    subject: str
    title: str | None
    sources: list[OutlineNode] | None
    topics: list["TopicSummary"] | None
    headings: list[FileHeadings] | None
    omitted: list[str]
    not_indexed: list[str] = Field(
        description="Files at or under `path` that the index has no text for: indexing failed, "
        "was skipped or hasn't finished. Empty without a path."
    )
    truncated: bool = Field(
        description="Some file names in `omitted` or `not_indexed` did not fit: ask for one "
        "folder at a time."
    )


class CacheUsage(_Strict):
    subject: str
    entries: int = Field(ge=0, strict=True)
    bytes: int = Field(ge=0, strict=True)


class CacheListing(_Strict):
    items: list[CacheUsage]


class CacheClearResult(_Strict):
    cleared: list[CacheUsage]
    failures: dict[str, str]


class CacheClearBody(_Strict):
    """Clear one subject's extraction cache, or explicitly every subject's."""

    subject: str | None = None
    all_subjects: bool = False

    @model_validator(mode="after")
    def _require_one_target(self) -> Self:
        if (self.subject is not None) == self.all_subjects:
            raise ValueError("pass either subject or all_subjects=True, never both")
        return self


# Mirrors Core's evidence states and topic gate reasons; contracts never import Core.
EvidenceState = Literal["current", "changed", "removed"]
RejectionReason = Literal[
    "empty_tree",
    "too_large",
    "invalid_text",
    "too_deep",
    "unknown_topic_id",
    "duplicate_topic_id",
    "below_relevance_cutoff",
    "topic_has_questions",
    "index_incomplete",
    "map_already_exists",
]


class TopicSource(_Strict):
    """A stored passage behind a topic. `page` follows it into the file's present revision only
    while `state` is current; `uri` is set only then, and only while the file's last indexing
    succeeded."""

    uri: str | None
    source: str
    relative_path: str
    page: int | None
    heading_path: str | None
    text: str
    state: EvidenceState
    available: bool


QuestionKind = Literal["single", "multiple", "open"]


class DrawnOption(_Strict):
    position: int
    text: str


class DrawnQuestion(_Strict):
    """A question as a test shows it: no key and no reference answer."""

    id: int
    topic_id: int
    kind: QuestionKind
    stem: str
    code: str | None
    options: list[DrawnOption]


class DrawnTest(_Strict):
    """`bank` is the marker to send back with a check or a submit; null while the subject has no
    question bank."""

    bank: str | None
    questions: list[DrawnQuestion]


class CheckBody(_Strict):
    bank: str
    selected: list[StrictInt]


class CheckResult(_Strict):
    correct: bool
    key: list[int]
    sources: list[TopicSource]


class AnswerInput(_Strict):
    question_id: StrictInt
    selected: list[StrictInt] | None = None
    text: str | None = None


class AttemptBody(_Strict):
    token: str
    bank: str
    topic_id: StrictInt | None = None
    answers: list[AnswerInput]


class AttemptCreated(_Strict):
    id: int


AnswerState = Literal["correct", "wrong", "awaiting", "unreviewable"]
MasteryState = Literal["not_started", "in_progress", "mastered"]


class TopicProgress(_Strict):
    """`recent` is how many of the last 10 graded answers exist. A big topic reads its
    subtopics' answers and counts their questions."""

    id: int
    title: str
    question_count: int
    changed_question_count: int
    graded: int
    recent: int
    recent_correct: int
    state: MasteryState
    subtopics_mastered: int | None
    subtopics: list["TopicProgress"]


class StudyNext(_Strict):
    """A topic without subtopics; `last_practised_at` is null for one never practised."""

    id: int
    title: str
    last_practised_at: str | None


class SubjectProgress(_Strict):
    subject: str
    awaiting_review: int
    topics: list[TopicProgress]
    study_next: StudyNext | None = None


class Standing(_Strict):
    """One course's mastery at a glance. `topics` counts topics without subtopics, 0 without a
    map; `bank` is the marker a drawn test carries, null before the course has a bank."""

    subject: str
    topics: int
    mastered: int
    awaiting_review: int
    bank: str | None


class Standings(_Strict):
    subjects: list[Standing]
    broken: list[BrokenSubject]


class Score(_Strict):
    correct: int
    graded: int
    awaiting: int


class AttemptSummary(_Strict):
    """`scope_title` is null for the whole course and for a topic that has gone; `scope_topic_id`
    tells them apart. A score is provisional while `score.awaiting` is above 0."""

    id: int
    submitted_at: str
    scope_topic_id: int | None
    scope_title: str | None
    score: Score


class AttemptList(_Strict):
    attempts: list[AttemptSummary]


class ResultOption(_Strict):
    position: int
    text: str
    correct: bool


class AnswerResult(_Strict):
    """A removed question keeps its outcome and the student's own answer, and loses its text."""

    answer_id: int
    question_id: int
    topic_id: int
    kind: QuestionKind
    state: AnswerState
    removed: bool
    stem: str | None
    code: str | None
    options: list[ResultOption]
    selected: list[int] | None
    text: str | None
    reference_answer: str | None
    comment: str | None
    sources: list[TopicSource]


class AttemptResult(AttemptSummary):
    drawn: int
    answers: list[AnswerResult]
    topics: list[TopicProgress]


class AwaitingAnswer(_Strict):
    answer_id: str
    question_id: str
    stem: str
    reference_answer: str
    answer: str
    sources: list[TopicSource]


class AnswersToReview(_Strict):
    subject: str
    answers: list[AwaitingAnswer]
    remaining: int


class ReviewInput(BaseModel):
    """A verdict as an agent sends it. Unknown fields are ignored."""

    answer_id: str
    correct: StrictBool
    comment: str = Field(max_length=1000)


class ReviewsRecorded(_Strict):
    ids: list[str]
    remaining: int


class TopicNode(_Strict):
    id: int
    title: str
    summary: str
    source_changed: bool
    question_count: int
    changed_question_count: int
    sources: list[TopicSource]
    subtopics: list["TopicNode"]


class SubjectTree(_Strict):
    subject: str
    topics: list[TopicNode]


class TopicSummary(_Strict):
    id: str
    title: str
    summary: str
    source_count: int
    source_changed: bool
    question_count: int
    changed_question_count: int
    subtopics: list["TopicSummary"]


class TopicPassage(TopicSource):
    """`handle` is what `submit_questions` cites, or None when no passage of the index is
    known to hold this text now."""

    handle: str | None


class TopicRef(_Strict):
    id: str
    title: str


class SubtopicRef(TopicRef):
    question_count: int
    changed_question_count: int


class TopicQuestion(_Strict):
    """What a topic lists of a stored question: never its options, code or answer."""

    id: str
    kind: Literal["single", "multiple", "open"]
    stem: str
    source_changed: bool


class TopicDetail(_Strict):
    subject: str
    id: str
    title: str
    summary: str
    source_changed: bool
    parent: TopicRef | None
    subtopics: list[SubtopicRef]
    sources: list[TopicPassage]
    questions: list[TopicQuestion]


class NearestPassage(_Strict):
    uri: str
    page: int | None
    heading_path: str | None


class TreeRejection(_Strict):
    """`path` holds the titles leading to the rejected topic."""

    path: list[str]
    reason: RejectionReason
    detail: str
    score: float | None
    nearest: NearestPassage | None


class TreeResult(_Strict):
    """`topics` is the stored map, or None when the tree was rejected and nothing was stored."""

    accepted: bool
    rejections: list[TreeRejection]
    topics: list[TopicSummary] | None


# Mirrors the question gate's reasons in Core's domain.
QuestionReason = Literal[
    "unknown_topic_id",
    "not_a_leaf_topic",
    "no_questions",
    "too_large",
    "code_questions_unsupported",
    "unknown_kind",
    "invalid_text",
    "wrong_answer_key",
    "duplicate_option",
    "wrong_citation_count",
    "duplicate_question",
    "bank_full",
    "index_incomplete",
    "unknown_passage",
    "sources_outdated",
    "not_answerable_from_sources",
]


class AcceptedQuestion(_Strict):
    """`index` is the question's 0-based position in the call."""

    index: int
    id: str


class QuestionRejection(_Strict):
    """`index` is None for a fault of the whole call."""

    index: int | None
    reason: QuestionReason
    detail: str


class QuestionResult(_Strict):
    """Both lists are in call order."""

    accepted: list[AcceptedQuestion]
    rejected: list[QuestionRejection]


class QuestionsRemoved(_Strict):
    ids: list[str]


class TopicInput(BaseModel):
    """A topic as an agent sends it. Unknown fields are ignored, so a topic can be sent back as
    `outline` gave it."""

    title: str
    summary: str
    id: str | None = None
    subtopics: list["TopicInput"] = []


class OptionInput(BaseModel):
    """An option as an agent sends it. Unknown fields are ignored; an empty text is the gate's
    to refuse, so one bad option fails its question and not the call."""

    text: str = ""
    correct: StrictBool


class QuestionInput(BaseModel):
    """A question as an agent sends it. Every field has a default so that a missing one is
    refused as that question's fault, and unknown fields are ignored."""

    kind: str = ""
    stem: str = ""
    code: str | None = None
    options: list[OptionInput] = []
    reference_answer: str | None = None
    handles: list[str] = []


class AgentSeen(_Strict):
    """An agent by the name it gave itself; `name` None stands for every call without one."""

    name: str | None
    last_call: str


class AgentCall(_Strict):
    """One tool call. `tool` None is a tool Groundly doesn't have; `error` is the kind of a
    failed call's error, never its message."""

    id: str
    started_at: str
    ms: float
    agent: str | None
    tool: str | None
    subject: str | None
    count: int | None
    rejected: int | None
    error: str | None


class Activity(_Strict):
    """The agents and the newest calls, the latest first."""

    agents: list[AgentSeen]
    calls: list[AgentCall]


class TimeStep(_Strict):
    """Equal steps under one step, as one row. `ms` is how long at least one of them was
    running."""

    name: str
    service: str
    count: int
    failed: int
    ms: float
    steps: list["TimeStep"]


class TimeTree(_Strict):
    """Where the time of a call or a job went; None when no times are kept."""

    trace: TimeStep | None


class BackupBody(_Strict):
    """`confirmed`: course -> digest of the list in the folder that may be overwritten."""

    folder: str
    confirmed: dict[str, str] = Field(default_factory=dict)


class OtherCopy(_Strict):
    """The list another copy of a course wrote. Null where it can't be read."""

    digest: str
    written_at: str | None
    questions: int | None
    tests: int | None


class FileReason(_Strict):
    """A file that a backup lacks, and why; null where indexing recorded no reason."""

    file: str
    reason: str | None


class BackupCourse(_Strict):
    subject: str
    state: Literal["job", "unchanged", "busy", "other", "failed"]
    job: JobInfo | None
    cause: str | None
    other: OtherCopy | None
    missing: list[FileReason]
    key_files: list[str]  # key and credentials files, left out
    skipped: list[FileReason]  # what indexing skips, left out
    unread: list[str]  # sources without any row, whose files the backup lacks


class BackupReply(_Strict):
    courses: list[BackupCourse]
    left: list[str]  # folders of the backup with a list and no course here


class RestoreInfoBody(_Strict):
    folder: str


class RestorableCourse(_Strict):
    """A course in a backup, or why it can't be restored."""

    subject: str
    cause: str | None
    digest: str | None
    written_at: str | None
    size: int  # the bytes of the course files that are in the backup
    files: int
    questions: int
    tests: int
    missing: list[FileReason]
    exists: bool
    existing_questions: int | None  # null when the course here can't be read
    existing_tests: int | None


class RestoreInfo(_Strict):
    courses: list[RestorableCourse]


class RestoreChoice(_Strict):
    """A course to restore: the digest of the list that was shown, and the yes to replace."""

    subject: str
    digest: str
    replace: bool = False


class RestoreBody(_Strict):
    folder: str
    courses: list[RestoreChoice] = Field(min_length=1)

    @field_validator("courses")
    @classmethod
    def _each_once(cls, courses: list[RestoreChoice]) -> list[RestoreChoice]:
        if len({c.subject for c in courses}) != len(courses):
            raise ValueError("name each course once")
        return courses


class CourseRestore(_Strict):
    subject: str
    job: JobInfo | None
    cause: str | None


class RestoreReply(_Strict):
    courses: list[CourseRestore]
