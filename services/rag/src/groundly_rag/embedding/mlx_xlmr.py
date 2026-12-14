"""bge-m3 and bge-reranker-v2-m3 on MLX (Apple Silicon): one hand-written XLM-R forward in f16.

Inputs are packed end to end instead of padded: positions restart per input and a
block-diagonal mask keeps each input's attention to itself. Importable without MLX:
`mlx` is imported inside functions only, so importing this never loads a framework.
"""

import functools
import json
import math
import os
import struct
import threading
from pathlib import Path

import numpy as np

_SAFETENSORS_DTYPES = {"F16": np.float16, "F32": np.float32}

PACK_TOKENS = 1024  # tokens per packed forward pass
CACHE_LIMIT_BYTES = (
    1 << 28
)  # 256 MiB: bounds Metal buffer cache without thrashing on 16 GB unified memory
RERANK_SEARCH_BATCH = 4
RERANK_GATE_BATCH = 8
SPECIAL_IDS = {0, 1, 2, 3}  # XLM-R <s> <pad> </s> <unk>
CLS_ID, SEP_ID = 0, 2
EMBED_MAX_TOKENS = (
    512  # FlagEmbedding's default for queries and passages; every stored vector used it
)
RERANK_MAX_TOKENS = 512
RERANK_QUERY_MAX_TOKENS = RERANK_MAX_TOKENS * 3 // 4  # FlagReranker cuts the query first

# Every MLX forward and eval, embedder and reranker alike, runs under this one lock: they
# share MLX's default stream, so two overlapping tool calls must never evaluate at once.
_FORWARD_LOCK = threading.Lock()


@functools.cache
def _metal_available() -> bool:
    try:
        import mlx.core as mx

        mx.eval(mx.zeros(1) + 1)  # a Metal that cannot evaluate must fall back to torch
    except Exception:  # noqa: BLE001 - any import or Metal failure means "use torch"
        return False
    return True


class _MlxProbe:
    def __call__(self) -> bool:
        if os.environ.get("GROUNDLY_RAG_ENGINE") == "torch":
            return False
        return _metal_available()

    def cache_clear(self) -> None:
        _metal_available.cache_clear()


mlx_available = _MlxProbe()


def pack_groups(lens: list[int], budget: int = PACK_TOKENS) -> list[list[int]]:
    """Consecutive indices grouped so each group's total length stays within `budget`;
    an input longer than the budget runs alone."""
    out: list[list[int]] = []
    total = 0
    for i, n in enumerate(lens):
        if out and total + n <= budget:
            out[-1].append(i)
            total += n
        else:
            out.append([i])
            total = n
    return out


def _starts(lens: list[int]) -> list[int]:
    return [int(s) for s in np.cumsum([0, *lens[:-1]])]


def _linear(w: dict, x, p: str):
    import mlx.core as mx

    return mx.addmm(w[p + ".bias"], x, w[p + ".weight"].T)


def _gather_words(word_emb, ids):
    import mlx.core as mx

    if isinstance(word_emb, np.ndarray):
        return mx.array(np.asarray(word_emb[np.asarray(ids, dtype=np.int32)], dtype=np.float16))
    return word_emb[mx.array(ids)]


def _encode_layers(
    w: dict,
    x,
    heads: int,
    batch_shape: tuple[int, int],
    out_shape: tuple[int, ...],
    mask,
):
    import mlx.core as mx
    from mlx import nn

    b_dim, seq_dim = batch_shape
    hidden = w["embeddings.word_embeddings.weight"].shape[1]
    head_dim = hidden // heads
    layers = sum(1 for k in w if k.endswith(".attention.self.query.weight"))

    def ln(t, p):
        return mx.fast.layer_norm(t, w[p + ".weight"], w[p + ".bias"], 1e-5)

    def split(t):
        return t.reshape(b_dim, seq_dim, heads, head_dim).transpose(0, 2, 1, 3)

    x = ln(x, "embeddings.LayerNorm")
    for layer in range(layers):
        p = f"encoder.layer.{layer}"
        q, k, v = (
            split(_linear(w, x, f"{p}.attention.self.{t}")) for t in ("query", "key", "value")
        )
        att = mx.fast.scaled_dot_product_attention(q, k, v, scale=head_dim**-0.5, mask=mask)
        att = att.transpose(0, 2, 1, 3).reshape(*out_shape)
        x = ln(
            _linear(w, att, f"{p}.attention.output.dense") + x, f"{p}.attention.output.LayerNorm"
        )
        h = nn.gelu(_linear(w, x, f"{p}.intermediate.dense"))
        x = ln(_linear(w, h, f"{p}.output.dense") + x, f"{p}.output.LayerNorm")
    return x


def forward(weights: dict, ids: list[int], lens: list[int], heads: int = 16):
    """[sum(lens), hidden] hidden states for inputs packed end to end."""
    import mlx.core as mx

    w = weights
    n = len(ids)
    hidden = w["embeddings.word_embeddings.weight"].shape[1]
    pos = mx.array([p for length in lens for p in range(2, length + 2)])  # padding_idx + 1 on
    mask = None
    if len(lens) > 1:
        seg = mx.array([s for s, length in enumerate(lens) for _ in range(length)])
        mask = (seg[:, None] == seg[None, :])[None, None]
    emb = (
        _gather_words(w["embeddings.word_embeddings.weight"], ids)
        + w["embeddings.position_embeddings.weight"][pos]
        + w["embeddings.token_type_embeddings.weight"][0]
    )
    return _encode_layers(w, emb, heads, (1, n), (n, hidden), mask)


def forward_padded(weights: dict, ids_batch: list[list[int]], heads: int = 16):
    """[B, hidden] CLS hidden states for right-padded sequences under a key-padding mask."""
    import mlx.core as mx

    w = weights
    b = len(ids_batch)
    lens_list = [len(seq) for seq in ids_batch]
    l_max = max(lens_list)
    hidden = w["embeddings.word_embeddings.weight"].shape[1]

    pad_np = np.ones((b, l_max), dtype=np.int32)
    for idx, seq in enumerate(ids_batch):
        pad_np[idx, : len(seq)] = seq

    lens = mx.array(lens_list, dtype=mx.int32)
    ar = mx.arange(l_max, dtype=mx.int32)[None, :]
    valid = ar < lens[:, None]
    pos = mx.where(valid, ar + 2, 1)
    mask = None if all(n == l_max for n in lens_list) else valid[:, None, None, :]
    emb = (
        _gather_words(w["embeddings.word_embeddings.weight"], pad_np)
        + w["embeddings.position_embeddings.weight"][pos]
        + w["embeddings.token_type_embeddings.weight"][0]
    )
    return _encode_layers(w, emb, heads, (b, l_max), (b, l_max, hidden), mask)[:, 0, :]


def _mmap_word_embeddings(path: Path, key: str) -> np.ndarray | None:
    """Map `key` directly inside a .safetensors file so the vocab stays off Metal GPU RAM."""
    with path.open("rb") as fh:
        header_len = struct.unpack("<Q", fh.read(8))[0]
        header = json.loads(fh.read(header_len))
    meta = header.get(key)
    if not meta:
        return None
    dtype = _SAFETENSORS_DTYPES.get(meta.get("dtype"))
    if dtype is None:
        return None
    start, end = meta["data_offsets"]
    shape = tuple(meta["shape"])
    if end - start != math.prod(shape) * np.dtype(dtype).itemsize:
        return None
    return np.memmap(path, dtype=dtype, mode="r", offset=8 + header_len + start, shape=shape)


def _load(path: Path, prefix: str = "") -> dict:
    """f16 weights with `prefix` stripped; position-id buffers are skipped (positions are
    computed) and word_embeddings is memory-mapped from the .safetensors file."""
    import mlx.core as mx

    emb_key = f"{prefix}embeddings.word_embeddings.weight"
    word_mmap = _mmap_word_embeddings(path, emb_key)
    with _FORWARD_LOCK:  # the eval shares MLX's stream with every running forward
        loaded = mx.load(str(path))
        assert isinstance(loaded, dict)  # a .safetensors file always loads as a dict
        w: dict = {
            k.removeprefix(prefix): v.astype(mx.float16)
            for k, v in loaded.items()
            if not k.endswith("position_ids") and (word_mmap is None or k != emb_key)
        }
        mx.eval(list(w.values()))
    if word_mmap is not None:
        w["embeddings.word_embeddings.weight"] = word_mmap
    return w


def _tokenizer(path: Path, max_tokens: int | None):
    from tokenizers import Tokenizer

    tok = Tokenizer.from_file(str(path))
    tok.no_padding()
    if max_tokens is None:
        tok.no_truncation()
    else:
        tok.enable_truncation(max_tokens)
    return tok


def rerank_ids(tok, query: str, passage: str) -> list[int]:
    """FlagReranker's pair input: the query cut to RERANK_QUERY_MAX_TOKENS, then
    `<s> q </s></s> p </s>` with only the passage cut to fit RERANK_MAX_TOKENS."""
    q = tok.encode(query, add_special_tokens=False).ids[:RERANK_QUERY_MAX_TOKENS]
    p = tok.encode(passage, add_special_tokens=False).ids[: RERANK_MAX_TOKENS - 4 - len(q)]
    return [CLS_ID, *q, SEP_ID, SEP_ID, *p, SEP_ID]


class MlxBgeM3:
    """Duck-types FlagEmbedding's `BGEM3FlagModel.encode`; packing replaces `batch_size`."""

    def __init__(self, model_dir: Path, tokenizer_json: Path) -> None:
        import mlx.core as mx

        with _FORWARD_LOCK:
            mx.set_cache_limit(CACHE_LIMIT_BYTES)
        self._w = _load(model_dir / "model.safetensors")
        head = _load(model_dir / "sparse_linear.safetensors")
        self._sparse_w, self._sparse_b = head["weight"], head["bias"]
        self._tok = _tokenizer(tokenizer_json, EMBED_MAX_TOKENS)

    def encode(
        self, texts, batch_size: int = 1, return_dense: bool = True, return_sparse: bool = True
    ):
        import mlx.core as mx
        from mlx import nn

        # rstrip: transformers' bge-m3 tokenizer (what FlagEmbedding runs) emits no token for
        # trailing whitespace, where the raw tokenizer.json emits "▁" before </s>
        ids = [e.ids for e in self._tok.encode_batch([t.rstrip() for t in texts])] if texts else []
        dense = np.zeros(
            (len(ids), self._w["embeddings.word_embeddings.weight"].shape[1]), np.float32
        )
        sparse: list[dict[int, float]] = []
        for group in pack_groups([len(i) for i in ids]):
            lens = [len(ids[i]) for i in group]
            starts = _starts(lens)
            with _FORWARD_LOCK:
                x = forward(self._w, [t for i in group for t in ids[i]], lens)
                cls = x[mx.array(starts)].astype(mx.float32)
                sp = nn.relu(mx.addmm(self._sparse_b, x, self._sparse_w.T)).astype(mx.float32)
                mx.eval(cls, sp)
                cls_np, sp_np = np.array(cls), np.array(sp)[:, 0]
            for k, i in enumerate(group):
                dense[i] = cls_np[k] / np.linalg.norm(cls_np[k])
                seg_ids = np.asarray(ids[i], dtype=np.int32)
                seg_sp = sp_np[starts[k] : starts[k] + lens[k]]
                keep = (seg_sp > 0.0) & (seg_ids > 3)
                weights: dict[int, float] = {}
                for tid, wt in zip(seg_ids[keep].tolist(), seg_sp[keep].tolist(), strict=True):
                    if wt > weights.get(tid, 0.0):
                        weights[tid] = wt
                sparse.append(weights)
        return {"dense_vecs": dense, "lexical_weights": sparse}


class MlxReranker:
    """Duck-types FlagEmbedding's `FlagReranker.compute_score`: raw logits, one per pair."""

    def __init__(self, model_dir: Path, tokenizer_json: Path | None = None) -> None:
        import mlx.core as mx

        with _FORWARD_LOCK:
            mx.set_cache_limit(CACHE_LIMIT_BYTES)
        self._w = _load(model_dir / "model.safetensors", "roberta.")
        self._tok = _tokenizer(tokenizer_json or (model_dir / "tokenizer.json"), None)

    def compute_score(self, pairs, batch_size: int = 1) -> list[float]:
        import mlx.core as mx

        if not pairs:
            return []
        pairs_list = list(pairs)
        unique_queries = list(dict.fromkeys(q for q, _ in pairs_list))
        q_enc = self._tok.encode_batch(unique_queries, add_special_tokens=False)
        q_map = {
            q: enc.ids[:RERANK_QUERY_MAX_TOKENS]
            for q, enc in zip(unique_queries, q_enc, strict=True)
        }
        p_enc = self._tok.encode_batch([p for _, p in pairs_list], add_special_tokens=False)
        ids = [
            [
                CLS_ID,
                *(q_ids := q_map[q]),
                SEP_ID,
                SEP_ID,
                *enc.ids[: RERANK_MAX_TOKENS - 4 - len(q_ids)],
                SEP_ID,
            ]
            for (q, _), enc in zip(pairs_list, p_enc, strict=True)
        ]
        micro_batch = RERANK_SEARCH_BATCH if len(pairs_list) <= 32 else RERANK_GATE_BATCH
        order = sorted(range(len(ids)), key=lambda idx: len(ids[idx]))
        scores = [0.0] * len(ids)
        for pos in range(0, len(order), micro_batch):
            batch_idx = order[pos : pos + micro_batch]
            with _FORWARD_LOCK:
                cls = forward_padded(self._w, [ids[i] for i in batch_idx])
                h = mx.tanh(_linear(self._w, cls, "classifier.dense"))
                s = _linear(self._w, h, "classifier.out_proj").astype(mx.float32)
                mx.eval(s)
                batch_scores = np.array(s)[:, 0].tolist()
            for orig_idx, val in zip(batch_idx, batch_scores, strict=True):
                scores[orig_idx] = val
        return scores
