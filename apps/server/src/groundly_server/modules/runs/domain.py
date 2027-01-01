"""The page's chores: what each may use, the prompt it starts from, and why one is refused.

A prompt is a fixed template filled with a validated subject name and a topic id; course text
reaches the agent only through tools."""

from dataclasses import dataclass

from groundly_contracts.acp import Flow

TOOLS: dict[Flow, tuple[str, ...]] = {
    "map": ("outline", "search", "get_page", "submit_tree"),
    "write": ("topic", "progress", "search", "get_page", "submit_questions"),
    "grade": ("answers_to_review", "review_answers", "get_page"),
}
SKILLS: dict[Flow, str] = {
    "map": "groundly-map",
    "write": "groundly-questions",
    "grade": "groundly-grade",
}
TARGET_QUESTIONS = 10
AGENT = "claude"

_PAGE_RUN = "This is a page run. "
_ENDING = (
    " Finish with at most three plain sentences for the student: what was stored or graded,"
    " and what was rejected. Do not tell them to run any command, and do not call any"
    " question, answer key or verdict verified."
)
# A run has only its flow's tools, so each prompt waives what its skill checks beyond them.
_SCOPED = (
    " Skip the skill's connection, subject and map checks. Use only the supplied tools, and use"
    " `progress` where the skill or a tool says `outline`."
)
_LEAVE_OUT = (
    " If `submit_questions` refuses a question with `index_incomplete`, call `topic` again,"
    " submit it once more with the handles it gives, and leave it out if it is refused again,"
    " submit the rest, and tell the student what is missing."
)
_WRITE_LEAF = (
    'Follow the groundly-questions skill for subject "{subject}", topic id {topic_id}:'
    " bring that topic to {target} usable questions. Usable questions are `question_count`"
    " minus `changed_question_count`." + _SCOPED + _LEAVE_OUT
)
_WRITE_BIG = (
    'Follow the groundly-questions skill for subject "{subject}": for each subtopic of topic id'
    " {topic_id} that has fewer than {target} usable questions (see `progress`), bring it to"
    " {target} usable questions. Usable questions are `question_count` minus"
    " `changed_question_count`." + _SCOPED + _LEAVE_OUT
)
_GRADE = (
    'Follow the groundly-grade skill for subject "{subject}": review every written answer'
    " awaiting review. Get them with `answers_to_review`, record your verdicts with"
    " `review_answers`, and repeat until `answers_to_review` returns no answers. Skip the"
    " skill's connection and subject checks. Use only the supplied tools."
)
_MAP = (
    'Create the first topic map for subject "{subject}" using the packaged groundly-map skill. '
    'Start directly with outline for "{subject}". Skip the interactive connection and '
    "subject checks, indexing, subagents, and remapping. Use only the supplied tools. "
    "Files may still be waiting to be indexed, and this run can't index them. If submit_tree "
    "refuses topics with `index_incomplete`, leave those topics out, submit the rest, and tell "
    "the student which topics are missing. If no topic is left, stop and say so. "
    "If outline shows a map or submit_tree returns map_already_exists, stop."
)


@dataclass(frozen=True)
class RunTopic:
    """What a write run asks about a topic."""

    id: str  # as the run's tools take it, for the prompt
    big: bool  # it has subtopics
    # The usable questions of each topic a run would write on: its subtopics, else itself.
    usable: tuple[int, ...]


def check_room(topic: RunTopic) -> None:
    """Refuse a write run that has nothing to do."""
    if all(count >= TARGET_QUESTIONS for count in topic.usable):
        scope = "every subtopic of this topic" if topic.big else "this topic"
        raise NotEligible(f"{scope} already has {TARGET_QUESTIONS} or more usable questions")


@dataclass(frozen=True)
class RunScope:
    """What one run token may reach."""

    job_id: int
    subject: str
    flow: Flow


def prompt(flow: Flow, subject: str, topic_id: str | None, big: bool) -> str:
    """The flow's fixed prompt. `subject` is a validated subject name; `big` is a topic with
    subtopics."""
    if flow == "map":
        template = _MAP
    elif flow == "grade":
        template = _GRADE
    else:
        template = _WRITE_BIG if big else _WRITE_LEAF
    body = template.format(subject=subject, topic_id=topic_id, target=TARGET_QUESTIONS)
    return _PAGE_RUN + body + _ENDING


class NotEligible(RuntimeError):
    """The subject isn't in a state for this chore; the message is the cause."""


class InvalidRunRequest(ValueError):
    pass


class NoAgent(RuntimeError):
    def __init__(self, cause: str, install_command: str | None = None) -> None:
        super().__init__(cause)
        self.install_command = install_command


class ChoiceNotOffered(ValueError):
    """The student's agent, model or effort isn't one Groundly offers."""

    code = "choice_not_offered"


class LimitReached(RuntimeError):
    """The agent's limit refuses the run; the message is the sentence."""

    code = "limit_reached"


class OptionsUnread(RuntimeError):
    """An agent's models could not be read; the message is the cause."""


class UnknownRunTopic(LookupError):
    def __init__(self, subject: str, topic_id: int) -> None:
        super().__init__(f"topic {topic_id} is not in {subject}'s map")


class RunTokenRefused(PermissionError):
    def __init__(self) -> None:
        super().__init__("this run has ended")


class OutsideRunScope(PermissionError):
    def __init__(self) -> None:
        super().__init__("this run may not do that")
