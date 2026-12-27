"""The run, bridge and sandbox transport models, and the packaged skills."""

import sys

import pytest
from groundly_contracts import sandbox
from groundly_contracts.acp import AgentOptions, BridgeEvent, BridgeRunRequest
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


def test_another_platform_has_no_sandbox_and_names_the_cause(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    support = platform_support()
    assert not support.supported
    assert support.cause == "agent runs need a sandbox, and Groundly has none for Windows yet"


NO_BWRAP = "agent runs need bubblewrap, which isn't installed"
APT = "sudo apt install bubblewrap"


@pytest.fixture
def linux(monkeypatch, tmp_path):
    """A Linux computer as the quick check reads it; `bwrap` is there unless removed."""
    bwrap = tmp_path / "bwrap"

    def found(machine="x86_64", release="6.8.0-generic", os_release=None, installed=True):
        def read():
            if os_release is None:
                raise OSError("no os-release file")
            return os_release

        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(sandbox, "machine", lambda: machine)
        monkeypatch.setattr(sandbox, "release", lambda: release)
        monkeypatch.setattr(sandbox, "freedesktop_os_release", read)
        monkeypatch.setattr(sandbox, "_BWRAP", str(bwrap))
        if installed:
            bwrap.touch(mode=0o755)
        else:
            bwrap.unlink(missing_ok=True)
        support = platform_support()
        return support.supported, support.cause, support.install_command

    return found


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_linux_with_bubblewrap_passes_the_quick_check(linux, machine):
    assert linux(machine=machine) == (True, None, None)


def test_another_processor_is_named(linux):
    cause = "agent runs need an x86-64 or arm64 processor"
    assert linux(machine="riscv64") == (False, cause, None)


@pytest.mark.parametrize("release", ["5.15.167.4-microsoft-standard-WSL2", "4.4.0-19041-Microsoft"])
@pytest.mark.parametrize("installed", [True, False])
def test_wsl_is_refused(linux, release, installed):
    found = linux(release=release, os_release={"ID": "ubuntu"}, installed=installed)
    assert found == (False, "agent runs aren't supported on WSL yet", None)


@pytest.mark.parametrize(
    ("os_release", "command"),
    [
        ({"ID": "ubuntu"}, APT),
        ({"ID": "debian"}, APT),
        ({"ID": "linuxmint", "ID_LIKE": "ubuntu debian"}, None),
        ({"ID": "fedora"}, None),
        (None, None),
    ],
)
def test_missing_bubblewrap_names_its_command(linux, os_release, command):
    assert linux(os_release=os_release, installed=False) == (False, NO_BWRAP, command)


def test_the_quick_check_looks_again_each_time(linux):
    assert linux(installed=False) == (False, NO_BWRAP, None)
    assert linux(installed=True) == (True, None, None)


def test_a_launch_without_hosts_reaches_none():
    assert LaunchRequest.model_validate(LAUNCH).hosts == []


def test_a_run_request_needs_a_known_flow():
    RunRequest.model_validate({"flow": "write", "topic_id": 1})
    for body in ({"flow": "remap"}, {"flow": "write", "topic_id": 0}):
        with pytest.raises(ValidationError):
            RunRequest.model_validate(body)


def test_an_agents_options_are_bounded():
    def option(text="x" * 100):
        return {"id": text, "label": text}

    def model(efforts=20):
        return {**option(), "efforts": [option()] * efforts}

    def options(efforts=20, models=50, **bad):
        return {"efforts": [option()] * efforts, "models": [{**model(), **bad}] * models}

    AgentOptions.model_validate(options())
    for body in (
        options(efforts=21),
        options(models=51),
        {**options(), "models": [model(efforts=21)]},
        *(options(**{field: text}) for field in ("id", "label") for text in ("", "x" * 101)),
    ):
        with pytest.raises(ValidationError):
            AgentOptions.model_validate(body)


@pytest.mark.parametrize("name", SKILL_NAMES)
def test_every_packaged_skill_is_readable(name):
    text = skill_text(name)
    assert text.startswith("---")
    assert f"name: {name}\n" in text.split("---")[1]
