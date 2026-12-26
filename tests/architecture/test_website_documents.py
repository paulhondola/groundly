"""The documents `llms.txt` links are in the repository."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]
# On main, as raw text, so an agent gets the document and not GitHub's page around it.
RAW = "https://raw.githubusercontent.com/paulhondola/groundly/main/"


def test_every_document_llms_txt_links_exists() -> None:
    links = re.findall(r"\]\(([^)]*)\)", (ROOT / "web/static/llms.txt").read_text("utf-8"))
    documents = [link.removeprefix(RAW) for link in links if link.startswith(RAW)]
    assert documents
    for document in documents:
        assert (ROOT / document).is_file(), document
