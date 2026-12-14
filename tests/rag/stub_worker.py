"""A stand-in for `extract_worker --serve`: speaks its line protocol and acts on the input
file's name, so the parent's session handling is tested without loading any model."""

import json
import os
import sys
import time
from pathlib import Path

from groundly_rag.document import Block, Locator, Page
from groundly_rag.document_io import _parse_key, write_document
from groundly_rag.lifeline import parent_requests


def page(n: int) -> None:
    sys.stdout.write(json.dumps({"page": n}) + "\n")
    sys.stdout.flush()


for line in parent_requests(sys.stdin):
    req = json.loads(line)
    name = Path(req["in"]).name
    reader = req.get("reader", "docling")
    is_preview = bool(req.get("preview"))
    is_document = req.get("mode") == "document"
    pages = req.get("pages")
    out_path = Path(req["out"])

    if name.startswith("badstdout"):
        sys.stdout.write("{not-json\n")
        sys.stdout.flush()
        continue

    if reader != "docling":
        print(f"unknown reader {reader!r}", file=sys.stderr, flush=True)
        status = "error"
    elif name.startswith("legacy"):
        chunk = {"text": str(os.getpid()), "heading_path": None, "page": 1, "token_count": 1}
        out_path.write_text(json.dumps({"pages": 1, "chunks": [chunk]}))
        sys.stdout.write(json.dumps({"status": "ok"}) + "\n")
        sys.stdout.flush()
        continue
    else:
        if name.startswith("slowpages"):
            for n in pages or (1, 2, 3):
                time.sleep(0.6)
                page(n)
        if name.startswith("pagehang"):
            page(pages[0] if pages else 1)
            time.sleep(60)
        if name.startswith("pagedie"):
            with open(req["in"] + ".seen", "a") as seen:
                seen.write("request\n")
            page(pages[0] if pages else 1)
            os._exit(9)
        if name.startswith("crash"):
            print("Segmentation fault in parser", file=sys.stderr, flush=True)
            os._exit(9)
        if name.startswith("hang"):
            time.sleep(60)
        if name.startswith("unavail"):
            print("rapidocr model missing", file=sys.stderr, flush=True)
            status = "model_unavailable"
        elif name.startswith("toolarge"):
            print("image exceeds 100 megapixels", file=sys.stderr, flush=True)
            status = "input_too_large"
        elif name.startswith("notext"):
            status = "no_text"
        elif name.startswith("badjson"):
            out_path.write_text("{not valid json")
            status = "ok"
        elif name.startswith("oversizejson"):
            payload = {
                "pages": [
                    {"page": 1, "text": "x" * 2048, "chunks": [], "heading_context_complete": True}
                ]
                if is_preview
                else 1,
                "chunks": [{"text": "x" * 2048, "heading_path": None, "page": 1, "token_count": 1}],
            }
            if is_preview:
                payload["text"] = "x" * 2048
                payload["heading_context_complete"] = True
            out_path.write_text(json.dumps(payload))
            status = "ok"
        elif name.startswith("missingout"):
            out_path.unlink(missing_ok=True)
            status = "ok"
        elif name.startswith("badshape"):
            if is_preview:
                bad_payload = {
                    "pages": [
                        {
                            "page": pages[0] if pages else 1,
                            "text": "x",
                            "chunks": [
                                {"text": "x", "heading_path": None, "page": 0, "token_count": -1}
                            ],
                            "heading_context_complete": True,
                        }
                    ],
                    "text": "x",
                    "chunks": [],
                    "heading_context_complete": True,
                }
            else:
                bad_payload = {
                    "pages": 1,
                    "chunks": [{"text": "x", "heading_path": None, "page": 0, "token_count": -1}],
                }
            out_path.write_text(json.dumps(bad_payload))
            status = "ok"
        elif is_document:
            doc_key = _parse_key(req["key"])
            if name.startswith("emptymiddle"):
                doc_pages = [
                    Page(
                        ordinal=0,
                        physical_page=1,
                        blocks=(
                            Block(
                                kind="paragraph",
                                text=f"page 1 ({os.getpid()})",
                                heading_path=(),
                                order=0,
                                locator=Locator(page=1),
                            ),
                        ),
                    ),
                    Page(ordinal=1, physical_page=2, blocks=()),
                    Page(
                        ordinal=2,
                        physical_page=3,
                        blocks=(
                            Block(
                                kind="paragraph",
                                text=f"page 3 ({os.getpid()})",
                                heading_path=(),
                                order=0,
                                locator=Locator(page=3),
                            ),
                        ),
                    ),
                ]
                for p in doc_pages:
                    page(p.physical_page)
            elif name.startswith("slowpages"):
                doc_pages = [
                    Page(
                        ordinal=idx,
                        physical_page=n,
                        blocks=(
                            Block(
                                kind="paragraph",
                                text=str(os.getpid()),
                                heading_path=(),
                                order=0,
                                locator=Locator(page=n),
                            ),
                        ),
                    )
                    for idx, n in enumerate(pages or (1, 2, 3))
                ]
            elif Path(req["in"]).suffix.lower() in {".pdf", ".png", ".jpg", ".tif"}:
                page(1)
                doc_pages = [
                    Page(
                        ordinal=0,
                        physical_page=1,
                        blocks=(
                            Block(
                                kind="paragraph",
                                text=str(os.getpid()),
                                heading_path=(),
                                order=0,
                                locator=Locator(page=1),
                            ),
                        ),
                    )
                ]
            else:
                text = (
                    os.environ.get("GROUNDLY_MAX_PAGES", "")
                    if name.startswith("env")
                    else str(os.getpid())
                )
                doc_pages = [
                    Page(
                        ordinal=0,
                        physical_page=None,
                        blocks=(
                            Block(
                                kind="text",
                                text=text,
                                heading_path=(),
                                order=0,
                                locator=Locator(page=None, char_start=0, char_end=len(text)),
                            ),
                        ),
                    )
                ]
            with out_path.open("wb") as f:
                write_document(f, doc_key, doc_pages)
            status = "ok"
        elif is_preview:
            assert isinstance(pages, list) and pages
            complete = pages[0] == 1
            heading = "Intro" if complete else None
            page_records = []
            flat_chunks = []
            for n in pages:
                page(n)
                text = f"page {n} ({os.getpid()})"
                chunk = {
                    "text": f"{heading}\n{text}" if heading else text,
                    "heading_path": heading,
                    "page": n,
                    "token_count": 2,
                }
                flat_chunks.append(chunk)
                page_records.append(
                    {
                        "page": n,
                        "text": text,
                        "chunks": [chunk],
                        "heading_context_complete": complete,
                    }
                )
            out_path.write_text(
                json.dumps(
                    {
                        "pages": page_records,
                        "text": "\n\n".join(p["text"] for p in page_records),
                        "chunks": flat_chunks,
                        "heading_context_complete": complete,
                    }
                )
            )
            status = "ok"
        else:
            text = (
                os.environ.get("GROUNDLY_MAX_PAGES", "") if name.startswith("env") else os.getpid()
            )
            chunk = {"text": str(text), "heading_path": None, "page": 1, "token_count": 1}
            out_path.write_text(json.dumps({"pages": 1, "chunks": [chunk]}))
            status = "ok"

    reply: dict[str, object] = {"status": status}
    if "v" in req:
        reply["v"] = req["v"]
    sys.stdout.write(json.dumps(reply) + "\n")
    sys.stdout.flush()
    if name.startswith("bye"):
        os._exit(0)
    if name.startswith("die"):
        os._exit(9)
