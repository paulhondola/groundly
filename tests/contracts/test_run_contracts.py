"""The run, bridge and sandbox transport models, and the packaged skills."""

import sys

import pytest
from groundly_contracts.acp import BridgeEvent, BridgeRunRequest
from groundly_contracts.api import RunRequest
from groundly_contracts.sandbox import LaunchRequest, platform_support
from groundly_contracts.skills import SKILL_NAMES, skill_text
from pydantic import ValidationError

LAUNCH = {"argv": ["a"], "env": {}, "read": [], "write": [], "deny": []}
ADDRESS = {"url": "http://127.0.0.1:1", "token": "t"}
RUN = {
    "run_id": 1,
    "agent": "claude",
    "skill": "groundly-map",
    "prompt": "p",
    "tools": ["search"],
    "core": ADDRESS,
    "sandbox": ADDRESS,
    "deny": [],
}
EVENT = {"seq": 1, "type": "started"}


@pytest.mark.parametrize(
    ("model", "body"), [(LaunchRequest, LAUNCH), (BridgeRunRequest, RUN), (BridgeEvent, EVENT)]
)
def test_the_transport_models_refuse_unknown_fields(model, body):
    model.model_validate(body)
    with pytest.raises(ValidationError):
        model.model_validate({**body, "extra": 1})


def test_a_summary_longer_than_2000_characters_is_refused():
    BridgeEvent.model_validate({**EVENT, "summary": "x" * 2000})
    with pytest.raises(ValidationError):
        BridgeEvent.model_validate({**EVENT, "summary": "x" * 2001})


def test_a_cause_longer_than_200_characters_is_refused():
    BridgeEvent.model_validate({**EVENT, "cause": "x" * 200})
    with pytest.raises(ValidationError):
        BridgeEvent.model_validate({**EVENT, "cause": "x" * 201})


@pytest.mark.parametrize(("platform", "name"), [("linux", "Linux"), ("win32", "Windows")])
def test_another_platform_has_no_sandbox_and_names_the_cause(monkeypatch, platform, name):
    monkeypatch.setattr(sys, "platform", platform)
    support = platform_support()
    assert not support.supported
    assert support.cause == f"agent runs need a sandbox, and Groundly has none for {name} yet"


def test_a_run_request_needs_a_known_flow():
    RunRequest.model_validate({"flow": "write", "topic_id": 1})
    for body in ({"flow": "remap"}, {"flow": "write", "topic_id": 0}):
        with pytest.raises(ValidationError):
            RunRequest.model_validate(body)


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_every_packaged_skill_is_readable(name):
    text = skill_text(name)
    assert text.startswith("---")
    assert f"name: {name}\n" in text.split("---")[1]
