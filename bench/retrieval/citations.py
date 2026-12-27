"""How many citations of one index of `apd` the other one holds, found by their text."""

import contextlib
import json
import platform
import subprocess
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from groundly_contracts.rag import RagIndexRequest
from groundly_rag import citations
from groundly_rag.chunking import load_tokenizer
from groundly_rag.embedder import HashEmbedder
from groundly_rag.index_store import IndexStore
from groundly_rag.models.store import default_store
from groundly_rag.presets import PRESETS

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


def survival(held: Path, other: Path) -> dict[str, int]:
    """Look up every passage of the index.db `held` in the index.db `other`."""
    counts = dict.fromkeys(("passages", "found", "with_handle", "identical"), 0)
    with (
        contextlib.closing(IndexStore(held, read_only=True)) as mine,
        contextlib.closing(IndexStore(other, read_only=True)) as theirs,
    ):
        for file in mine.indexed():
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


def _build_both(corpus: Path) -> dict[str, object]:
    """`default` through Core, then `fixed` beside it in RAG, both in a temporary home."""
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
        fixed = next(p for p in PRESETS if p.name == "fixed")
        embedder = HashEmbedder()  # vectors play no part in a lookup by text
        outcomes = rebuild(
            home,
            RagIndexRequest(
                subject=SUBJECT,
                representation=fixed.name,
                operation=f"bench-citations-{int(time.time() * 1000)}",
                files=files,
            ),
            fixed.build(load_tokenizer(default_store(home).path("docling")), embedder),
            built_with=fixed.built_with,
            embedder=embedder,
        )
        if len(outcomes) != len(files) or any(o.status != "indexed" for o in outcomes):
            raise SystemExit("the fixed index does not hold every file of the default one")

        folder = home / "subjects" / SUBJECT / "representations"
        paths = {name: folder / name / "index.db" for name in ("default", "fixed")}
        return {
            "files": len(files),
            "cache_hits": sum(o.cache.hits for o in outcomes),
            "cache_misses": sum(o.cache.misses for o in outcomes),
            "built_with": {name: _index_facts(home, SUBJECT, name)[0] for name in paths},
            "default_in_fixed": survival(paths["default"], paths["fixed"]),
            "fixed_in_default": survival(paths["fixed"], paths["default"]),
        }


def main() -> None:
    digest = validate_corpus(DEFAULT_CORPUS)
    report = {
        "corpus_digest": digest,
        "platform": platform.platform(),
        **_build_both(DEFAULT_CORPUS),
    }
    text = json.dumps(report, indent=2)
    print(text)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (RESULTS_DIR / f"{stamp}-citations.json").write_text(text + "\n")
    counts = report["default_in_fixed"]
    assert isinstance(counts, dict)
    passages = counts["passages"]
    if not (
        passages
        and counts["found"] == passages
        and counts["with_handle"] / passages >= MIN_WITH_HANDLE
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
