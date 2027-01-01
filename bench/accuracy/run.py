"""How well each engine reads a picture of a page whose own text is known. The result holds scores
and settings: no text, file name or path.

    python -m bench.accuracy.run --sources FOLDER --engine docling
"""

import argparse
import hashlib
import json
import os
import tempfile
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean, median
from typing import Any

import pypdfium2
from groundly_contracts.rag import RagFile
from groundly_rag.document_io import read_document
from groundly_rag.embedding.mlx_xlmr import mlx_available
from groundly_rag.engines import ENGINES, Engine, model_revisions
from groundly_rag.extraction.extract import ExtractionFailure, ModelUnavailable, SubprocessExtractor
from groundly_rag.models.catalog import catalog
from groundly_rag.models.store import default_store
from groundly_rag.pipeline import _document_key

from bench.accuracy.score import RESAMPLES, SEED, PageScore, interval, score
from bench.prepared import failure_kinds
from bench.retrieval.run import (
    MODEL_CACHE,
    RESULTS_DIR,
    ROOT,
    MemorySampler,
    _git,
    _hardware_info,
    engine_model,
)

MANIFEST = ROOT / "bench" / "corpus" / "manifest.json"
RENDER_SCALE = 2


@dataclass(frozen=True)
class PageRead:
    score: PageScore
    failed: str | None  # the kind of cause; "no text" is an empty page and not a failed one
    seconds: float


def find_sources(rows: Sequence[dict], folder: Path) -> dict[str, Path]:
    """The file of each row's checksum, wherever it lies under `folder` and whatever its name."""
    wanted = {row["render_of"]["sha256"] for row in rows}
    found: dict[str, Path] = {}
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        with path.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        if digest in wanted:
            found.setdefault(digest, path)
    if len(found) < len(wanted):
        missing = len(wanted) - len(found)
        raise SystemExit(f"{missing} of {len(wanted)} source files are missing")
    return found


def _render(row: dict, source: Path, png: Path) -> str:
    """Writes the picture of the row's page and returns the text the PDF holds on it."""
    document = pypdfium2.PdfDocument(source)
    try:
        page = document[row["render_of"]["page"] - 1]
        page.render(scale=RENDER_SCALE).to_pil().convert("RGB").save(png)
        return page.get_textpage().get_text_range()
    finally:
        document.close()


def _names() -> tuple[str, ...]:
    """Docling, which is in no table, and every engine of RAG's."""
    return ("docling", *ENGINES)


def _extractor(name: str, argv: list[str] | None) -> SubprocessExtractor:
    """Made as RAG makes it. An `argv` stands in for the child, which then needs no model."""
    engine = ENGINES.get(name)  # None for Docling
    docling = model = None
    if argv is None:
        docling = default_store(MODEL_CACHE.parent).path("docling")
        model = engine_model(engine) if engine else None
    return SubprocessExtractor(argv=argv, docling=docling, engine=engine, engine_model=model)


def _read(
    extractor: SubprocessExtractor,
    engine: Engine | None,
    png: Path,
    reference: str,
    worked: bool,
) -> tuple[PageRead, Any]:
    """One page through the product's extraction, and the cache key it was read under. `worked`
    says that the engine has finished a page, read or failed."""
    file = RagFile(
        source="accuracy",
        path=str(png),
        relative_path=png.name,
        sha256=hashlib.sha256(png.read_bytes()).hexdigest(),
    )
    revisions = model_revisions(engine, catalog(mlx=mlx_available())) if engine else {}
    key = _document_key(file, png, extractor, engine=engine, revisions=revisions)
    output = png.with_suffix(".document")
    text, failed = None, None
    started = time.perf_counter()
    try:
        extractor.extract_document(png, key, output)
        seconds = time.perf_counter() - started
        with output.open("rb") as stream:
            pages = list(read_document(stream, expected=key))
        text = "\n".join(block.text for page in pages for block in page.blocks)
    except ModelUnavailable as exc:
        if not worked:  # zeros for every page would say nothing about the engine
            raise SystemExit(f"the engine can't run, so nothing is measured: {exc}") from None
        seconds = time.perf_counter() - started
        failed = "computer"
    except ExtractionFailure as exc:
        seconds = time.perf_counter() - started
        [failed] = failure_kinds([str(exc)])
        if failed == "no text":
            text = ""
    return PageRead(score(reference, text), failed, seconds), key


def summary(readings: list[PageRead], docling: list[PageRead] | None = None) -> dict[str, Any]:
    """The pages of one language. With Docling's readings of the same pages, in the same order,
    also the difference of the main measure."""
    scores = [r.score for r in readings]
    failed = Counter(r.failed for r in readings if r.failed)
    found: dict[str, Any] = {
        "pages": len(readings),
        **{
            name: fmean(getattr(s, name) for s in scores)
            for name in ("f1", "precision", "recall", "pair_f1")
        },
        "romanian_right": sum(s.romanian[0] for s in scores),
        "romanian_words": sum(s.romanian[1] for s in scores),
        "failed": dict(failed),
        "failed_pages": failed.total() - failed["no text"],
        "pages_at_limit": failed["output limit"],
        "empty_pages": failed["no text"],
        "median_seconds": median(r.seconds for r in readings),
    }
    if docling is not None:
        pairs = zip(readings, docling, strict=True)
        mean, low, high = interval([mine.score.f1 - theirs.score.f1 for mine, theirs in pairs])
        unclear = low <= 0 <= high
        found["difference"] = {
            "mean": mean,
            "low": low,
            "high": high,
            "verdict": f"not distinguishable on {len(readings)} pages" if unclear else None,
        }
    return found


def run(
    sources: Path,
    engines: Sequence[str],
    manifest: Path = MANIFEST,
    argv: list[str] | None = None,
) -> Path:
    if unknown := [name for name in engines if name not in _names()]:
        raise SystemExit(f"no such engine: {', '.join(unknown)}")
    if "docling" not in engines:
        raise SystemExit("every engine is compared with `docling`: name it too")
    # Before a model is fetched or a page read. A caller with its own `argv` needs no engine.
    for engine in (ENGINES[name] for name in engines if argv is None and name in ENGINES):
        if cause := engine.cannot_run():
            raise SystemExit(cause)
    # A page is known by its place in the manifest, counted from 1.
    rows = {
        number: row
        for number, row in enumerate(json.loads(manifest.read_text())["pages"], 1)
        if row["source"] == "rendered"
    }
    found = find_sources(list(rows.values()), sources)  # all of them, before a page is read
    languages = {
        lang: [number for number, row in rows.items() if row["lang"] == lang]
        for lang in sorted({row["lang"] for row in rows.values()})
    }
    readings: dict[str, dict[int, PageRead]] = {}
    report: dict[str, Any] = {}
    # Every engine's model is there before the first page, so a failed fetch loses no reading.
    extractors = {name: _extractor(name, argv) for name in engines}
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        references = {
            number: _render(row, found[row["render_of"]["sha256"]], folder / f"{number}.png")
            for number, row in rows.items()
        }
        for engine in engines:
            read = readings[engine] = {}
            peaks = {}
            with extractors[engine] as extractor:
                for lang, numbers in languages.items():
                    # This process and the extraction child under it.
                    sampler = MemorySampler(os.getpid())
                    sampler.start()
                    try:
                        for number in numbers:
                            png = folder / f"{number}.png"
                            read[number], key = _read(
                                extractor, ENGINES.get(engine), png, references[number], bool(read)
                            )
                    finally:
                        _, peaks[lang] = sampler.stop()
            report[engine] = {
                "version": key.adapter_version,
                "settings": {**key.settings, "model_revisions": dict(key.model_revisions)},
                "languages": {lang: {"peak_footprint_mb": peak} for lang, peak in peaks.items()},
            }
    for engine in engines:
        for lang, numbers in languages.items():
            report[engine]["languages"][lang].update(
                summary(
                    [readings[engine][n] for n in numbers],
                    None if engine == "docling" else [readings["docling"][n] for n in numbers],
                )
            )
    result = {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": _git("rev-parse", "HEAD"),
        "hardware": _hardware_info(),
        "settings": {"render_scale": RENDER_SCALE, "resamples": RESAMPLES, "seed": SEED},
        "engines": report,
        "pages": [
            {"number": n, "scores": {e: asdict(readings[e][n].score) for e in engines}}
            for n in rows
        ],
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = RESULTS_DIR / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-accuracy.json"
    path.write_text(json.dumps(result, indent=2) + "\n")
    return path


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--sources", type=Path, required=True, help="Folder of the source PDFs")
    parser.add_argument("--engine", action="append", required=True, choices=_names())
    args = parser.parse_args(argv)
    print(run(args.sources, args.engine))


if __name__ == "__main__":
    main()
