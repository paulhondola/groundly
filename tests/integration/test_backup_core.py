"""Backing up through Core as it is wired, over the RAG service's own export."""

import asyncio

from groundly_server.modules.jobs.ports import JobStore
from groundly_server.modules.sharing import BackUp, read_list
from mediary import Mediator

from tests.integration.test_practice_http import _course


async def test_core_backs_up_a_real_course(core, tmp_path):
    """The handlers as Core wires them, over the RAG service's own export."""
    app, _ = core
    drive = tmp_path / "backup"
    async with _course(core, tmp_path):
        container = app.state.dishka_container
        async with container() as scope:
            mediator = await scope.get(Mediator)
            report = await mediator.send(BackUp(str(drive), {}))
        (course,) = report.courses
        assert course.state == "job", course
        # Not over HTTP: no route lists a backup yet.
        jobs = await container.get(JobStore)
        async with asyncio.timeout(20):
            while (job := await jobs.get(course.job.id)).state in ("queued", "running"):
                await asyncio.sleep(0.02)
        assert job.state == "succeeded", job.error

        async with container() as scope:
            again = await (await scope.get(Mediator)).send(BackUp(str(drive), {}))
        assert [c.state for c in again.courses] == ["unchanged"]
    listed = read_list((drive / "demo" / "bundle.json").read_bytes())
    assert "index" in listed.parts and listed.topics and listed.questions
