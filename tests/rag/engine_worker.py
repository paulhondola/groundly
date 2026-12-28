"""Stands in for the extraction child: the real line protocol, and one more engine's reader.

A PDF's own name says how that reader behaves; any other name reads like `ok`. Given a file as
its argument, it writes there the number of every page the reader is asked for."""

import os
import sys
from pathlib import Path

from docling_core.types.doc import BoundingBox, DocItemLabel, DoclingDocument, ProvenanceItem, Size
from groundly_rag.extraction.extract_worker import Reader, serve_stdio
from groundly_rag.extraction.failures import EngineUnavailable, PageFailed

WORDS = ("alpha", "bravo", "charlie")
CAUSES = {
    "limit-2": "Throwaway reached its output limit, probably by repeating itself",
    "silent-2": "Throwaway gave no answer",
    "error-2": "Throwaway failed: the answer broke off",
}


def read_pages(path: Path, pages: list[int] | None, ocr_lang: str | None):
    assert pages is not None, "the worker counts the pages of an engine's file"
    behavior = path.stem
    for n in pages:
        if sys.argv[1:]:
            with open(sys.argv[1], "a") as asked:
                asked.write(f"{n}\n")
        if behavior == "short" and n == 3:
            continue
        if n == 2:
            if behavior in CAUSES:
                raise PageFailed(n, CAUSES[behavior])
            if behavior == "gpu-2":
                raise EngineUnavailable("the GPU failed while Throwaway read page 2")
            if behavior == "abort-2":
                os.abort()
        doc = DoclingDocument(name="page")
        doc.add_page(page_no=1, size=Size(width=100, height=100))
        if not (behavior == "empty-2" and n == 2):
            text = f"throwaway {WORDS[(n - 1) % len(WORDS)]}"
            if behavior == "model":
                text = f"throwaway {os.environ.get('GROUNDLY_ENGINE_MODEL')}"
            where = ProvenanceItem(
                page_no=1, bbox=BoundingBox(l=0, t=0, r=10, b=10), charspan=(0, len(text))
            )
            doc.add_text(label=DocItemLabel.TEXT, text=text, prov=where)
        yield n, doc


serve_stdio(readers={"throwaway": Reader(read_pages, counted=True)})
