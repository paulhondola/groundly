import hashlib
import json
import os
import sqlite3
import subprocess
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from groundly_rag.presets import PRESETS

from bench import prepared, question_gate, topic_gate
from bench.retrieval import run as retrieval
from tests.presets import THROWAWAY

SETTINGS = {p.name: asdict(p.built_with) for p in PRESETS}
MODULES = [topic_gate, question_gate, retrieval]


class Stopped(Exception):
    """Ends a run after the part under test."""


class FakeClient:
    """Core's job list, as the fake `groundly index` filled it."""

    def __init__(self, fake) -> None:
        self.fake = fake

    def jobs(self):
        return SimpleNamespace(jobs=list(reversed(self.fake.jobs)))

    def job(self, job_id):
        return self.fake.jobs[job_id - 1]


def _index(fake, home: Path, command: list[str]) -> None:
    """Writes the index and one cache entry for each file of the course, as a job does."""
    name, preset = command[2], command[command.index("--index") + 1]
    course = home / "subjects" / name
    linked = course / "linked"
    if command[3] != "--index":
        course.mkdir(parents=True, exist_ok=True)
        linked.write_text(command[3])
    folder = course / "representations" / preset
    fake.existing.append(folder.exists())
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {"id": preset}
    if (recorded := fake.records(preset)) is not None:
        manifest["built_with"] = recorded
    (folder / "manifest.json").write_text(json.dumps(manifest))
    connection = sqlite3.connect(folder / "index.db")
    connection.execute("CREATE TABLE IF NOT EXISTS chunks (id INTEGER)")
    connection.close()

    cache = course / "extraction-cache"
    cache.mkdir(exist_ok=True)
    items, hits, misses = [], 0, 0
    source = Path(linked.read_text()) if linked.is_file() else None
    files = sorted(p for p in source.iterdir() if p.is_file()) if source else []
    for file in files:
        entry = cache / hashlib.sha256(file.read_bytes()).hexdigest()
        cause = fake.causes.get(file.name)
        hits, misses = hits + entry.exists(), misses + (not entry.exists())
        if cause is None:
            entry.write_text("pages")
        items.append(
            SimpleNamespace(
                relative_path=file.name, status="failed" if cause else "indexed", error=cause
            )
        )
    fake.jobs.append(
        SimpleNamespace(
            id=len(fake.jobs) + 1,
            kind="index",
            subject=name,
            state=fake.state,
            items=items,
            cache=SimpleNamespace(hits=hits, misses=misses),
            unavailable_sources=[],
        )
    )


@pytest.fixture
def groundly(monkeypatch, tmp_path):
    """A Groundly that writes the index its command asks for and records every command."""
    fake = SimpleNamespace(
        commands=[],
        records=SETTINGS.get,
        models=None,
        jobs=[],
        causes={},
        state="succeeded",
        existing=[],
        on_command=lambda _: None,
    )

    def run(command, *, env=None, check=False, **_):
        if command[0] == "git":
            return SimpleNamespace(returncode=0, stdout="abc123\n")
        fake.commands.append((command, env))
        fake.on_command(command)
        home = Path(env["GROUNDLY_HOME"])
        if command[1] == "start":
            fake.models = (home / "models" / "weights").is_file()
        if command[1] == "index":
            _index(fake, home, command)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", run)
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "weights").write_text("w")
    monkeypatch.setattr(retrieval, "MODEL_CACHE", cache)

    def started():
        port = int(os.environ["GROUNDLY_PORT"])
        return SimpleNamespace(url="http://unused", port=port, pid=1)

    def stop(groundly_bin, env):
        fake.commands.append(([groundly_bin, "stop"], env))

    for module in (*MODULES, prepared):
        monkeypatch.setattr(module, "read_start", started)
        monkeypatch.setattr(module, "_stop_server", stop, raising=False)
        monkeypatch.setattr(module, "Client", MagicMock())
    monkeypatch.setattr(prepared, "Client", lambda _: FakeClient(fake))
    sampler = MagicMock()
    sampler.return_value.stop.return_value = (0.0, 12.0)
    monkeypatch.setattr(prepared, "MemorySampler", sampler)
    for module in (topic_gate, question_gate):
        monkeypatch.setattr(module, "_start_and_prepare", lambda *_: 1, raising=False)

    for name in prepared.COURSES:
        (tmp_path / f"{name}-materials").mkdir()
        for n in range(2):
            (tmp_path / f"{name}-materials" / f"{n}.md").write_text(f"{name} {n}")
    for module in (topic_gate, question_gate, prepared):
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


def test_the_retrieval_result_pins_the_engine(groundly, monkeypatch, tmp_path):
    assert "engine" not in _retrieval_result(monkeypatch, tmp_path, "default")["pins"]
    engine = replace(THROWAWAY, model="docling", settings=lambda: {"scale": 2})
    monkeypatch.setattr(retrieval, "preset_engine", lambda _: engine)
    pinned = _retrieval_result(monkeypatch, tmp_path, "fixed")["pins"]["engine"]
    revisions = pinned.pop("model_revisions")
    assert pinned == {"name": "throwaway", "version": "1", "settings": {"scale": 2}}
    assert "docling-project/docling-models" in revisions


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
