"""One generated course through a real engine's model, for each engine's test."""

import hashlib
import json
import shutil
import socket
import threading
from pathlib import Path

import httpx
import pypdfium2
from groundly_rag.app import create_app
from groundly_rag.embedder import HashEmbedder
from groundly_rag.models.store import default_store
from groundly_rag.reranker import OverlapReranker
from PIL import Image, ImageDraw, ImageFont

HEADING = "Memory Paging"
PARAGRAPH = "The operating system keeps a page table for every running process."
CELLS = [["Policy", "Faults"], ["Optimal", "seven | eight"], ["Clock", "twelve"]]
NOTE = "A semaphore counts the threads that may enter."


def _page(lines: list[tuple[str, int]], table: list[list[str]] | None = None) -> Image.Image:
    """An A4 page at 100 dpi: each line in its size, then a ruled table."""
    image = Image.new("RGB", (827, 1169), "white")
    draw = ImageDraw.Draw(image)
    y = 90
    for text, size in lines:
        draw.text((70, y), text, fill="black", font=ImageFont.load_default(size))
        y += size * 3
    font = ImageFont.load_default(20)
    for row in table or []:
        for column, text in enumerate(row):
            x = 70 + column * 300
            draw.rectangle((x, y, x + 300, y + 50), outline="black", width=2)
            draw.text((x + 15, y + 12), text, fill="black", font=font)
        y += 50
    return image


def _recording_proxy() -> tuple[socket.socket, list[bytes]]:
    """A local socket that notes what connects to it, and answers nothing."""
    server = socket.create_server(("127.0.0.1", 0))
    seen: list[bytes] = []

    def accept() -> None:
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return
            connection.settimeout(5)
            try:
                seen.append(connection.recv(200))
            except OSError:
                seen.append(b"")
            connection.close()

    threading.Thread(target=accept, daemon=True).start()
    return server, seen


async def reads_a_generated_file(
    engine: str, cached: Path, docling_models: Path, tmp_path: Path, monkeypatch
) -> None:
    """The preset `engine`, through RAG and its extraction child, with no way out."""
    home = tmp_path / "home"
    models = default_store(home)
    for folder in (cached, docling_models):
        # a model lives at <name>/<revision folder>
        shutil.copytree(folder, home / "models" / folder.parent.name / folder.name)

    course = tmp_path / "course"
    course.mkdir()
    # the second page is blank: a model invents a text for such a page when it is asked
    _page([(HEADING, 34), (PARAGRAPH, 20)]).save(
        course / "a.pdf",
        save_all=True,
        append_images=[_page([]), _page([], CELLS)],
        resolution=100,
    )
    _page([(NOTE, 20)]).save(course / "b.png")
    assert len(pypdfium2.PdfDocument(course / "a.pdf")) == 3
    files = [
        {
            "source": "lec",
            "path": str(course / name),
            "relative_path": name,
            "sha256": hashlib.sha256((course / name).read_bytes()).hexdigest(),
        }
        for name in ("a.pdf", "b.png")
    ]

    server, seen = _recording_proxy()
    proxy = f"http://127.0.0.1:{server.getsockname()[1]}"
    for name in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
        monkeypatch.setenv(name, proxy)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    app = create_app(
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        models=models,
        all_presets=True,
    )
    named = {"subject": "s", "representation": engine}
    with server:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://rag",
            headers={"Authorization": "Bearer t"},
            timeout=None,
        ) as client:
            reply = await client.post(
                "/index", json={**named, "operation": "op-00001", "files": files}
            )
            assert reply.status_code == 200, reply.text
            *outcomes, done = [json.loads(line) for line in reply.text.splitlines()]
            assert done == {"done": True, "cancelled": False}
            assert [(o["status"], o["pages"]) for o in outcomes] == [
                ("indexed", 3),
                ("indexed", 1),
            ], outcomes
            reply = await client.post("/search", json={**named, "query": "page table"})
            assert reply.status_code == 200, reply.text
    hits = reply.json()["hits"]
    held: dict[tuple[str, int], str] = {}
    for hit in hits:
        at = (hit["relative_path"], hit["page"])
        held[at] = f"{held.get(at, '')} {hit['heading_path'] or ''} {hit['text']}".casefold()
    assert set(held) == {("a.pdf", 1), ("a.pdf", 3), ("b.png", 1)}
    for at, words in (
        (("a.pdf", 1), ("paging", "page table", "running process")),
        (("a.pdf", 3), ("policy", "optimal", "twelve")),
        (("b.png", 1), ("semaphore", "threads")),
    ):
        assert all(word in held[at] for word in words), (at, held[at])
    # one table, with its rows and cells
    [table] = [h["text"] for h in hits if (h["relative_path"], h["page"]) == ("a.pdf", 3)]
    assert table == "\n".join("\t".join(row) for row in CELLS)
    assert not [h["text"] for h in hits if "<|" in h["text"]]
    assert seen == []
