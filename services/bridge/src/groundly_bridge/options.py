"""A reading: launch the agent confined, open a session and set each model it offers, to learn
its models and their efforts. It is given no token, no tool and no prompt.

What the agent writes is data. An id and a label reach the answer only, cut and checked, and
never a log, a span or a cause."""

import asyncio
import logging
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from typing import Any, TypeVar

import httpx
from acp.exceptions import RequestError
from acp.experimental import v2
from groundly_contracts.acp import (
    AgentOptions,
    AgentUsage,
    ModelOption,
    Option,
    OptionsRequest,
)
from groundly_contracts.sandbox import Launched

from groundly_bridge.profiles import Launch, Profile
from groundly_bridge.session import (
    _CAUSE,
    _MODELS,
    AgentTransport,
    _cancelled,
    _failure,
    _Fault,
    _holds,
    _listed,
    _unasked,
    cause_of,
    delete_sandbox,
    greeting,
    launch_agent,
    select_option,
)
from groundly_bridge.signin import Checks, NotSignedIn
from groundly_bridge.usage import has_limit, pools_of

_log = logging.getLogger(__name__)
_EFFORTS = 20
_GAVE_UP = "the reading was stopped"
_T = TypeVar("_T")


class Unread(Exception):
    """A reading with no list: the status and the sentence to answer with."""

    def __init__(self, status: int, cause: str) -> None:
        super().__init__(cause)
        self.status = status
        self.cause = cause


def _efforts(options) -> list[Option]:
    return _listed(select_option(options, "thought_level"), _EFFORTS)


class _Client:
    """The ACP client of a reading: it allows nothing and listens to nothing."""

    async def session_update(self, session_id: str, update, **kwargs) -> None:
        pass

    async def request_permission(self, session_id: str, title: str, options, **kwargs):
        return _cancelled()

    async def create_elicitation(self, message: str, mode: str, **kwargs):
        return _unasked()


class Reading:
    unread = "the bridge could not read the agent's models"

    def __init__(
        self,
        request: OptionsRequest,
        profile: Profile,
        launch: Launch,
        sandbox: httpx.AsyncClient,
        refuse: Callable[[str], None],
        checks: Checks,
    ) -> None:
        self.request = request
        self.profile = profile
        self.launch = launch
        self.sandbox = sandbox
        self.refuse = refuse  # makes the agent unavailable, with a cause
        self.checks = checks
        self.checked = launch.sign_in is not None
        self._given_up = asyncio.Event()

    def give_up(self) -> None:
        """Nobody waits for the list any more. A launch under way is still awaited and deleted."""
        self._given_up.set()

    async def read(self, turn: asyncio.Lock) -> AgentOptions | AgentUsage | Unread:
        """Returned, never raised: nobody may be left to take an exception, and asyncio would
        log it with the agent's words."""
        try:
            async with self.sandbox, turn:
                return await self._read()
        except Unread as exc:
            return exc
        except NotSignedIn as exc:
            return Unread(503, str(exc))
        except _Fault as exc:
            return Unread(502, str(exc)[:_CAUSE])
        except Exception as exc:  # noqa: BLE001 - every reading ends with an answer
            _log.error("reading failed: %s", type(exc).__name__)
            return Unread(502, self.unread)

    def _check_wanted(self) -> None:
        if self._given_up.is_set():
            raise Unread(502, _GAVE_UP)

    async def _while_wanted(self, work: Coroutine[Any, Any, _T]) -> _T:
        """`work`'s result, or the end of the reading, whichever comes first."""
        task = asyncio.create_task(work)
        given_up = asyncio.create_task(self._given_up.wait())
        try:
            await asyncio.wait([task, given_up], return_when=asyncio.FIRST_COMPLETED)
        finally:
            task.cancel()  # nothing, when it has finished
            given_up.cancel()
            await asyncio.gather(task, given_up, return_exceptions=True)
        if task.cancelled():
            raise Unread(502, _GAVE_UP)
        return task.result()

    async def _read(self) -> AgentOptions | AgentUsage:
        self._check_wanted()
        if self.launch.sign_in:
            # A check that has started goes on, as for a run.
            await self._while_wanted(self.checks.check(self.launch.sign_in, reading=True))
        self._check_wanted()
        # Not cut short: a launch that is under way has to be deleted.
        launched = await launch_agent(self.sandbox, self.launch, self.request.deny)
        try:
            self._check_wanted()
            transport = AgentTransport(self.sandbox, launched.id)
            connection = v2.connect_to_agent(_Client(), transport)
            try:
                return await self._while_wanted(self._ask(connection, launched))
            except (Unread, _Fault):
                raise
            except Exception as exc:  # the SDK's errors have no common base
                talk = self.profile.talk
                cause = cause_of(transport, exc, self.checked, self.refuse, talk)
                raise _Fault(cause) from exc
            finally:
                await connection.close()
        finally:
            await delete_sandbox(self.sandbox, launched)

    async def _ask(self, connection, launched: Launched) -> AgentOptions | AgentUsage:
        await connection.initialize(**greeting(self.profile.talk))
        # The profile's options, so that the agent is isolated as for a run.
        session = await connection.new_session(
            cwd=launched.folder, mcp_servers=[], **self.profile.session_meta
        )
        option = select_option(session.config_options, "model")
        if option is None:
            return AgentOptions(efforts=[], models=[])
        efforts = _efforts(session.config_options)
        offered = _listed(option, _MODELS)
        models: list[ModelOption] = []
        refusals: list[RequestError] = []
        for model in offered:
            try:
                answer = await connection.set_config_option(
                    config_id=option.config_id,
                    session_id=session.session_id,
                    value=model.id,
                    type="id",
                )
            except RequestError as exc:
                # A cause the bridge knows is not about this model: a list cut short would make
                # the page drop a choice that is still offered.
                if self.profile.talk.cause(_failure(exc), self.checked):
                    raise
                refusals.append(exc)
                continue
            if _holds(answer.config_options, "model", model.id):
                found = _efforts(answer.config_options)
                models.append(ModelOption(id=model.id, label=model.label, efforts=found))
        if refusals and len(refusals) == len(offered):
            raise refusals[0]
        return AgentOptions(efforts=efforts, models=models)


class UsageReading(Reading):
    """A reading of the agent's limit: one question, and no model is set. It has `limit` seconds
    from when it gets its turn."""

    unread = "the bridge could not read the agent's limit"

    def __init__(self, *reading, limit: float) -> None:
        super().__init__(*reading)
        self.limit = limit

    async def _read(self) -> AgentOptions | AgentUsage:
        timer = asyncio.get_running_loop().call_later(self.limit, self.give_up)
        try:
            return await super()._read()
        finally:
            timer.cancel()

    async def _ask(self, connection, launched: Launched) -> AgentUsage:
        greeted = await connection.initialize(**greeting(self.profile.talk))
        if not has_limit(greeted):
            return AgentUsage(update_command=self.profile.update_command)
        session = await connection.new_session(
            cwd=launched.folder, mcp_servers=[], **self.profile.session_meta
        )
        answer = await connection.quota_status()
        offered = _listed(select_option(session.config_options, "model"), _MODELS)
        return AgentUsage(pools=pools_of(answer, self.profile.talk, offered, datetime.now(UTC)))
