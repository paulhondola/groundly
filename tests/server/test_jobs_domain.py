from typing import get_args

import pytest
from groundly_contracts import api
from groundly_server.modules.jobs.domain import (
    FINISHED,
    InvalidTransition,
    Job,
    JobState,
    merge_sources,
)


def test_the_public_job_states_mirror_the_domain():
    assert get_args(api.JobState) == get_args(JobState)


def test_the_lifecycle_records_what_happened():
    job = Job("index", "os", None)
    job.start("t1")
    assert job.request_cancel("t2") is True and job.state == "cancelling"
    job.finish("t3", stopped_on_cancel=False, unavailable_sources=[])
    assert job.state == "succeeded"  # cancel lost the race


def test_a_cancel_that_stopped_the_work_ends_cancelled():
    job = Job("index", "os", None)
    job.start("t1")
    job.request_cancel("t2")
    job.finish("t3", stopped_on_cancel=True, unavailable_sources=[])
    assert job.state == "cancelled" and job.finished_at == "t3"


def test_a_queued_cancel_never_reaches_the_service():
    job = Job("index", "os", None)
    assert job.request_cancel("t") is False and job.state == "cancelled"


def test_fail_and_interrupt_record_their_cause():
    failed = Job("index", "os", None)
    failed.start("t1")
    failed.fail("t2", "boom")
    assert (failed.state, failed.error) == ("failed", "boom")
    for state in ("queued", "running", "cancelling"):
        job = Job("index", "os", None, state=state)
        job.interrupt("t", "server stopped")
        assert (job.state, job.reason) == ("interrupted", "server stopped")


@pytest.mark.parametrize("state", sorted(FINISHED))
def test_finished_jobs_never_change(state):
    job = Job("index", "os", None, state=state)
    assert job.request_cancel("t") is False and job.state == state
    for action in (
        lambda: job.start("t"),
        lambda: job.finish("t", stopped_on_cancel=False, unavailable_sources=[]),
        lambda: job.fail("t", "e"),
        lambda: job.interrupt("t", "r"),
    ):
        with pytest.raises(InvalidTransition):
            action()
    assert job.state == state


def test_merge_sources():
    assert merge_sources(["b"], ["a", "b"]) == ["a", "b"]
    assert merge_sources(["a"], None) is None and merge_sources(None, ["a"]) is None
