"""Pinned model catalog: repos, commits, file sizes, sha256 digests, and runtime layouts."""

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from groundly_rag.pins import (
    DOCLING_LAYOUT_MODEL,
    DOCLING_LAYOUT_REVISION,
    DOCLING_MODELS_MODEL,
    DOCLING_MODELS_REVISION,
    EMBEDDING_MODEL,
    GRANITE_MLX_MODEL,
    GRANITE_MLX_REVISION,
    GRANITE_MODEL,
    GRANITE_REVISION,
    HF_REVISION,
    MINERU_MODEL,
    MINERU_REVISION,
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


def _granite_dest(repo: str, path: str) -> str:
    """Docling looks for a model in `<artifacts_path>/<organisation>--<name>/`."""
    return f"{repo.replace('/', '--')}/{path}"


_GRANITE_MLX_FILES: tuple[ModelFile, ...] = (
    _hf_file(
        GRANITE_MLX_MODEL,
        GRANITE_MLX_REVISION,
        "added_tokens.json",
        35,
        "882e49757a3bea90e00df1d2dc8c18b2b526ff77380db20439feeb1f053a63cd",
        dest=_granite_dest(GRANITE_MLX_MODEL, "added_tokens.json"),
    ),
    _hf_file(
        GRANITE_MLX_MODEL,
        GRANITE_MLX_REVISION,
        "chat_template.jinja",
        588,
        "a4b0bf4348b014acca131da664d05b61e39d5dc8af980f1913846a57ccc6d289",
        dest=_granite_dest(GRANITE_MLX_MODEL, "chat_template.jinja"),
    ),
    _hf_file(
        GRANITE_MLX_MODEL,
        GRANITE_MLX_REVISION,
        "config.json",
        6873,
        "e5bfa734fb892953ee7eb69a378ad7cb52a66e046d46efc8987c450cfa122009",
        dest=_granite_dest(GRANITE_MLX_MODEL, "config.json"),
    ),
    _hf_file(
        GRANITE_MLX_MODEL,
        GRANITE_MLX_REVISION,
        "generation_config.json",
        169,
        "e90fc149327adfa563401b852408345a7f8415e576878e016de778b38818cac0",
        dest=_granite_dest(GRANITE_MLX_MODEL, "generation_config.json"),
    ),
    _hf_file(
        GRANITE_MLX_MODEL,
        GRANITE_MLX_REVISION,
        "merges.txt",
        916646,
        "b6fe424e334903f7fb84d3a106d9730455f4744b9fe3c21ee136d97a00e72502",
        dest=_granite_dest(GRANITE_MLX_MODEL, "merges.txt"),
    ),
    _hf_file(
        GRANITE_MLX_MODEL,
        GRANITE_MLX_REVISION,
        "model.safetensors",
        630696724,
        "b0891fbbf7a634d3e778e2dadb9c972fa1a516eff88cb1b09452ed7f32c962ae",
        dest=_granite_dest(GRANITE_MLX_MODEL, "model.safetensors"),
    ),
    _hf_file(
        GRANITE_MLX_MODEL,
        GRANITE_MLX_REVISION,
        "model.safetensors.index.json",
        38105,
        "576c0aaed5b79fc9d6dda76a5388c42026c4e9176f196c6df68f512a84a42f7c",
        dest=_granite_dest(GRANITE_MLX_MODEL, "model.safetensors.index.json"),
    ),
    _hf_file(
        GRANITE_MLX_MODEL,
        GRANITE_MLX_REVISION,
        "preprocessor_config.json",
        486,
        "6cb6e36d6fcb88ca1502c4a26750715dc3e7dedddc9a8f17b27d8d167d1457e7",
        dest=_granite_dest(GRANITE_MLX_MODEL, "preprocessor_config.json"),
    ),
    _hf_file(
        GRANITE_MLX_MODEL,
        GRANITE_MLX_REVISION,
        "processor_config.json",
        68,
        "e7bff42da73ae9eec9042ef20e066e11f1ee20f025358ff79131e3c0fb549b46",
        dest=_granite_dest(GRANITE_MLX_MODEL, "processor_config.json"),
    ),
    _hf_file(
        GRANITE_MLX_MODEL,
        GRANITE_MLX_REVISION,
        "special_tokens_map.json",
        1078,
        "3e1c6950fd5624d1e6d60eea7110882c9743e37fa643364e17094466331e1cb5",
        dest=_granite_dest(GRANITE_MLX_MODEL, "special_tokens_map.json"),
    ),
    _hf_file(
        GRANITE_MLX_MODEL,
        GRANITE_MLX_REVISION,
        "tokenizer.json",
        7153329,
        "43de7f0b77e8ac9d1d39f21780281e209f6d4c3b2b18ab4c5c8eba66827ce8cd",
        dest=_granite_dest(GRANITE_MLX_MODEL, "tokenizer.json"),
    ),
    _hf_file(
        GRANITE_MLX_MODEL,
        GRANITE_MLX_REVISION,
        "tokenizer_config.json",
        17985,
        "ef21bfa4e14b96b54e9358a4a8e48a0aa1e07256304c9f51a088ce13dfd3105b",
        dest=_granite_dest(GRANITE_MLX_MODEL, "tokenizer_config.json"),
    ),
    _hf_file(
        GRANITE_MLX_MODEL,
        GRANITE_MLX_REVISION,
        "vocab.json",
        1612698,
        "e2bad0ce74e6ddfece426ef99e18067f4a6c3d4e65bb6dd9cfd638450cca0142",
        dest=_granite_dest(GRANITE_MLX_MODEL, "vocab.json"),
    ),
)

_GRANITE_TORCH_FILES: tuple[ModelFile, ...] = (
    _hf_file(
        GRANITE_MODEL,
        GRANITE_REVISION,
        "added_tokens.json",
        35,
        "882e49757a3bea90e00df1d2dc8c18b2b526ff77380db20439feeb1f053a63cd",
        dest=_granite_dest(GRANITE_MODEL, "added_tokens.json"),
    ),
    _hf_file(
        GRANITE_MODEL,
        GRANITE_REVISION,
        "chat_template.jinja",
        588,
        "a4b0bf4348b014acca131da664d05b61e39d5dc8af980f1913846a57ccc6d289",
        dest=_granite_dest(GRANITE_MODEL, "chat_template.jinja"),
    ),
    _hf_file(
        GRANITE_MODEL,
        GRANITE_REVISION,
        "config.json",
        1641,
        "4fbb5d2ad9549663e5740b36a5f45cb3d861d20d2e1c158af8569765f9864f30",
        dest=_granite_dest(GRANITE_MODEL, "config.json"),
    ),
    _hf_file(
        GRANITE_MODEL,
        GRANITE_REVISION,
        "generation_config.json",
        169,
        "369256b622c73d709b248da31ba4332ef19c01dec6e311d8e4b671bc1321bc06",
        dest=_granite_dest(GRANITE_MODEL, "generation_config.json"),
    ),
    _hf_file(
        GRANITE_MODEL,
        GRANITE_REVISION,
        "merges.txt",
        916646,
        "b6fe424e334903f7fb84d3a106d9730455f4744b9fe3c21ee136d97a00e72502",
        dest=_granite_dest(GRANITE_MODEL, "merges.txt"),
    ),
    _hf_file(
        GRANITE_MODEL,
        GRANITE_REVISION,
        "model.safetensors",
        515093104,
        "1cdad234deb1cde18ee6a586f849057f19851daf1fedce2e40aff791dbe46f61",
        dest=_granite_dest(GRANITE_MODEL, "model.safetensors"),
    ),
    _hf_file(
        GRANITE_MODEL,
        GRANITE_REVISION,
        "preprocessor_config.json",
        486,
        "6cb6e36d6fcb88ca1502c4a26750715dc3e7dedddc9a8f17b27d8d167d1457e7",
        dest=_granite_dest(GRANITE_MODEL, "preprocessor_config.json"),
    ),
    _hf_file(
        GRANITE_MODEL,
        GRANITE_REVISION,
        "processor_config.json",
        68,
        "e7bff42da73ae9eec9042ef20e066e11f1ee20f025358ff79131e3c0fb549b46",
        dest=_granite_dest(GRANITE_MODEL, "processor_config.json"),
    ),
    _hf_file(
        GRANITE_MODEL,
        GRANITE_REVISION,
        "special_tokens_map.json",
        812,
        "45c073d82ba37a1fc69c8d6a772d17a8e4f78b64b63c0fce2c77d18a3259d18e",
        dest=_granite_dest(GRANITE_MODEL, "special_tokens_map.json"),
    ),
    _hf_file(
        GRANITE_MODEL,
        GRANITE_REVISION,
        "tokenizer.json",
        7153134,
        "673ef3c60759806916ebf37c5d9b79f7ffd53a1419f1ebd75bfec8f177c2b1b3",
        dest=_granite_dest(GRANITE_MODEL, "tokenizer.json"),
    ),
    _hf_file(
        GRANITE_MODEL,
        GRANITE_REVISION,
        "tokenizer_config.json",
        17774,
        "261f9491897226589c131a4ac5993c495eec2104dace144f69c397682865a3a0",
        dest=_granite_dest(GRANITE_MODEL, "tokenizer_config.json"),
    ),
    _hf_file(
        GRANITE_MODEL,
        GRANITE_REVISION,
        "vocab.json",
        1612698,
        "e2bad0ce74e6ddfece426ef99e18067f4a6c3d4e65bb6dd9cfd638450cca0142",
        dest=_granite_dest(GRANITE_MODEL, "vocab.json"),
    ),
)


_MINERU_FILES: tuple[ModelFile, ...] = (
    _hf_file(
        MINERU_MODEL,
        MINERU_REVISION,
        "added_tokens.json",
        800,
        "14155f41a9e51bee8ee7e5ff1b458418928d9ea86822ea5e98ae7bbdf1912ec8",
    ),
    _hf_file(
        MINERU_MODEL,
        MINERU_REVISION,
        "chat_template.jinja",
        1017,
        "a0bc6f6fc7a29a80017a433e8f03a1cc1236e838a944a2d034295a60c4f2fddb",
    ),
    _hf_file(
        MINERU_MODEL,
        MINERU_REVISION,
        "config.json",
        2871,
        "f91cad3c52a3d8f1d420b51459455b27d792db28bf5d1d08097ae96bf1c44730",
    ),
    _hf_file(
        MINERU_MODEL,
        MINERU_REVISION,
        "generation_config.json",
        215,
        "405a603af8aed51b82ef71a5e16e7c053d11576fdc2db3c168d32bac2fd75f0d",
    ),
    _hf_file(
        MINERU_MODEL,
        MINERU_REVISION,
        "merges.txt",
        1671853,
        "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5",
    ),
    _hf_file(
        MINERU_MODEL,
        MINERU_REVISION,
        "model.safetensors",
        2312126640,
        "abf8681ca63b8dec7b67de257af47b821f179442f72998d0696ae2ed9232a5f0",
    ),
    _hf_file(
        MINERU_MODEL,
        MINERU_REVISION,
        "preprocessor_config.json",
        316,
        "7070ae84a684ce2eb8d239c2cb38ff848085075784b213ea28a5ef5b3cdb445f",
    ),
    _hf_file(
        MINERU_MODEL,
        MINERU_REVISION,
        "special_tokens_map.json",
        919,
        "badbadb9452d98337219d280879a65eafe224d661a0216114c7cbd3e40ff4984",
    ),
    _hf_file(
        MINERU_MODEL,
        MINERU_REVISION,
        "tokenizer.json",
        11423550,
        "dceac5fc54a795ee7570d17902b47bd05412dc2afa62bdf325c3f97fcb5b87fe",
    ),
    _hf_file(
        MINERU_MODEL,
        MINERU_REVISION,
        "tokenizer_config.json",
        6596,
        "d762430b9c668b5c3ad95e26626e3982d5b2a59c18ff214d621d1de4318ff376",
    ),
    _hf_file(
        MINERU_MODEL,
        MINERU_REVISION,
        "vocab.json",
        2776833,
        "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910",
    ),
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
    """Return the pinned model specs in installation order: bge-m3, bge-reranker-v2-m3, docling,
    then the optional granite and
    mineru."""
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
    granite_files = _GRANITE_MLX_FILES if mlx else _GRANITE_TORCH_FILES
    granite = ModelSpec(
        name="granite",
        files=granite_files,
        finish=partial(_move_files, granite_files),
        form="mlx" if mlx else "torch",
        engine_title="Granite",
    )
    mineru = ModelSpec(
        name="mineru",
        files=_MINERU_FILES,
        finish=partial(_move_files, _MINERU_FILES),
        engine_title="MinerU",
    )
    return {
        "bge-m3": bge_m3,
        "bge-reranker-v2-m3": reranker,
        "docling": docling,
        "granite": granite,
        "mineru": mineru,
    }
