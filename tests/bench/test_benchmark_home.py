"""macOS removes temporary files that look older than 3 days, so what is copied into a
benchmark's temporary home must look new."""

import os
import time
from dataclasses import replace
from pathlib import Path

from bench import prepared
from bench.retrieval import run as retrieval
from tests.bench.test_prepared import _home, _open
from tests.bench.test_preset_argument import groundly
from tests.presets import THROWAWAY

__all__ = ["groundly"]  # the fixture, used by its name


def _old(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x")
    then = time.time() - 30 * 24 * 3600
    os.utime(path, (then, then))
    return path


def _assert_new(path: Path) -> None:
    found = path.stat()
    assert min(found.st_atime, found.st_mtime) > time.time() - 3600, path


def test_the_copied_models_are_new(monkeypatch, tmp_path):
    _old(tmp_path / "cache" / "docling" / "weights")
    engine_folder = tmp_path / "optional" / "granite" / "revision"
    _old(engine_folder / "weights")
    monkeypatch.setattr(retrieval, "MODEL_CACHE", tmp_path / "cache")
    monkeypatch.setattr(retrieval, "preset_engine", lambda _: replace(THROWAWAY, model="granite"))
    monkeypatch.setattr(retrieval, "engine_model", lambda _: engine_folder)

    retrieval._prepare_models(tmp_path / "home", "throwaway")

    models = tmp_path / "home" / "models"
    _assert_new(models / "docling" / "weights")
    _assert_new(models / "granite" / "revision" / "weights")


def test_a_copied_saved_home_is_new(groundly, tmp_path):
    saved = _home(tmp_path)
    _open(saved)
    kept = Path("subjects", "apd", "extraction-cache", "kept")  # no run rewrites it
    _old(saved / kept)
    with retrieval._temporary_groundly_home() as (home, env, port):
        prepared.open_home("groundly", home, env, port, "default", saved)
        _assert_new(home / kept)
