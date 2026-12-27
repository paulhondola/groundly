"""Pinned model catalog: repos, commits, file sizes, sha256 digests, and runtime layouts."""

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from groundly_rag.pins import (
    DOCLING_LAYOUT_MODEL,
    DOCLING_LAYOUT_REVISION,
    DOCLING_MODELS_MODEL,
    DOCLING_MODELS_REVISION,
    EMBEDDING_MODEL,
    HF_REVISION,
    RERANKER_HF_REVISION,
    RERANKER_MODEL,
)


@dataclass(frozen=True)
class ModelFile:
    repo: str
    revision: str
    path: str
    size: int
    sha256: str
    dest: str  # path inside the downloaded folder


@dataclass(frozen=True)
class ModelSpec:
    name: str
    files: tuple[ModelFile, ...]
    finish: Callable[[Path, Path], None]  # (downloaded, out): write exactly what runtime reads
    form: str = ""  # "mlx", "torch", or "" when it is the same everywhere
    scratch: int = 0  # bytes the conversion writes: half the weights' size on MLX, else 0
    # Set for an engine's optional model, which only a request by name installs.
    engine_title: str = ""

    @property
    def revision(self) -> str:
        """First 12 characters of each distinct commit, joined by '-'."""
        return "-".join(dict.fromkeys(f.revision[:12] for f in self.files))

    @property
    def folder(self) -> str:
        """Install directory name under `models/<name>/`."""
        return f"{self.revision}-{self.form}" if self.form else self.revision

    @property
    def total(self) -> int:
        """Total declared download size in bytes."""
        return sum(f.size for f in self.files)


def _hf_file(
    repo: str, revision: str, path: str, size: int, sha256: str, *, dest: str | None = None
) -> ModelFile:
    return ModelFile(
        repo=repo,
        revision=revision,
        path=path,
        size=size,
        sha256=sha256,
        dest=path if dest is None else dest,
    )


def _docling_dest(repo: str, revision: str, path: str) -> str:
    return f"models--{repo.replace('/', '--')}/snapshots/{revision}/{path}"


_BGE_M3_TOKENIZER = _hf_file(
    EMBEDDING_MODEL,
    HF_REVISION,
    "tokenizer.json",
    17098108,
    "21106b6d7dab2952c1d496fb21d5dc9db75c28ed361a05f5020bbba27810dd08",
)

_BGE_M3_MLX_FILES: tuple[ModelFile, ...] = (
    _hf_file(
        EMBEDDING_MODEL,
        HF_REVISION,
        "pytorch_model.bin",
        2271145830,
        "b5e0ce3470abf5ef3831aa1bd5553b486803e83251590ab7ff35a117cf6aad38",
    ),
    _hf_file(
        EMBEDDING_MODEL,
        HF_REVISION,
        "sparse_linear.pt",
        3516,
        "45c93804d2142b8f6d7ec6914ae23a1eee9c6a1d27d83d908a20d2afb3595ad9",
    ),
    _BGE_M3_TOKENIZER,
)

_BGE_M3_TORCH_FILES: tuple[ModelFile, ...] = (
    *_BGE_M3_MLX_FILES,
    _hf_file(
        EMBEDDING_MODEL,
        HF_REVISION,
        "colbert_linear.pt",
        2100674,
        "19bfbae397c2b7524158c919d0e9b19393c5639d098f0a66932c91ed8f5f9abb",
    ),
    _hf_file(
        EMBEDDING_MODEL,
        HF_REVISION,
        "config.json",
        687,
        "26159e7ad065073448460117eb24b7a4572f6f4e78eadff65dc0a11c052449fa",
    ),
    _hf_file(
        EMBEDDING_MODEL,
        HF_REVISION,
        "tokenizer_config.json",
        444,
        "a62b2b6784f990259fddef5f16388693a8043be4f69179e6a5257eeb3f9abac4",
    ),
    _hf_file(
        EMBEDDING_MODEL,
        HF_REVISION,
        "special_tokens_map.json",
        964,
        "8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835",
    ),
)

_RERANKER_MLX_FILES: tuple[ModelFile, ...] = (
    _hf_file(
        RERANKER_MODEL,
        RERANKER_HF_REVISION,
        "model.safetensors",
        2271071852,
        "d9e3e081faff1eefb84019509b2f5558fd74c1a05a2c7db22f74174fcedb5286",
    ),
    _hf_file(
        RERANKER_MODEL,
        RERANKER_HF_REVISION,
        "tokenizer.json",
        17098273,
        "69564b696052886ed0ac63fa393e928384e0f8caada38c1f4864a9bfbf379c15",
    ),
)

_RERANKER_TORCH_FILES: tuple[ModelFile, ...] = (
    *_RERANKER_MLX_FILES,
    _hf_file(
        RERANKER_MODEL,
        RERANKER_HF_REVISION,
        "config.json",
        795,
        "13dcd6c31d9fec9d1d8e158702072f62d7fa7d312a64b9fe057bec9a08cfe41a",
    ),
    _hf_file(
        RERANKER_MODEL,
        RERANKER_HF_REVISION,
        "tokenizer_config.json",
        1173,
        "7e4c1cc848840aeccdd763458c18dd525eb0f795c992e00ebe9c28554e7db2d4",
    ),
    _hf_file(
        RERANKER_MODEL,
        RERANKER_HF_REVISION,
        "special_tokens_map.json",
        964,
        "8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835",
    ),
)

# Order: docling-layout-heron first, docling-models second, tokenizer.json third so
# docling.revision starts with 8f39ad3c0b4c.
_DOCLING_FILES: tuple[ModelFile, ...] = (
    _hf_file(
        DOCLING_LAYOUT_MODEL,
        DOCLING_LAYOUT_REVISION,
        "model.safetensors",
        171658996,
        "00333a43451945aaf89db8ca9c0a17e75d1537c17db60fdb91aa95f4c7929e0c",
        dest=_docling_dest(DOCLING_LAYOUT_MODEL, DOCLING_LAYOUT_REVISION, "model.safetensors"),
    ),
    _hf_file(
        DOCLING_LAYOUT_MODEL,
        DOCLING_LAYOUT_REVISION,
        "config.json",
        3268,
        "fdea30805ce2f5666b147fca941dcdd27ad468e27d6ed21902207d3da056a97d",
        dest=_docling_dest(DOCLING_LAYOUT_MODEL, DOCLING_LAYOUT_REVISION, "config.json"),
    ),
    _hf_file(
        DOCLING_LAYOUT_MODEL,
        DOCLING_LAYOUT_REVISION,
        "preprocessor_config.json",
        444,
        "cd38cd59999e7a95d68e487fbe5132df3d4e5c32a0836add57e6126ba0c4eaf1",
        dest=_docling_dest(
            DOCLING_LAYOUT_MODEL, DOCLING_LAYOUT_REVISION, "preprocessor_config.json"
        ),
    ),
    _hf_file(
        DOCLING_MODELS_MODEL,
        DOCLING_MODELS_REVISION,
        "model_artifacts/tableformer/accurate/tableformer_accurate.safetensors",
        212758388,
        "2a7d6c924b3cd12fb99a09280ca9c33a89c5d60b93253617d2e088c1a40374d9",
        dest=_docling_dest(
            DOCLING_MODELS_MODEL,
            DOCLING_MODELS_REVISION,
            "model_artifacts/tableformer/accurate/tableformer_accurate.safetensors",
        ),
    ),
    _hf_file(
        DOCLING_MODELS_MODEL,
        DOCLING_MODELS_REVISION,
        "model_artifacts/tableformer/accurate/tm_config.json",
        7060,
        "984e122ceb8ccf84d84c9d2882f6f2302a44b4f1e577babd6289892c36f3cffd",
        dest=_docling_dest(
            DOCLING_MODELS_MODEL,
            DOCLING_MODELS_REVISION,
            "model_artifacts/tableformer/accurate/tm_config.json",
        ),
    ),
    _BGE_M3_TOKENIZER,
)


def _move_files(files: tuple[ModelFile, ...], source: Path, out: Path) -> None:
    for f in files:
        dst = out / f.dest
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source / f.dest), str(dst))


def _finish_bge_m3_mlx(source: Path, out: Path) -> None:
    from groundly_rag.embedding.convert import main

    main(source, out)
    shutil.copy2(source / "tokenizer.json", out / "tokenizer.json")


def _finish_bge_m3_torch(source: Path, out: Path) -> None:
    _move_files(_BGE_M3_TORCH_FILES, source, out)


def _finish_reranker_mlx(source: Path, out: Path) -> None:
    from groundly_rag.embedding.convert import main_reranker

    main_reranker(source, out)
    shutil.copy2(source / "tokenizer.json", out / "tokenizer.json")


def _finish_reranker_torch(source: Path, out: Path) -> None:
    _move_files(_RERANKER_TORCH_FILES, source, out)


def _finish_docling(source: Path, out: Path) -> None:
    _move_files(_DOCLING_FILES, source, out)
    # huggingface_hub reads ref files verbatim without stripping whitespace.
    layout_ref = out / f"models--{DOCLING_LAYOUT_MODEL.replace('/', '--')}" / "refs" / "main"
    layout_ref.parent.mkdir(parents=True, exist_ok=True)
    layout_ref.write_text(DOCLING_LAYOUT_REVISION, encoding="utf-8")

    models_ref = out / f"models--{DOCLING_MODELS_MODEL.replace('/', '--')}" / "refs" / "v2.3.0"
    models_ref.parent.mkdir(parents=True, exist_ok=True)
    models_ref.write_text(DOCLING_MODELS_REVISION, encoding="utf-8")


def catalog(*, mlx: bool) -> dict[str, ModelSpec]:
    """Return the pinned model specs in installation order: bge-m3, bge-reranker-v2-m3, docling."""
    bge_m3 = ModelSpec(
        name="bge-m3",
        files=_BGE_M3_MLX_FILES if mlx else _BGE_M3_TORCH_FILES,
        finish=_finish_bge_m3_mlx if mlx else _finish_bge_m3_torch,
        form="mlx" if mlx else "torch",
        scratch=(_BGE_M3_MLX_FILES[0].size // 2) if mlx else 0,
    )
    reranker = ModelSpec(
        name="bge-reranker-v2-m3",
        files=_RERANKER_MLX_FILES if mlx else _RERANKER_TORCH_FILES,
        finish=_finish_reranker_mlx if mlx else _finish_reranker_torch,
        form="mlx" if mlx else "torch",
        scratch=(_RERANKER_MLX_FILES[0].size // 2) if mlx else 0,
    )
    docling = ModelSpec(
        name="docling",
        files=_DOCLING_FILES,
        finish=_finish_docling,
        form="",
        scratch=0,
    )
    return {
        "bge-m3": bge_m3,
        "bge-reranker-v2-m3": reranker,
        "docling": docling,
    }
