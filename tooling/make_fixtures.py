"""Generate the shared test corpus in tests/fixtures/corpus/.

Run from the repository root:

    uv run --no-project --with reportlab --with pillow python tooling/make_fixtures.py

The texts are fixed: tests/fixtures/corpus/expected.json and later phases' search tests
depend on them. PDFs are written uncompressed and with invariant metadata so the output is
byte-stable and their text layer is readable in the file.
"""

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

PDFS = {
    "Lectures/01-processes.pdf": [
        ("1 Processes", "A process is a program in execution with its own address space."),
        ("1.1 Scheduling", "Round-robin scheduling gives each process a fixed time quantum."),
        (
            "1.2 Deadlock",
            "Deadlock requires mutual exclusion, hold and wait, no preemption and circular wait.",
        ),
    ],
    "Lectures/02-memory.pdf": [
        (
            "2 Virtual memory",
            "A page fault occurs when a referenced page is not resident in physical memory.",
        ),
    ],
}
README = "# Lab 1 — Shell\n\nWrite a minimal shell that forks a child and calls execvp.\n"
SCAN_TEXT = "The clock algorithm approximates LRU page replacement."
PROBES = [
    {"query": "time quantum round-robin", "path": "Lectures/01-processes.pdf", "page": 2},
    {"query": "circular wait deadlock conditions", "path": "Lectures/01-processes.pdf", "page": 3},
    {"query": "page fault not resident", "path": "Lectures/02-memory.pdf", "page": 1},
    {"query": "fork execvp minimal shell", "path": "Labs/README.md", "page": None},
    {"query": "clock algorithm LRU", "path": "Labs/scan-clock.png", "page": 1},
]


def _pdf(path: Path, pages: list[tuple[str, str]]) -> None:
    canvas = Canvas(str(path), pagesize=A4, invariant=1, pageCompression=0)
    _, height = A4
    for heading, body in pages:
        canvas.setFont("Helvetica-Bold", 18)
        canvas.drawString(72, height - 96, heading)
        canvas.setFont("Helvetica", 11)
        canvas.drawString(72, height - 130, body)
        canvas.showPage()
    canvas.save()


def _scan(path: Path) -> None:
    image = Image.new("RGB", (1654, 2339), "white")
    ImageDraw.Draw(image).text(
        (150, 300), SCAN_TEXT, fill="black", font=ImageFont.load_default(size=48)
    )
    image.save(path)


def main(out: Path = Path("tests/fixtures/corpus")) -> None:
    for relative, pages in PDFS.items():
        (out / relative).parent.mkdir(parents=True, exist_ok=True)
        _pdf(out / relative, pages)
    (out / "Labs").mkdir(parents=True, exist_ok=True)
    (out / "Labs/README.md").write_text(README)
    _scan(out / "Labs/scan-clock.png")
    (out / "expected.json").write_text(json.dumps(PROBES, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
