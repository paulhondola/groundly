"""One-time conversion of bge-m3 and reranker weights to f16 safetensors for MLX.

Called inside the fetch child process: the long-running RAG service never imports torch.
"""

from pathlib import Path

_FILES = (
    ("pytorch_model.bin", "model.safetensors"),
    ("sparse_linear.pt", "sparse_linear.safetensors"),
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
