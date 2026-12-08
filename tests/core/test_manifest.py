"""groundly/core/manifest.py: manifest.json field round-trips (docs/architecture/data-model.md)."""

import json
import os
import subprocess
import sys

import pytest
from pydantic import ValidationError

from groundly.core.manifest import Manifest, Ocr


def test_manifest_round_trips(tmp_path):
    manifest = Manifest.new("apd")
    path = tmp_path / "manifest.json"
    manifest.save(path)

    assert Manifest.load(path) == manifest


def test_manifest_from_before_the_graph_was_dropped_still_parses(tmp_path):
    # older manifests carry a graphrag block; it is ignored, not rejected
    old = {
        "format_version": 1,
        "subject": "apd",
        "embedding": {},
        "graphrag": {"version": "3.1.0", "extraction_model": "m", "corpus_hash": "deadbeef"},
        "chunking": {},
        "ocr": {},
        "counts": {},
        "tool_version": "0.1.0",
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(old))

    loaded = Manifest.load(path)
    assert loaded.subject == "apd"
    assert "graphrag" not in loaded.model_dump()


def test_title_round_trips_as_utf8_whatever_the_locale(tmp_path):
    """Bundles parse manifests as UTF-8, so a locale-encoded file would not import elsewhere."""
    path = tmp_path / "manifest.json"
    title = "Paraleli și Distribuiți"
    # ascii(): a C locale on Linux cannot decode non-ASCII in the -c argument itself.
    code = (
        "import sys; from pathlib import Path; from groundly.core.manifest import Manifest;"
        f"p = Path(sys.argv[1]); Manifest(subject='s', title={title!a}).save(p);"
        f"assert Manifest.load(p).title == {title!a}"
    )
    env = {**os.environ, "LC_ALL": "C", "PYTHONCOERCECLOCALE": "0", "PYTHONUTF8": "0"}
    result = subprocess.run(
        [sys.executable, "-c", code, str(path)],
        check=False,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert title in path.read_bytes().decode("utf-8")


@pytest.mark.parametrize("lang", ["ro", "en", "ch_doc", "chinese_cht", "pt-BR"])
def test_ocr_lang_accepts_language_names(lang):
    assert Ocr(lang=[lang]).lang == [lang]


@pytest.mark.parametrize(
    "lang", ["", "\x1b[31mred", "[/nosuch]", "-c", "two words", "ro\n", "../ro", "x" * 33]
)
def test_ocr_lang_refuses_anything_but_a_bare_name(lang):
    with pytest.raises(ValidationError):
        Ocr(lang=[lang])


def test_manifest_new_records_default_reader_and_keeps_format_version():
    manifest = Manifest.new("apd")
    assert manifest.format_version == 1
    assert manifest.reader == "docling"


def test_unprovenanced_manifest_defaults_reader_to_none():
    loaded = Manifest.model_validate_json('{"format_version": 1, "subject": "apd"}')
    assert loaded.format_version == 1
    assert loaded.reader is None


def test_index_compatibility_compares_only_indexing_identity():
    from groundly.core.manifest import Chunking, Embedding, index_compatibility

    base = Manifest.new("apd")
    assert index_compatibility(base, Manifest.new("apd")) == "reuse"

    edited = base.model_copy(
        update={
            "subject": "other",
            "title": "Parallel Systems",
            "tool_version": "9.9.9",
            "counts": base.counts.model_copy(update={"materials": 42, "chunks": 300}),
        }
    )
    assert index_compatibility(base, edited) == "reuse"

    unprovenanced = Manifest(subject="apd", reader=None)
    assert index_compatibility(unprovenanced, Manifest.new("apd")) == "reuse"
    assert index_compatibility(unprovenanced, Manifest(subject="apd", reader="other")) == "extract"
    assert (
        index_compatibility(Manifest(subject="apd", reader="other"), Manifest.new("apd"))
        == "extract"
    )
    assert index_compatibility(base, Manifest.new("apd", reader="other")) == "extract"

    assert index_compatibility(base, base.model_copy(update={"ocr": Ocr(lang=["ro"])})) == "extract"
    assert (
        index_compatibility(base, base.model_copy(update={"ocr": Ocr(engine="tesseract")}))
        == "extract"
    )
    assert (
        index_compatibility(base, base.model_copy(update={"chunking": Chunking(max_tokens=256)}))
        == "chunk"
    )
    assert (
        index_compatibility(
            base, base.model_copy(update={"chunking": Chunking(strategy="other", overlap=32)})
        )
        == "chunk"
    )
    assert (
        index_compatibility(
            base, base.model_copy(update={"embedding": Embedding(hf_revision="stale-rev")})
        )
        == "embed"
    )
    assert (
        index_compatibility(
            base, base.model_copy(update={"embedding": Embedding(model="other/model", dim=768)})
        )
        == "embed"
    )

    # Earliest affected stage wins: extract < chunk < embed
    all_changed = base.model_copy(
        update={
            "ocr": Ocr(lang=["ro"]),
            "chunking": Chunking(max_tokens=256),
            "embedding": Embedding(hf_revision="stale"),
        }
    )
    assert index_compatibility(base, all_changed) == "extract"
    chunk_and_embed = base.model_copy(
        update={
            "chunking": Chunking(max_tokens=256),
            "embedding": Embedding(hf_revision="stale"),
        }
    )
    assert index_compatibility(base, chunk_and_embed) == "chunk"


def test_resolve_ocr_lang_uses_trusted_or_compatible_existing_defaults():
    from groundly.core.manifest import resolve_ocr_lang

    ro_docling = Manifest.new("apd").model_copy(update={"ocr": Ocr(lang=["ro"])})
    assert resolve_ocr_lang(ro_docling, None) == "ro"
    assert resolve_ocr_lang(ro_docling, "en") == "en"

    unprovenanced_ro = Manifest(subject="apd", reader=None, ocr=Ocr(lang=["ro"]))
    assert resolve_ocr_lang(unprovenanced_ro, None) == "ro"

    foreign_reader = Manifest(subject="apd", reader="mineru", ocr=Ocr(lang=["ro"]))
    assert resolve_ocr_lang(foreign_reader, None) is None

    foreign_engine = Manifest.new("apd").model_copy(
        update={"ocr": Ocr(engine="tesseract", lang=["ro"])}
    )
    assert resolve_ocr_lang(foreign_engine, None) is None

    with pytest.raises(ValidationError):
        Manifest(subject="apd", title="bad\nline")
    with pytest.raises(ValueError, match="invalid OCR language"):
        resolve_ocr_lang(ro_docling, "[/nosuch]")
