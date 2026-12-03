"""Codex discovery and the app-server JSON-RPC client, against a scripted fake."""

import json
import os
import subprocess
import time

import pytest

from groundly.web import codex_app, run_providers, shell_path
from groundly.web.codex_app import AppServer, AppServerError

HIDDEN = {
    "id": "old",
    "displayName": "Old",
    "hidden": True,
    "isDefault": False,
    "supportedReasoningEfforts": [],
}


def _spawn(path):
    return subprocess.Popen(
        [path, *codex_app.APP_SERVER_ARGS],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )


def test_codex_is_offered_with_its_catalog(fake_codex, fake_claude):
    fake_codex.models([HIDDEN, fake_codex._config["models"][0]])
    providers, reason = run_providers.discover_providers()
    assert reason is None
    assert [p.id for p in providers] == ["claude", "codex"]
    codex = providers[1]
    assert [(m.id, m.efforts) for m in codex.models] == [("gpt-6.2-sol", ["low", "high"])]
    assert codex.default_model == "gpt-6.2-sol"


@pytest.fixture
def codex_only(monkeypatch):
    monkeypatch.setattr(run_providers, "AGENTS", run_providers.AGENTS[1:])


def test_codex_older_than_the_minimum_is_not_offered(fake_codex, codex_only):
    fake_codex.version("codex-cli 0.171.9")
    assert run_providers.discover_providers() == ([], "incompatible_host")


def test_codex_alone_makes_runs_available(fake_codex, codex_only):
    providers, reason = run_providers.discover_providers()
    assert ([p.id for p in providers], reason) == (["codex"], None)


def test_codex_catalog_failure_offers_defaults_only(fake_codex, codex_only):
    fake_codex._set(model_list_error=True)
    (provider,), _ = run_providers.discover_providers()
    assert (provider.id, provider.models) == ("codex", None)


def test_incompatible_agent_does_not_retry_the_login_shell(fake_codex, codex_only, monkeypatch):
    fake_codex.version("codex-cli 0.1.0")
    reads = []
    monkeypatch.setattr(shell_path, "login_shell_path", lambda timeout=3.0: reads.append(1) or "")
    run_providers.discover_providers()
    assert len(reads) == 1  # the first read only; a retry would make it 2


@pytest.mark.parametrize(
    "models",
    [
        [{"id": "m", "displayName": "M", "supportedReasoningEfforts": []}],  # no "hidden"
        [{"id": 7, "displayName": "M", "hidden": False, "supportedReasoningEfforts": []}],
        [{"id": "m", "displayName": "M", "hidden": False, "supportedReasoningEfforts": ["low"]}],
        ["not a dict"],
    ],
)
def test_malformed_catalog_leaves_claude_offered(fake_codex, fake_claude, models):
    fake_codex.models(models)
    providers, reason = run_providers.discover_providers()
    assert reason is None
    assert [(p.id, p.models is None) for p in providers if p.id == "codex"] == [("codex", True)]
    assert "claude" in [p.id for p in providers]


def test_app_server_answers_server_requests_and_skips_junk(fake_codex):
    fake_codex._set(
        preamble=[
            "not json",
            "x" * 1_100_000,
            json.dumps({"id": 99, "method": "ask", "params": {}}),
        ]
    )
    asked = []
    proc = _spawn(str(fake_codex.config_file.parent / "codexbin" / "codex"))
    AppServer(proc, lambda msg: asked.append(msg) or {"ok": True}, lambda msg: None)
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not any(
            c.get("id") == 99 for c in fake_codex.calls()
        ):
            time.sleep(0.02)
    finally:
        proc.kill()
    assert [m["method"] for m in asked] == ["ask"]
    assert {"id": 99, "result": {"ok": True}} in fake_codex.calls()


def test_app_server_request_times_out(fake_codex):
    fake_codex._set(silent=True)
    proc = _spawn(str(fake_codex.config_file.parent / "codexbin" / "codex"))
    server = AppServer(proc, lambda msg: {}, lambda msg: None)
    try:
        start = time.monotonic()
        with pytest.raises(AppServerError):
            server.request("model/list", {}, timeout=0.3)
        assert time.monotonic() - start < 3
    finally:
        proc.kill()


def test_model_catalog_launches_with_the_disabled_features(fake_codex):
    codex_app.model_catalog(
        str(fake_codex.config_file.parent / "codexbin" / "codex"), dict(os.environ)
    )
    (launch,) = fake_codex.launches()
    assert launch["launch"][1:] == list(codex_app.APP_SERVER_ARGS)
    assert codex_app.APP_SERVER_ARGS[:3] == ("app-server", "--disable", "apps")
