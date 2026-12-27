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
    pages = req.get("pages")
    out_path = Path(req["out"])

    if name.startswith("badstdout"):
        sys.stdout.write("{not-json\n")
        sys.stdout.flush()
        continue

    if reader != "docling":
        print(f"unknown reader {reader!r}", file=sys.stderr, flush=True)
        status = "error"
    elif req.get("mode") != "document":
        print(f"unsupported worker mode {req.get('mode')!r}", file=sys.stderr, flush=True)
        status = "error"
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
        else:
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
            elif name.startswith("slide"):
                page(1)
                title = Block(
                    kind="title",
                    text="Deadlocks",
                    heading_path=(),
                    order=0,
                    locator=Locator(page=1),
                )
                bullets = [
                    Block(
                        kind="list_item",
                        text=text,
                        heading_path=("Deadlocks",),
                        order=order,
                        locator=Locator(page=1),
                    )
                    for order, text in enumerate(("circular wait", "hold and wait"), 1)
                ]
                doc_pages = [Page(ordinal=0, physical_page=1, blocks=(title, *bullets))]
            elif not name.startswith("env") and Path(req["in"]).suffix.lower() in {
                ".pdf",
                ".png",
                ".jpg",
                ".tif",
            }:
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
                    # The file's own words, for a run that has to read them.
                    else Path(req["in"]).read_text()
                    if name.startswith("echo")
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

    reply: dict[str, object] = {"status": status}
    if "v" in req:
        reply["v"] = req["v"]
    sys.stdout.write(json.dumps(reply) + "\n")
    sys.stdout.flush()
    if name.startswith("bye"):
        os._exit(0)
    if name.startswith("die"):
        os._exit(9)
