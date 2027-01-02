import hashlib
import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from groundly_rag.embedding.mlx_xlmr import mlx_available
from groundly_rag.models.catalog import catalog

from bench import prepared, topic_gate
from bench.retrieval import run as retrieval
from tests.bench.test_preset_argument import MODULES, _retrieval_result, groundly
from tests.presets import THROWAWAY

__all__ = ["groundly"]  # the fixture, used by its name


def _home(tmp_path: Path) -> Path:
    return tmp_path / "bench" / "results" / "homes" / "default"


def _open(saved: Path | None, preset: str = "default") -> dict[str, prepared.Reading]:
    with retrieval._temporary_groundly_home() as (home, env, port):
        return prepared.open_home("groundly", home, env, port, preset, saved)


def _digest(folder: Path) -> str:
    found = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        found.update(str(path.relative_to(folder)).encode())
        if path.is_file():
            found.update(path.read_bytes())
    return found.hexdigest()


def _commands(groundly) -> list[str]:
    return [command[1] for command, _ in groundly.commands]


def test_an_empty_folder_is_filled_before_anything_is_searched(groundly, tmp_path):
    saved = _home(tmp_path)
    complete = []

    def see(command):
        if command[1] == "start" and "stop" in _commands(groundly):
            complete.append((saved / "prepared.json").is_file())

    groundly.on_command = see
    readings = _open(saved)
    assert complete == [True]
    assert not (saved / "models").exists()
    assert (saved / "subjects" / "apd" / "extraction-cache").is_dir()
    record = json.loads((saved / "prepared.json").read_text())
    assert (record["preset"], record["commit"]) == ("default", "abc123")
    assert set(record["first"]) == set(prepared.COURSES)
    assert (readings["apd"].files, readings["apd"].read, readings["apd"].reused) == (2, 2, 0)
    assert readings["apd"].peak_footprint_mb == 12.0


def test_a_saved_home_is_never_changed(groundly, tmp_path):
    saved = _home(tmp_path)
    _open(saved)
    before = _digest(saved)
    readings = _open(saved)
    assert _digest(saved) == before
    assert (readings["passc"].read, readings["passc"].reused) == (0, 2)


def test_the_second_run_deletes_the_indexes_and_indexes_again(groundly, tmp_path):
    saved = _home(tmp_path)
    _open(saved)
    assert (saved / "subjects" / "apd" / "representations" / "default").is_dir()
    groundly.existing.clear()
    groundly.commands.clear()
    _open(saved)
    assert groundly.existing == [False, False]
    assert [c for c, _ in groundly.commands if c[1] == "index"] == [
        ["groundly", "index", name, "--index", "default"] for name in prepared.COURSES
    ]


def test_a_home_of_other_reading_code_is_refused(groundly, monkeypatch, tmp_path):
    reads, other = tmp_path / "reads.py", tmp_path / "other.py"
    reads.write_text("a")
    other.write_text("a")
    monkeypatch.setattr(prepared, "reading_code", lambda _: [reads])
    saved = _home(tmp_path)
    _open(saved)
    other.write_text("b")
    _open(saved)
    reads.write_text("b")
    groundly.commands.clear()
    with pytest.raises(SystemExit, match="the code that reads files changed since the home"):
        _open(saved)
    assert not groundly.commands


def test_the_reading_code_is_there():
    assert all(path.is_file() for path in prepared.reading_code("default"))


def test_an_engines_module_is_part_of_its_reading_code(monkeypatch):
    docling = prepared.reading_code("default")
    monkeypatch.setattr(prepared, "preset_engine", lambda _: THROWAWAY)
    presets = Path(__file__).parents[1] / "presets.py"  # holds the engine's `read_pages`
    assert prepared.reading_code("default") == [*docling, presets]


def test_a_home_of_another_preset_is_refused(groundly, tmp_path):
    saved = _home(tmp_path)
    _open(saved)
    with pytest.raises(SystemExit, match="made for the preset `default`"):
        _open(saved, "fixed")


def test_a_home_gets_the_model_of_its_presets_engine(groundly, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(prepared, "_prepare_models", lambda _, preset: asked.append(preset))
    _open(_home(tmp_path), "fixed")
    assert asked == ["fixed"]


@pytest.mark.parametrize("cached", [False, True])
def test_an_engines_model_is_fetched_once_into_a_cache_of_its_own(cached, monkeypatch, tmp_path):
    required = tmp_path / "models"
    (required / "docling").mkdir(parents=True)
    monkeypatch.setattr(retrieval, "MODEL_CACHE", required)
    monkeypatch.setattr(retrieval, "preset_engine", lambda _: replace(THROWAWAY, model="granite"))
    stub = Path(__file__).parents[1] / "rag" / "stub_fetcher.py"
    monkeypatch.setenv("GROUNDLY_RAG_FETCHER", str(stub))
    optional = tmp_path / "optional" / "models"
    folder = catalog(mlx=mlx_available())["granite"].folder
    if cached:
        (optional / "granite" / folder).mkdir(parents=True)
        (optional / "granite" / folder / "marker.txt").write_text("granite")

    retrieval._prepare_models(tmp_path / "home", "throwaway")

    assert (tmp_path / "home" / "models" / "granite" / folder / "marker.txt").is_file()
    assert (tmp_path / "home" / "models" / "docling").is_dir()
    assert len(list(optional.glob("calls/*.json"))) == (0 if cached else 1)
    assert [p.name for p in required.iterdir()] == ["docling"]


def test_the_model_of_an_engine_that_cant_run_isnt_fetched(monkeypatch):
    engine = replace(THROWAWAY, model="granite", cannot_run=lambda: "not part of this install")
    monkeypatch.setattr(retrieval, "default_store", lambda _: pytest.fail("a fetch was started"))
    with pytest.raises(SystemExit, match="^not part of this install$"):
        retrieval.engine_model(engine)


@pytest.mark.parametrize("module", MODULES)
def test_another_engine_needs_a_home(module, groundly, monkeypatch):
    monkeypatch.setattr(prepared, "preset_engine", lambda _: THROWAWAY)
    label = ["--label", "x"] if module is retrieval else []
    with pytest.raises(SystemExit, match="--home is needed for this preset"):
        module.main([*label, "--preset", "fixed"])
    assert not groundly.commands


def test_files_read_again_are_reported(groundly, tmp_path):
    saved = _home(tmp_path)
    _open(saved)
    (tmp_path / "apd-materials" / "0.md").write_text("changed")
    readings = _open(saved)
    record = prepared.home_record(saved, readings)
    assert record["now"]["apd"] == {"files": 2, "read": 1, "reused": 1, "failed": {}}
    assert record["first"]["apd"]["read"] == 2
    assert set(record["first"]["apd"]) == {
        "seconds",
        "peak_footprint_mb",
        "files",
        "read",
        "reused",
        "failed",
    }


def test_a_run_cut_while_saving_leaves_no_home(groundly, monkeypatch, tmp_path):
    saved = _home(tmp_path)
    copy = shutil.copytree

    def cut(source, target, *args, **kwargs):
        if str(target).endswith(".partial"):
            Path(target).mkdir(parents=True)
            raise OSError("disk full")
        return copy(source, target, *args, **kwargs)

    monkeypatch.setattr(shutil, "copytree", cut)
    with pytest.raises(OSError, match="disk full"):
        _open(saved)
    partial = saved.with_name("default.partial")
    assert not saved.exists() and partial.is_dir()

    monkeypatch.setattr(shutil, "copytree", copy)
    left = []
    groundly.on_command = lambda command: left.append(partial.exists())
    _open(saved)
    assert left[0] is False
    assert (saved / "prepared.json").is_file()


def test_a_folder_outside_the_results_is_refused(groundly, tmp_path):
    with pytest.raises(SystemExit, match="bench/results"):
        _open(tmp_path / "home")
    assert not groundly.commands


def test_a_folder_that_is_no_prepared_home_is_refused(groundly, tmp_path):
    saved = _home(tmp_path)
    saved.mkdir(parents=True)
    (saved / "something").write_text("x")
    with pytest.raises(SystemExit, match="no prepared home"):
        _open(saved)
    assert (saved / "something").is_file()


def test_a_failed_file_stops_default_and_not_an_engine(groundly, monkeypatch, tmp_path):
    groundly.causes = {"0.md": "extraction timed out — no page finished within 300s"}
    with pytest.raises(SystemExit, match="timeout"):
        _open(_home(tmp_path))
    assert not _home(tmp_path).exists()
    monkeypatch.setattr(prepared, "preset_engine", lambda _: THROWAWAY)
    reading = _open(_home(tmp_path))["apd"]
    assert (reading.files, reading.failed) == (2, {"timeout": 1})
    assert reading.failed_files == {"0.md"}
    groundly.state = "interrupted"
    with pytest.raises(SystemExit, match="interrupted"):
        _open(None)


def test_a_refused_index_is_not_read_as_the_job_before(groundly, monkeypatch, tmp_path):
    saved = _home(tmp_path)
    _open(saved)
    groundly.jobs[:] = groundly.jobs[-2:]
    for job_id, job in enumerate(groundly.jobs, start=1):
        job.id = job_id
    monkeypatch.setattr("tests.bench.test_preset_argument._index", lambda *_: None)
    with pytest.raises(SystemExit, match="started no job"):
        _open(saved)


@pytest.mark.parametrize("title", ["Granite", "MinerU"])
def test_kinds_of_causes_hold_no_name(title):
    causes = [
        f"page 12: {title} reached its output limit, probably by repeating itself",
        f"page 3: {title} gave no answer",
        f"page 4: {title} failed: x",
        f"page 5: {title}'s answer couldn't be read",
        "extraction timed out — no page finished within 300s",
        "no readable text — OCR found nothing to extract",
        "secret-name.pdf broke",
        "parser failed: x",
    ]
    assert prepared.failure_kinds(causes) == {
        "output limit": 1,
        "no answer": 1,
        "error": 1,
        "unreadable answer": 1,
        "timeout": 1,
        "no text": 1,
        "other": 2,
    }
    computer = [
        f"{title}'s model isn't installed",
        f"{title}'s model isn't installed — run `groundly models install {title.lower()}`",
        f"{title}'s model couldn't be loaded: x",
        f"the GPU failed while {title} read page 12",
        (
            f"{title} stopped while reading page 2, probably because the GPU failed or ran out of "
            "memory"
        ),
    ]
    assert prepared.failure_kinds(computer) == {"computer": 5}


def test_a_gate_records_both_readings(groundly, monkeypatch, tmp_path):
    async def stop(*_):
        raise RuntimeError("stop")

    monkeypatch.setattr(topic_gate, "_submit", stop)
    saved = _home(tmp_path)
    out: dict = {}
    maps = {name: [] for name in prepared.COURSES}
    with pytest.raises(RuntimeError):
        topic_gate._measure("groundly", maps, out, "default", saved)
    assert set(out["home"]) == {"first", "now"}
    assert _commands(groundly)[-1] == "stop"


def test_the_retrieval_run_with_a_home_takes_time_from_the_first_reading(
    groundly, monkeypatch, tmp_path
):
    saved = _home(tmp_path)
    _open(saved)
    record = json.loads((saved / "prepared.json").read_text())
    record["first"]["apd"]["seconds"] = 123.0
    (saved / "prepared.json").write_text(json.dumps(record))
    run_bench = retrieval.run_bench
    monkeypatch.setattr(retrieval, "run_bench", lambda **kwargs: run_bench(**kwargs, saved=saved))
    result = _retrieval_result(monkeypatch, tmp_path, "default")
    assert (result["index_s"], result["peak_footprint_mb"]) == (123.0, 12.0)
    assert not {"peak_rss_mb", "complete_peak_footprint_mb", "memory_diagnostics"} & set(result)
    assert result["home"]["now"]["apd"]["read"] == 0
