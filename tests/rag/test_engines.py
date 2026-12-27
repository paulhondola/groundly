"""Engines: which one reads a file, and what its extraction's cache key names."""

from pathlib import Path

import pytest
from groundly_contracts.rag import RagFile
from groundly_rag import pipeline
from groundly_rag.extraction.extract import SubprocessExtractor


@pytest.mark.parametrize(
    ("name", "digest"),
    [
        ("a.pdf", "2542b1007d88f4bc967d4b58c36ae64ea482bc991ee8e6221c7f763011405c8b"),
        ("a.png", "5487ba6788cc0e37ad3794b08ada9545a1cdadc0515cbe0a57c3b6e24171583a"),
        ("a.docx", "48e8c28cb6fe7ca1cf5aa9fa7c849d1d6eb8925ff20fe4fd8b2b1157c5fbeae3"),
        ("a.txt", "0b61d8f2d0d20d7ef665f3f2e98bba600e0c7a888e53c2eb9127252fd59e4637"),
    ],
)
def test_doclings_cache_keys_stay_the_same(monkeypatch, name, digest):
    """Never edit this: a changed digest means every course is read again."""
    monkeypatch.setattr(pipeline, "_adapter_version", lambda: "2.115.0+groundly.2")
    file = RagFile(source="lec", path=name, relative_path=name, sha256="0" * 64)
    key = pipeline._document_key(file, Path(name), SubprocessExtractor())
    assert key.digest() == digest
