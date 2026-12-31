"""Run tokens and the scope check, through a real mediator."""

import asyncio
from dataclasses import dataclass

import pytest
from groundly_contracts.api import (
    AcceptedQuestion,
    QuestionRejection,
    QuestionResult,
    ReviewsRecorded,
    TreeResult,
)
from groundly_contracts.ids import CourseId
from groundly_server.infra.mediation import build_mediator
from groundly_server.modules.grounding import (
    GetTopic,
    GetTopics,
    RemoveQuestions,
    SubmitQuestions,
    SubmitTree,
)
from groundly_server.modules.jobs import CancelJob
from groundly_server.modules.practice import GetAnswersToReview, GetProgress, ReviewAnswers
from groundly_server.modules.retrieval import (
    GetHeadings,
    GetPage,
    InvalidCitation,
    Search,
    parse_citation_uri,
)
from groundly_server.modules.runs import (
    TOOLS,
    GetRunScope,
    OutsideRunScope,
    RunScope,
    RunTokenRefused,
    run_token,
)
from groundly_server.modules.runs.application import (
    GetRunScopeHandler,
    RunScopeBehavior,
    RunTokens,
)
from groundly_server.modules.subjects import ListSubjects, Outline
from mediary import notification
from mediary.cqrs import Command, command

FLOWS = ("map", "write", "grade")


def _page(subject):
    return GetPage(f"groundly://{subject}/course/a.pdf#page=1")


# What each tool of `hosts/mcp.py` dispatches.
DISPATCHES = {
    "search": [lambda s: Search(s, "q")],
    "outline": [Outline, GetTopics, lambda s: GetHeadings(s, "course")],
    "get_page": [_page],
    "submit_tree": [lambda s: SubmitTree(s, ())],
    "topic": [lambda s: GetTopic(s, 1)],
    "progress": [GetProgress],
    "submit_questions": [lambda s: SubmitQuestions(s, 1, ())],
    "answers_to_review": [GetAnswersToReview],
    "review_answers": [lambda s: ReviewAnswers(s, ())],
    "list_subjects": [lambda s: ListSubjects()],
    "remove_questions": [lambda s: RemoveQuestions(s, (CourseId(1, "abcd"),))],
}
# Every flow against every tool it lacks.
OUTSIDE = [(f, t) for f in FLOWS for t in DISPATCHES if t not in TOOLS[f]]
INSIDE = [(f, t) for f in FLOWS for t in TOOLS[f]]
MESSAGE_TYPES = [type(make("demo")) for makes in DISPATCHES.values() for make in makes]


@command
@dataclass(frozen=True)
class Nested(Command[str]):
    pass


@notification
@dataclass(frozen=True)
class Happened:
    pass


class Core:
    """A mediator whose handlers record what reached them."""

    def __init__(self):
        self.tokens = RunTokens()
        self.seen = []
        self.result = None
        self.during = None

        async def handle(message: object) -> object:
            self.seen.append(message)
            if self.during is not None:
                await self.during()
            if isinstance(self.result, Exception):
                raise self.result
            if isinstance(message, GetPage):
                parse_citation_uri(message.uri)
            return "done" if self.result is None else self.result

        def register(m):
            for kind in [*MESSAGE_TYPES, CancelJob, Nested]:
                m.register(kind, handle)
            m.register(GetRunScope, GetRunScopeHandler(self.tokens).handle)

        mediator = build_mediator(register)
        # Registered as a class, as the composition root does: that is what keeps the
        # behavior's own `kinds`, which an instance would lose.
        mediator.use(RunScopeBehavior)
        self.mediator = mediator.with_resolver(self)

    def resolve(self, cls):
        return cls(self.tokens)

    def issue(self, flow="map", subject="demo", job_id=1):
        return self.tokens.issue(RunScope(job_id, subject, flow))

    async def send(self, message, token):
        reset = run_token.set(token)
        try:
            return await self.mediator.send(message)
        finally:
            assert run_token.get() == token
            run_token.reset(reset)


def test_a_token_resolves_until_it_is_revoked():
    tokens = RunTokens()
    token = tokens.issue(RunScope(1, "demo", "map"))
    assert len(token) == 43 and token != tokens.issue(RunScope(2, "demo", "map"))
    assert tokens.resolve(token) == RunScope(1, "demo", "map")
    assert tokens.tools(token) == TOOLS["map"]
    tokens.revoke(token)
    with pytest.raises(RunTokenRefused, match="this run has ended"):
        tokens.resolve(token)
    assert tokens.writes(token) == {"maps": 0, "questions": 0, "rejected": 0, "reviews": 0}
    tokens.forget(token)
    assert tokens.so_far(1) is None


async def test_an_unknown_token_is_refused():
    core = Core()
    with pytest.raises(RunTokenRefused):
        await core.send(Search("demo", "q"), "nothing-issued")
    token = core.issue()
    core.tokens.revoke(token)
    with pytest.raises(RunTokenRefused):
        await core.send(Search("demo", "q"), token)
    assert core.seen == [] and not core.tokens.violated(token).is_set()


@pytest.mark.parametrize(("flow", "tool"), INSIDE)
async def test_a_message_of_the_flow_for_the_subject_passes(flow, tool):
    core = Core()
    token = core.issue(flow)
    for make in DISPATCHES[tool]:
        core.result = ReviewsRecorded(ids=[], remaining=0) if tool == "review_answers" else None
        if tool == "submit_tree":
            core.result = TreeResult(accepted=False, rejections=[], topics=None)
        if tool == "submit_questions":
            core.result = QuestionResult(accepted=[], rejected=[])
        await core.send(make("demo"), token)
    assert len(core.seen) == len(DISPATCHES[tool])
    assert not core.tokens.violated(token).is_set()


async def _assert_violation(core, token, message):
    with pytest.raises(OutsideRunScope, match="this run may not do that"):
        await core.send(message, token)
    assert core.seen == []
    assert core.tokens.violated(token).is_set()
    assert core.tokens.isolation(token) == "outside_scope"
    with pytest.raises(RunTokenRefused):
        core.tokens.resolve(token)


@pytest.mark.parametrize(("flow", "tool"), INSIDE)
async def test_another_subject_is_a_violation(flow, tool):
    for make in DISPATCHES[tool]:
        core = Core()
        await _assert_violation(core, core.issue(flow), make("other"))


@pytest.mark.parametrize(("flow", "tool"), OUTSIDE)
async def test_a_tool_outside_the_flow_is_a_violation(flow, tool):
    for make in DISPATCHES[tool]:
        core = Core()
        await _assert_violation(core, core.issue(flow), make("demo"))


@pytest.mark.parametrize("flow", FLOWS)
async def test_a_message_no_tool_sends_is_a_violation(flow):
    core = Core()
    await _assert_violation(core, core.issue(flow), CancelJob(1))


async def test_get_page_is_scoped_by_its_citation():
    core = Core()
    token = core.issue("grade")
    assert await core.send(_page("demo"), token) == "done"
    core.seen.clear()
    await _assert_violation(core, token, _page("demo-2"))


async def test_a_malformed_citation_is_an_error_and_not_a_violation():
    core = Core()
    token = core.issue("grade")
    with pytest.raises(InvalidCitation):
        await core.send(GetPage("groundly://demo"), token)
    assert core.tokens.resolve(token) and not core.tokens.violated(token).is_set()


async def test_get_run_scope_gives_the_tokens_scope_through_the_behavior():
    core = Core()
    token = core.issue("write")
    assert await core.send(GetRunScope(), token) == RunScope(1, "demo", "write")
    assert await core.send(GetRunScope(), None) is None
    core.tokens.revoke(token)
    with pytest.raises(RunTokenRefused):
        await core.send(GetRunScope(), token)


async def test_without_a_token_nothing_is_checked():
    core = Core()
    core.issue("grade")
    await core.send(RemoveQuestions("other", (1,)), None)
    await core.send(CancelJob(1), None)
    assert len(core.seen) == 2


async def test_what_a_checked_message_sends_or_schedules_carries_no_token():
    core = Core()
    token = core.issue("grade")
    later: asyncio.Future = asyncio.get_running_loop().create_future()

    async def scheduled():
        later.set_result(await core.mediator.send(CancelJob(2)))

    async def during():
        core.during = None
        assert run_token.get() is None
        await core.mediator.send(SubmitTree("other", ()))
        asyncio.get_running_loop().call_later(0, lambda: asyncio.ensure_future(scheduled()))

    core.during = during
    await core.send(GetAnswersToReview("demo"), token)
    assert await asyncio.wait_for(later, 1) == "done"
    assert not core.tokens.violated(token).is_set()


async def test_gate_writes_are_counted_from_results():
    core = Core()
    token = core.issue("map")
    core.result = TreeResult(accepted=True, rejections=[], topics=[])
    await core.send(SubmitTree("demo", ()), token)
    core.result = TreeResult(accepted=False, rejections=[], topics=None)
    await core.send(SubmitTree("demo", ()), token)
    assert core.tokens.writes(token)["maps"] == 1

    token = core.issue("write", job_id=2)
    core.result = QuestionResult(
        accepted=[AcceptedQuestion(index=i, id=str(i + 1)) for i in range(3)],
        rejected=[
            QuestionRejection(index=i, reason="duplicate_question", detail="d") for i in (3, 4)
        ],
    )
    await core.send(SubmitQuestions("demo", 1, ()), token)
    assert core.tokens.writes(token) == {"maps": 0, "questions": 3, "rejected": 2, "reviews": 0}
    assert core.tokens.so_far(2) == (core.tokens.writes(token), "held")

    # A call refused as a whole names no question, so none was rejected.
    core.result = QuestionResult(
        accepted=[],
        rejected=[QuestionRejection(index=None, reason="too_large", detail="d")],
    )
    token = core.issue("write", job_id=4)
    await core.send(SubmitQuestions("demo", 1, ()), token)
    assert core.tokens.writes(token)["rejected"] == 0

    token = core.issue("grade", job_id=3)
    core.result = ReviewsRecorded(ids=["1", "2", "3", "4"], remaining=0)
    await core.send(ReviewAnswers("demo", ()), token)
    core.tokens.revoke(token)
    assert core.tokens.writes(token)["reviews"] == 4


async def test_a_failed_gate_call_counts_nothing():
    core = Core()
    token = core.issue("write")
    core.result = ValueError("the gate broke")
    with pytest.raises(ValueError):
        await core.send(SubmitQuestions("demo", 1, ()), token)
    assert not any(core.tokens.writes(token).values())
    await asyncio.wait_for(core.tokens.settled(token), 1)


async def test_settled_waits_for_a_message_in_flight_and_its_count():
    core = Core()
    token = core.issue("grade")
    entered, release = asyncio.Event(), asyncio.Event()

    async def during():
        entered.set()
        await release.wait()

    core.during = during
    core.result = ReviewsRecorded(ids=["1"], remaining=0)
    call = asyncio.create_task(core.send(ReviewAnswers("demo", ()), token))
    await entered.wait()
    core.tokens.revoke(token)
    settled = asyncio.create_task(core.tokens.settled(token))
    await asyncio.sleep(0.01)
    assert not settled.done()
    release.set()
    await settled
    assert core.tokens.writes(token)["reviews"] == 1
    await call


async def test_a_notification_is_never_checked():
    core = Core()
    token = core.issue()

    async def heard(event: Happened) -> None:
        core.seen.append(event)

    core.mediator.register(Happened, heard)
    run_token.set(token)
    await core.mediator.publish(Happened())
    assert core.seen == [Happened()] and not core.tokens.violated(token).is_set()


async def test_the_token_is_in_no_error_message():
    core = Core()
    token = core.issue("grade")
    with pytest.raises(OutsideRunScope) as outside:
        await core.send(CancelJob(1), token)
    with pytest.raises(RunTokenRefused) as refused:
        await core.send(CancelJob(1), token)
    assert token not in f"{outside.value!r} {refused.value!r}"
