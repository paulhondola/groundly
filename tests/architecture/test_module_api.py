"""A module's package is its public API for hosts: messages, their results, errors and domain
values. Handlers, runners, ports and adapters are reached through their own submodules, which the
import contracts forbid hosts, so a re-export can never smuggle one past them."""

import dataclasses
import importlib
import inspect
from typing import get_origin

import pytest
from mediary.cqrs import Command, Query

MODULES = [
    "subjects",
    "jobs",
    "indexing",
    "retrieval",
    "system",
    "grounding",
    "practice",
    "sharing",
    "runs",
]


def _allowed(module: str, obj: object) -> bool:
    """Messages, plain results, errors and constants from anywhere; functions only from the
    domain."""
    if inspect.isclass(obj):
        if getattr(obj, "_is_protocol", False) or hasattr(obj, "handle"):
            return False
        if issubclass(obj, (Command, Query, BaseException)) or dataclasses.is_dataclass(obj):
            return True
    if not callable(obj) or get_origin(obj) is not None:
        return True  # constants and type aliases
    return getattr(obj, "__module__", "").endswith(f"modules.{module}.domain")


@pytest.mark.parametrize("module", MODULES)
def test_a_module_exports_only_what_a_host_may_use(module):
    pkg = importlib.import_module(f"groundly_server.modules.{module}")
    # Explicit imports can reach a re-export even if it is omitted from __all__.
    public = {
        name
        for name, value in vars(pkg).items()
        if not name.startswith("_") and not inspect.ismodule(value)
    }
    assert public == set(pkg.__all__)
    refused = [n for n in public if not _allowed(module, getattr(pkg, n))]
    assert refused == [], f"{module} re-exports internals: {refused}"


def test_the_check_refuses_handlers_runners_and_ports():
    from groundly_server.modules.jobs.application import JobRunner
    from groundly_server.modules.subjects.application import RemoveSubjectHandler
    from groundly_server.modules.subjects.ports import SubjectStore

    for obj in (RemoveSubjectHandler, JobRunner, SubjectStore):
        assert not _allowed("subjects", obj), obj


def test_internal_commands_are_not_offered_to_hosts():
    from groundly_server.modules import indexing, runs, sharing, system

    assert not hasattr(indexing, "RunIndexJob")
    assert not hasattr(sharing, "RunImportJob")
    assert not hasattr(system, "StopIdleWorker")
    assert not hasattr(runs, "StartRun")
