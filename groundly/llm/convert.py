"""One-time conversion of bge-m3's torch pickles to f16 safetensors for MLX.

The conversion runs in a child process: the caller never imports torch.
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from groundly.core.manifest import HF_REVISION
from groundly.core.paths import groundly_home

_FILES = (
    ("pytorch_model.bin", "model.safetensors"),
    ("sparse_linear.pt", "sparse_linear.safetensors"),
)


def converted_dir(revision: str = HF_REVISION) -> Path:
    return groundly_home() / "models" / f"bge-m3-{revision}"


def reranker_converted_dir(revision: str | None = None) -> Path:
    if revision is None:
        from groundly.llm.rerank import RERANKER_HF_REVISION

        revision = RERANKER_HF_REVISION
    return groundly_home() / "models" / f"bge-reranker-v2-m3-{revision}"


def _run_convert(final: Path, model_label: str, args: list[str]) -> Path:
    """Run one conversion child into a sibling temp dir and atomically rename into `final`."""
    from groundly.llm.embeddings import ModelDownloadError

    if final.is_dir():
        return final
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f"{final.name}.tmp-", dir=final.parent))
    print(f"converting {model_label} weights to safetensors (one-time) …", file=sys.stderr)
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "groundly.llm.convert", *args, str(tmp)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            detail = proc.stderr.strip().splitlines()[-1:] or [f"exit code {proc.returncode}"]
            raise ModelDownloadError(f"converting {model_label} weights failed: {detail[0]}")
        try:
            os.replace(tmp, final)
        except OSError:
            if not final.is_dir():  # a concurrent run that won the rename is fine
                raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return final


def ensure_converted(snapshot: Path, revision: str = HF_REVISION) -> Path:
    """The directory of converted weights, converting on first use. It exists only
    when complete: the child writes a sibling temp dir that is renamed into place."""
    return _run_convert(converted_dir(revision), "bge-m3", [str(snapshot)])


def ensure_reranker_converted(snapshot: Path, revision: str | None = None) -> Path:
    """The directory of converted f16 reranker safetensors, converting without torch."""
    if revision is None:
        from groundly.llm.rerank import RERANKER_HF_REVISION

        revision = RERANKER_HF_REVISION
    return _run_convert(
        reranker_converted_dir(revision),
        "bge-reranker-v2-m3",
        ["--reranker", str(snapshot)],
    )


def main(snapshot: Path, out: Path) -> None:
    import torch
    from safetensors.torch import save_file

    for src, dst in _FILES:
        state = torch.load(snapshot / src, map_location="cpu", weights_only=True)
        save_file({k: v.to(torch.float16).contiguous() for k, v in state.items()}, out / dst)


def main_reranker(snapshot: Path, out: Path) -> None:
    import numpy as np
    from safetensors import safe_open
    from safetensors.numpy import save_file

    tensors: dict[str, np.ndarray] = {}
    with safe_open(snapshot / "model.safetensors", framework="np") as f:
        for key in list(f.keys()):
            if key.endswith("position_ids"):
                continue
            tensors[key] = np.ascontiguousarray(f.get_tensor(key), dtype=np.float16)
    save_file(tensors, out / "model.safetensors")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--reranker":
        main_reranker(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        main(Path(sys.argv[1]), Path(sys.argv[2]))
