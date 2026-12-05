"""bge-m3 weight conversion: torch runs only in a child process."""

import os
import subprocess
import sys

import numpy as np
import pytest

from groundly.llm import convert
from groundly.llm.embeddings import ModelDownloadError


def _fake_snapshot(tmp_path):  # runs torch in a child, never in the test process
    snap = tmp_path / "snap"
    snap.mkdir()
    code = (
        "import torch,sys; p=sys.argv[1];"
        "torch.save({'embeddings.word_embeddings.weight': torch.ones(4, 2)}, p + '/pytorch_model.bin');"
        "torch.save({'weight': torch.ones(1, 2), 'bias': torch.zeros(1)}, p + '/sparse_linear.pt')"
    )
    subprocess.run([sys.executable, "-c", code, str(snap)], check=True)
    return snap


def test_converts_once_to_f16_safetensors(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    out = convert.ensure_converted(_fake_snapshot(tmp_path), revision="r1")
    from safetensors.numpy import load_file

    enc, head = load_file(out / "model.safetensors"), load_file(out / "sparse_linear.safetensors")
    assert enc["embeddings.word_embeddings.weight"].dtype == np.float16
    assert set(head) == {"weight", "bias"}
    mtime = (out / "model.safetensors").stat().st_mtime_ns
    assert convert.ensure_converted(tmp_path / "snap", revision="r1") == out
    assert (out / "model.safetensors").stat().st_mtime_ns == mtime  # reused, not reconverted


def test_a_half_finished_conversion_is_never_used(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    partial = convert.converted_dir("r1").parent / "bge-m3-r1.tmp-dead"
    partial.mkdir(parents=True)
    (partial / "model.safetensors").write_bytes(b"trunc")
    out = convert.ensure_converted(_fake_snapshot(tmp_path), revision="r1")
    assert out == convert.converted_dir("r1") and (out / "sparse_linear.safetensors").exists()


def test_conversion_never_imports_torch_in_the_caller(tmp_path):
    probe = (
        "import sys, groundly.llm.convert as c; from pathlib import Path;"
        f"c.ensure_converted(Path({str(_fake_snapshot(tmp_path))!r}), revision='r2');"
        "print('torch' in sys.modules)"
    )
    r = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "GROUNDLY_HOME": str(tmp_path / "home")},
    )
    assert r.stdout.strip() == "False"


def test_a_failed_conversion_names_the_model(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    (tmp_path / "empty").mkdir()
    with pytest.raises(ModelDownloadError, match="bge-m3"):
        convert.ensure_converted(tmp_path / "empty", revision="r3")


def _fake_reranker_snapshot(tmp_path):
    from safetensors.numpy import save_file

    snap = tmp_path / "rer-snap"
    snap.mkdir()
    save_file(
        {
            "roberta.embeddings.word_embeddings.weight": np.ones((4, 2), dtype=np.float32),
            "roberta.embeddings.position_ids": np.arange(4, dtype=np.int64),
            "classifier.out_proj.weight": np.ones((1, 2), dtype=np.float32),
        },
        snap / "model.safetensors",
    )
    return snap


def test_converts_reranker_once_to_f16_safetensors_without_position_ids(tmp_path, monkeypatch):
    from safetensors.numpy import load_file

    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    out = convert.ensure_reranker_converted(_fake_reranker_snapshot(tmp_path), revision="rr1")
    weights = load_file(out / "model.safetensors")
    assert set(weights) == {
        "roberta.embeddings.word_embeddings.weight",
        "classifier.out_proj.weight",
    }
    assert weights["roberta.embeddings.word_embeddings.weight"].dtype == np.float16
    assert weights["classifier.out_proj.weight"].dtype == np.float16
    mtime = (out / "model.safetensors").stat().st_mtime_ns
    assert convert.ensure_reranker_converted(tmp_path / "rer-snap", revision="rr1") == out
    assert (out / "model.safetensors").stat().st_mtime_ns == mtime


def test_a_half_finished_reranker_conversion_is_never_used(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    partial = convert.reranker_converted_dir("rr1").parent / "bge-reranker-v2-m3-rr1.tmp-dead"
    partial.mkdir(parents=True)
    (partial / "model.safetensors").write_bytes(b"trunc")
    out = convert.ensure_reranker_converted(_fake_reranker_snapshot(tmp_path), revision="rr1")
    assert out == convert.reranker_converted_dir("rr1") and (out / "model.safetensors").exists()


def test_reranker_conversion_never_imports_torch_in_caller_or_child(tmp_path):
    snap = _fake_reranker_snapshot(tmp_path)
    out = tmp_path / "child-out"
    out.mkdir()
    parent_probe = (
        "import sys, groundly.llm.convert as c; from pathlib import Path;"
        f"c.ensure_reranker_converted(Path({str(snap)!r}), revision='rr2');"
        "print('torch' in sys.modules)"
    )
    r_parent = subprocess.run(
        [sys.executable, "-c", parent_probe],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "GROUNDLY_HOME": str(tmp_path / "home")},
    )
    assert r_parent.stdout.strip() == "False"

    child_probe = (
        "import sys, groundly.llm.convert as c; from pathlib import Path;"
        f"c.main_reranker(Path({str(snap)!r}), Path({str(out)!r}));"
        "print('torch' in sys.modules)"
    )
    r_child = subprocess.run(
        [sys.executable, "-c", child_probe],
        capture_output=True,
        text=True,
        check=True,
    )
    assert r_child.stdout.strip() == "False"


def test_a_failed_reranker_conversion_names_the_model(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    (tmp_path / "empty").mkdir()
    with pytest.raises(ModelDownloadError, match="bge-reranker-v2-m3"):
        convert.ensure_reranker_converted(tmp_path / "empty", revision="rr3")
