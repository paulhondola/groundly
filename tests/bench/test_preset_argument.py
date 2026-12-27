import json
import os
import sqlite3
import subprocess
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from groundly_rag.presets import PRESETS

from bench import question_gate, topic_gate
from bench.retrieval import run as retrieval

SETTINGS = {p.name: asdict(p.built_with) for p in PRESETS}
MODULES = [topic_gate, question_gate, retrieval]


class Stopped(Exception):
    """Ends a run after the part under test."""


@pytest.fixture
def groundly(monkeypatch, tmp_path):
    """A Groundly that writes the index its command asks for and records every command."""
    fake = SimpleNamespace(commands=[], records=SETTINGS.get, models=None)

    def run(command, *, env=None, check=False, **_):
        fake.commands.append((command, env))
        home = Path(env["GROUNDLY_HOME"])
        if command[1] == "start":
            fake.models = (home / "models" / "weights").is_file()
        if command[1] == "index":
            preset = command[command.index("--index") + 1]
            folder = home / "subjects" / command[2] / "representations" / preset
            folder.mkdir(parents=True)
            manifest = {"id": preset}
            if (recorded := fake.records(preset)) is not None:
                manifest["built_with"] = recorded
            (folder / "manifest.json").write_text(json.dumps(manifest))
            connection = sqlite3.connect(folder / "index.db")
            connection.execute("CREATE TABLE chunks (id INTEGER)")
            connection.close()
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", run)
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "weights").write_text("w")
    monkeypatch.setattr(retrieval, "MODEL_CACHE", cache)

    def started():
        port = int(os.environ["GROUNDLY_PORT"])
        return SimpleNamespace(url="http://unused", port=port, pid=1)

    for module in MODULES:
        monkeypatch.setattr(module, "read_start", started)
        monkeypatch.setattr(module, "_stop_server", lambda *_: None, raising=False)
        monkeypatch.setattr(module, "Client", MagicMock())
    for module in (topic_gate, question_gate):
        monkeypatch.setattr(module, "_start_and_prepare", lambda *_: 1)

    for name in topic_gate.COURSES:
        (tmp_path / f"{name}-materials").mkdir()
    for module in (topic_gate, question_gate):
        monkeypatch.setattr(module, "REFERENCE", tmp_path)
    return fake


def _gate_out(module, monkeypatch, preset: str) -> dict:
    """What a gate has written down when its first check starts."""

    async def stop(*_):
        raise Stopped

    monkeypatch.setattr(module, "_submit" if module is topic_gate else "_course", stop)
    out: dict = {}
    maps = ({name: [] for name in topic_gate.COURSES},) if module is topic_gate else ()
    with pytest.raises(Stopped):
        module._measure("groundly", *maps, out, preset)
    return out


def _retrieval_result(monkeypatch, tmp_path, preset: str) -> dict:
    monkeypatch.setattr(retrieval, "validate_corpus", lambda _: "digest")
    monkeypatch.setattr(retrieval, "_groundly_executable", lambda: "groundly")
    monkeypatch.setattr(retrieval, "_collect_job_counts", lambda _: {})
    monkeypatch.setattr(retrieval, "_hardware_info", dict)  # it runs `uname`
    monkeypatch.setattr(retrieval, "RESULTS_DIR", tmp_path / "results")
    sampler = MagicMock()
    sampler.stop.return_value = (0.0, 0.0)
    sampler.diagnostics.return_value = {"complete_peak_footprint_mb": None}
    sampler.process_tree.return_value = {}
    monkeypatch.setattr(retrieval, "MemorySampler", lambda *_: sampler)
    path = retrieval.run_bench(
        label="x", queries_path=retrieval.DEFAULT_QUERIES, corpus=tmp_path, preset=preset
    )
    assert path.name.endswith(f"-{preset}-x.json")
    return json.loads(path.read_text())


def _index_commands(groundly) -> list[tuple[list[str], dict]]:
    return [(c, env) for c, env in groundly.commands if c[1] == "index"]


@pytest.mark.parametrize(
    ("argv", "preset"), [([], "default"), (["--preset", "fixed"], "fixed")], ids=["none", "fixed"]
)
@pytest.mark.parametrize("module", MODULES)
def test_the_parsed_preset_reaches_the_run(module, argv, preset, monkeypatch):
    seen = []

    def stop(*args, **kwargs):
        seen.append(kwargs.get("preset", args[0] if args else None))
        raise Stopped

    name = "run_bench" if module is retrieval else "run"
    monkeypatch.setattr(module, name, stop)
    with pytest.raises(Stopped):
        module.main(["--label", "x", *argv] if module is retrieval else argv)
    assert seen == [preset]


@pytest.mark.parametrize("module", MODULES)
def test_an_unknown_preset_is_refused_before_anything_starts(module, groundly):
    label = ["--label", "x"] if module is retrieval else []
    with pytest.raises(SystemExit):
        module.main([*label, "--preset", "nope"])
    assert not groundly.commands


def test_the_long_suite_refuses_another_preset(groundly):
    with pytest.raises(SystemExit):
        retrieval.main(["--label", "x", "--phase-5a", "--preset", "fixed"])
    assert not groundly.commands


@pytest.mark.parametrize("module", [topic_gate, question_gate])
def test_a_gate_builds_and_records_the_preset(module, groundly, monkeypatch):
    out = _gate_out(module, monkeypatch, "fixed")
    assert [c[:3] + c[4:] for c, _ in _index_commands(groundly)] == [
        ["groundly", "index", name, "--index", "fixed"] for name in topic_gate.COURSES
    ]
    assert all(env["GROUNDLY_RAG_ALL_PRESETS"] == "1" for _, env in _index_commands(groundly))
    assert (out["preset"], out["built_with"]) == ("fixed", SETTINGS["fixed"])
    assert set(out["index_bytes"]) == set(topic_gate.COURSES)
    assert all(size > 0 for size in out["index_bytes"].values())


def test_the_retrieval_run_builds_and_records_the_preset(groundly, monkeypatch, tmp_path):
    result = _retrieval_result(monkeypatch, tmp_path, "fixed")
    ((command, env),) = _index_commands(groundly)
    assert command[:3] == ["groundly", "index", retrieval.SUBJECT]
    assert command[-2:] == ["--index", "fixed"]
    assert env["GROUNDLY_RAG_ALL_PRESETS"] == "1"
    assert groundly.models, "the test models are copied before Groundly starts"
    assert (result["preset"], result["built_with"]) == ("fixed", SETTINGS["fixed"])
    assert result["index_bytes"] > 0


@pytest.mark.parametrize(
    "recorded", [SETTINGS["default"], None], ids=["another preset's settings", "nothing recorded"]
)
@pytest.mark.parametrize("module", MODULES)
def test_an_index_with_other_settings_is_refused(module, recorded, groundly, monkeypatch, tmp_path):
    preset = "fixed" if recorded else "default"
    groundly.records = lambda _: recorded
    with pytest.raises(SystemExit, match="records"):
        if module is retrieval:
            _retrieval_result(monkeypatch, tmp_path, preset)
        else:
            _gate_out(module, monkeypatch, preset)
    assert not (tmp_path / "results").exists()
