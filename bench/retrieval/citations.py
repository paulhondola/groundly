"""How many citations of one index of `apd` another one holds, found by their text, and what the
extra embedding of `semantic` costs."""

import contextlib
import json
import platform
import subprocess
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from groundly_contracts.rag import RagFileOutcome, RagIndexRequest
from groundly_rag import citations
from groundly_rag.chunking import load_tokenizer
from groundly_rag.embedder import BgeM3, Embedder, Encoded, HashEmbedder
from groundly_rag.index_store import IndexStore
from groundly_rag.models.store import default_store
from groundly_rag.presets import PRESETS, Preset

from bench.retrieval.rebuild import rebuild
from bench.retrieval.run import (
    DEFAULT_CORPUS,
    RESULTS_DIR,
    SOURCE_NAME,
    SUBJECT,
    _groundly_executable,
    _index_facts,
    _prepare_models,
    _read_indexed_files,
    _start_and_prepare,
    _stop_server,
    _temporary_groundly_home,
    validate_corpus,
)

# The share of `default`'s passages that must have a handle in `fixed`.
MIN_WITH_HANDLE = 0.97


@dataclass(frozen=True, slots=True)
class _Cited:
    """A passage of one index as a current citation of its own page."""

    text: str
    page: int | None
    current: bool = True


def survival(held: Path, other: Path, suffixes: frozenset[str] | None = None) -> dict[str, int]:
    """Look up every passage of the index.db `held` in the index.db `other`; with `suffixes`,
    only those of files that end in one of them."""
    counts = dict.fromkeys(("passages", "found", "with_handle", "identical"), 0)
    with (
        contextlib.closing(IndexStore(held, read_only=True)) as mine,
        contextlib.closing(IndexStore(other, read_only=True)) as theirs,
    ):
        for file in mine.indexed():
            if suffixes is not None and Path(file.relative_path).suffix.lower() not in suffixes:
                continue
            key = (file.source, file.relative_path, file.sha256)
            passages = mine.file_passages(*key)
            places = citations.find(
                theirs.file_passages(*key), [_Cited(p.text, p.page) for p in passages]
            )
            for passage, place in zip(passages, places, strict=True):
                counts["passages"] += 1
                if place is None:
                    continue
                counts["found"] += 1
                if place.passage is not None:
                    counts["with_handle"] += 1
                    counts["identical"] += place.passage.text == passage.text
    return counts


class _Timed:
    """An embedder that counts what another one is given and how long it takes."""

    def __init__(self, inner: Embedder) -> None:
        self._inner = inner
        self.calls = self.texts = 0
        self.seconds = 0.0

    def encode(self, texts: list[str]) -> list[Encoded]:
        start = time.perf_counter()
        rows = self._inner.encode(texts)
        self.seconds += time.perf_counter() - start
        self.calls += 1
        self.texts += len(texts)
        return rows


def holds(report: dict[str, object]) -> bool:
    """Whether every text is found, and `fixed` also keeps enough of `default`'s handles."""
    rows = ("default_in_fixed", "default_in_semantic", "semantic_in_default")
    for name in rows:
        counts = report[name]
        assert isinstance(counts, dict)
        if not counts["passages"] or counts["found"] != counts["passages"]:
            return False
    fixed = report["default_in_fixed"]
    assert isinstance(fixed, dict)
    return fixed["with_handle"] / fixed["passages"] >= MIN_WITH_HANDLE


def _build_all(corpus: Path) -> dict[str, object]:
    """`default` through Core, then `fixed` and `semantic` beside it in RAG, all in a temporary
    home."""
    groundly_bin = _groundly_executable()
    with _temporary_groundly_home() as (home, env, port):
        _prepare_models(home)
        try:
            _start_and_prepare(groundly_bin, home, env, port)
            command = [groundly_bin, "index", SUBJECT, str(corpus.resolve())]
            command += ["--name", SOURCE_NAME, "--index", "default"]
            # Its progress names every file, and this benchmark prints counts only.
            if subprocess.run(command, env=env, check=False, capture_output=True).returncode:
                raise SystemExit("groundly index failed")
        finally:
            _stop_server(groundly_bin, env)

        files = _read_indexed_files(home / "subjects" / SUBJECT / "subject.db", corpus)
        presets = {p.name: p for p in PRESETS}
        tokenizer = load_tokenizer(default_store(home).path("docling"))

        def build(preset: Preset, splits: Embedder, passages: Embedder) -> list[RagFileOutcome]:
            return rebuild(
                home,
                RagIndexRequest(
                    subject=SUBJECT,
                    representation=preset.name,
                    operation=f"bench-citations-{int(time.time() * 1000)}",
                    files=files,
                ),
                preset.build(tokenizer, splits),
                built_with=preset.built_with,
                embedder=passages,
            )

        def complete(outcomes: list[RagFileOutcome]) -> bool:
            return len(outcomes) == len(files) and all(o.status == "indexed" for o in outcomes)

        stub = HashEmbedder()  # vectors play no part in a lookup by text
        outcomes = build(presets["fixed"], stub, stub)
        if not complete(outcomes):
            raise SystemExit("the fixed index does not hold every file of the default one")

        # `semantic` cuts by its vectors, so it needs the real model.
        model = BgeM3(default_store(home))
        splitting, passages = _Timed(model), _Timed(model)
        try:
            model.encode(["A short made-up sentence."])  # loading the model isn't timed
            semantic = build(presets["semantic"], splitting, passages)
        finally:
            model.unload()
        if not complete(semantic) or any(o.cache.misses for o in semantic):
            raise SystemExit("the semantic index does not hold every file of the default one")

        folder = home / "subjects" / SUBJECT / "representations"
        paths = {name: folder / name / "index.db" for name in ("default", "fixed", "semantic")}
        return {
            "files": len(files),
            "cache_hits": sum(o.cache.hits for o in outcomes),
            "cache_misses": sum(o.cache.misses for o in outcomes),
            "built_with": {name: _index_facts(home, SUBJECT, name)[0] for name in paths},
            "default_in_fixed": survival(paths["default"], paths["fixed"]),
            "fixed_in_default": survival(paths["fixed"], paths["default"]),
            "default_in_semantic": survival(paths["default"], paths["semantic"]),
            "semantic_in_default": survival(paths["semantic"], paths["default"]),
            "embedding": {
                "splitting": {
                    "units": splitting.texts,
                    "calls": splitting.calls,
                    "seconds": splitting.seconds,
                },
                "passages": {
                    "passages": passages.texts,
                    "calls": passages.calls,
                    "seconds": passages.seconds,
                },
            },
        }


def main() -> None:
    digest = validate_corpus(DEFAULT_CORPUS)
    report = {
        "corpus_digest": digest,
        "platform": platform.platform(),
        **_build_all(DEFAULT_CORPUS),
    }
    text = json.dumps(report, indent=2)
    print(text)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (RESULTS_DIR / f"{stamp}-citations.json").write_text(text + "\n")
    if not holds(report):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
