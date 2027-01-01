"""The accuracy benchmark's measures, its search for source files and its result, on made-up text
and generated pages."""

import hashlib
import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from bench.accuracy import run as accuracy
from bench.accuracy.score import PageScore, interval, score, words
from tests.presets import THROWAWAY

FIXTURE = Path(__file__).parents[1] / "fixtures" / "corpus" / "Lectures" / "01-processes.pdf"


def _values(found: PageScore) -> tuple[float, float, float, float]:
    return found.f1, found.precision, found.recall, found.pair_f1


def test_a_word_is_three_letters_or_more():
    assert words("anii 2024 ab") == ["anii"]
    assert words(
        "**Gru**pa a1b2 `cod` <!-- image --> [vezi](https://exemplu.test/pagina) | x_yz |"
    ) == [
        "grupa",
        "cod",
        "vezi",
    ]


def test_cedilla_letters_equal_comma_below_ones():
    assert words("Şcoală Ţară \u015fi") == words("Școală Țară și")
    assert words("Şcoală Ţară") == ["școală", "țară"]
    assert words("S\u0327coala\u0306") == ["școală"]  # decomposed
    assert score("aşa ţine", "așa ține").romanian == (2, 2)


def test_an_extra_word_lowers_precision_and_not_recall():
    found = score("unu doi trei", "unu doi trei patru")
    assert (found.precision, found.recall) == (0.75, 1.0)
    assert found.f1 == pytest.approx(6 / 7)
    assert found.pair_f1 == pytest.approx(0.8)  # 2 of 3 pairs read, both of the reference


def test_a_missing_word_lowers_recall_and_not_precision():
    found = score("unu doi trei patru", "unu doi trei")
    assert (found.precision, found.recall) == (1.0, 0.75)
    assert found.f1 == pytest.approx(6 / 7)


def test_swapped_words_change_only_pairs():
    assert _values(score("unu doi trei", "doi unu trei")) == (1.0, 1.0, 1.0, 0.0)


def test_words_count_as_often_as_they_occur():
    found = score("masă masă casă", "masă casă casă")
    assert found.recall == pytest.approx(2 / 3)
    assert found.romanian == (2, 3)


def test_a_failed_page_scores_nothing():
    for reference in ("apă rece", ""):
        assert _values(score(reference, None)) == (0.0, 0.0, 0.0, 0.0)
    assert score("apă rece vânt", None).romanian == (0, 2)


def test_empty_sides():
    assert _values(score("", "")) == (1.0, 1.0, 1.0, 1.0)
    assert _values(score("unu doi", "")) == (0.0, 0.0, 0.0, 0.0)
    assert _values(score("", "unu doi")) == (0.0, 0.0, 0.0, 0.0)
    assert score("unu", "unu").pair_f1 == 1.0  # neither side has a pair


def test_the_interval_of_equal_and_of_balanced_differences():
    assert interval([0.25] * 50) == (0.25, 0.25, 0.25)
    mean, low, high = interval([-0.2, -0.1, 0.1, 0.2] * 12)
    assert mean == pytest.approx(0.0)
    assert low < 0 < high


def test_source_files_are_found_by_checksum(tmp_path):
    (tmp_path / "deeper").mkdir()
    (tmp_path / "deeper" / "renamed.bin").write_text("unu")
    wanted = hashlib.sha256(b"unu").hexdigest()
    rows = [{"render_of": {"sha256": wanted}}]
    assert accuracy.find_sources(rows, tmp_path) == {wanted: tmp_path / "deeper" / "renamed.bin"}
    rows.append({"render_of": {"sha256": "0" * 64}})
    with pytest.raises(SystemExit) as refused:
        accuracy.find_sources(rows, tmp_path)
    assert str(refused.value) == "1 of 2 source files are missing"


# Stands in for the extraction child: it reads made-up words off the first rendered page and fails the second.
WORKER = """
import json, sys
from pathlib import Path
from groundly_rag.document import Block, Locator, Page
from groundly_rag.document_io import _parse_key, write_document

for line in sys.stdin:
    req = json.loads(line)
    if Path(req["in"]).name == "3.png":
        print("secret-name broke", file=sys.stderr, flush=True)
        reply = {"status": "error"}
    else:
        block = Block(kind="paragraph", text="madeupword process", heading_path=(), order=0,
                      locator=Locator(page=1))
        with open(req["out"], "wb") as out:
            write_document(out, _parse_key(req["key"]), [Page(0, 1, (block,))])
        reply = {"status": "ok", "v": req["v"]}
    print(json.dumps(reply), flush=True)
"""


def test_a_run_writes_scores_and_no_text_name_or_path(tmp_path, monkeypatch):
    monkeypatch.setattr(accuracy, "RESULTS_DIR", tmp_path / "results")
    sources = tmp_path / "sources"
    sources.mkdir()
    shutil.copy(FIXTURE, sources / "other-name.pdf")
    of = {"sha256": hashlib.sha256(FIXTURE.read_bytes()).hexdigest(), "path_hint": "hint.pdf"}
    manifest = tmp_path / "manifest.json"
    rows = [{"source": "pdf"}] + [
        {"source": "rendered", "lang": "en", "render_of": {**of, "page": page}} for page in (1, 2)
    ]
    manifest.write_text(json.dumps({"pages": rows}))
    worker = tmp_path / "worker.py"
    worker.write_text(WORKER)

    path = accuracy.run(sources, ["docling"], manifest, [sys.executable, str(worker)])

    assert path.name.endswith("-accuracy.json")
    written = path.read_text()
    for hidden in ("madeupword", "program", "other-name", "hint.pdf", "secret-name", str(tmp_path)):
        assert hidden not in written
    result = json.loads(written)
    english = result["engines"]["docling"]["languages"]["en"]
    assert (english["pages"], english["failed_pages"], english["failed"]) == (2, 1, {"other": 1})
    assert (english["pages_at_limit"], english["empty_pages"]) == (0, 0)
    assert "difference" not in english
    assert [page["number"] for page in result["pages"]] == [2, 3]
    first, second = (page["scores"]["docling"] for page in result["pages"])
    assert first["f1"] > 0 and second["f1"] == 0
    assert result["engines"]["docling"]["version"].endswith("+groundly.2")


def _two_pages(tmp_path: Path, monkeypatch, broken: str) -> Path:
    """A run over two pages whose child reports, for the picture `broken`, that no model loads."""
    monkeypatch.setattr(accuracy, "RESULTS_DIR", tmp_path / "results")
    of = {"sha256": hashlib.sha256(FIXTURE.read_bytes()).hexdigest()}
    manifest = tmp_path / "manifest.json"
    rows = [{"source": "rendered", "lang": "en", "render_of": {**of, "page": n}} for n in (1, 2)]
    manifest.write_text(json.dumps({"pages": rows}))
    worker = tmp_path / "worker.py"
    worker.write_text(
        WORKER.replace('"3.png"', f'"{broken}"').replace('"error"', '"model_unavailable"')
    )
    return accuracy.run(FIXTURE.parent, ["docling"], manifest, [sys.executable, str(worker)])


def test_an_engine_that_never_read_a_page_stops_the_run(tmp_path, monkeypatch):
    with pytest.raises(SystemExit, match="nothing is measured"):
        _two_pages(tmp_path, monkeypatch, "1.png")
    assert not (tmp_path / "results").exists()


def test_a_later_fault_of_the_computer_is_a_failed_page(tmp_path, monkeypatch):
    result = json.loads(_two_pages(tmp_path, monkeypatch, "2.png").read_text())
    english = result["engines"]["docling"]["languages"]["en"]
    assert (english["failed_pages"], english["failed"]) == (1, {"computer": 1})


def test_another_engine_is_compared_with_docling_page_by_page():
    def reading(read, kind=None):
        return accuracy.PageRead(score("unu doi trei patru", read), kind, 2.0)

    docling = [reading("unu doi"), reading("unu doi trei patru")]
    other = [reading("unu doi"), reading("", "no text")]
    found = accuracy.summary(other, docling)
    assert (found["failed_pages"], found["empty_pages"]) == (0, 1)
    assert found["difference"]["mean"] == pytest.approx(-0.5)
    same = accuracy.summary(docling, docling)["difference"]
    assert same["verdict"] == "not distinguishable on 2 pages"
    worse = accuracy.summary([reading(None, "output limit")] * 2, docling)
    assert worse["difference"]["verdict"] is None
    assert (worse["failed_pages"], worse["pages_at_limit"]) == (2, 2)


def test_an_unknown_engine_is_refused_before_anything_is_read(tmp_path):
    with pytest.raises(SystemExit):
        accuracy.main(["--sources", str(tmp_path), "--engine", "other"])


def test_an_engine_that_cant_run_is_refused_before_anything_is_fetched(tmp_path, monkeypatch):
    engine = replace(THROWAWAY, model="granite", cannot_run=lambda: "not part of this install")
    monkeypatch.setitem(accuracy.ENGINES, "throwaway", engine)
    monkeypatch.setattr(accuracy, "_extractor", lambda *_: pytest.fail("a model was fetched"))
    with pytest.raises(SystemExit, match="^not part of this install$"):
        accuracy.main(["--sources", str(tmp_path), "--engine", "docling", "--engine", "throwaway"])


def test_another_engine_reads_under_its_own_key(tmp_path, monkeypatch):
    engine = replace(THROWAWAY, model="granite")
    monkeypatch.setitem(accuracy.ENGINES, "throwaway", engine)
    monkeypatch.setattr(accuracy, "RESULTS_DIR", tmp_path / "results")
    of = {"sha256": hashlib.sha256(FIXTURE.read_bytes()).hexdigest()}
    manifest = tmp_path / "manifest.json"
    rows = [{"source": "rendered", "lang": "en", "render_of": {**of, "page": 1}}]
    manifest.write_text(json.dumps({"pages": rows}))
    worker = tmp_path / "worker.py"
    worker.write_text(WORKER)

    argv = [sys.executable, str(worker)]
    path = accuracy.run(FIXTURE.parent, ["throwaway", "docling"], manifest, argv)

    found = json.loads(path.read_text())["engines"]
    assert found["throwaway"]["version"] == "1"
    [(repo, _)] = found["throwaway"]["settings"]["model_revisions"].items()
    assert repo.startswith("ibm-granite/granite-docling-258M")
    assert "difference" in found["throwaway"]["languages"]["en"]
    assert "difference" not in found["docling"]["languages"]["en"]


def test_an_engines_child_gets_its_model_folder(tmp_path, monkeypatch):
    engine = replace(THROWAWAY, model="granite")
    monkeypatch.setitem(accuracy.ENGINES, "throwaway", engine)
    store = SimpleNamespace(path=lambda name: tmp_path / name)
    monkeypatch.setattr(accuracy, "default_store", lambda _: store)
    monkeypatch.setattr(accuracy, "engine_model", lambda of: tmp_path / of.model)
    made = []
    monkeypatch.setattr(accuracy, "SubprocessExtractor", lambda **kwargs: made.append(kwargs))

    accuracy._extractor("throwaway", None)
    accuracy._extractor("docling", None)

    mine, docling = made
    assert (mine["engine"], mine["engine_model"]) == (engine, tmp_path / "granite")
    assert mine["docling"] == tmp_path / "docling"
    assert (docling["engine"], docling["engine_model"]) == (None, None)


def test_a_run_without_docling_is_refused_before_anything_is_read(tmp_path, monkeypatch):
    monkeypatch.setitem(accuracy.ENGINES, "throwaway", THROWAWAY)
    with pytest.raises(SystemExit, match="`docling`"):
        accuracy.main(["--sources", str(tmp_path), "--engine", "throwaway"])


def test_readings_are_kept_when_a_computer_fault_follows_pages_at_the_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(accuracy, "RESULTS_DIR", tmp_path / "results")
    of = {"sha256": hashlib.sha256(FIXTURE.read_bytes()).hexdigest()}
    manifest = tmp_path / "manifest.json"
    rows = [{"source": "rendered", "lang": "en", "render_of": {**of, "page": n}} for n in (1, 2)]
    manifest.write_text(json.dumps({"pages": rows}))
    worker = tmp_path / "worker.py"
    worker.write_text(LIMIT_THEN_FAULT)

    path = accuracy.run(FIXTURE.parent, ["docling"], manifest, [sys.executable, str(worker)])

    english = json.loads(path.read_text())["engines"]["docling"]["languages"]["en"]
    assert english["failed"] == {"output limit": 1, "computer": 1}


# Its first page ends at the output limit, and the second finds no model.
LIMIT_THEN_FAULT = """
import json, sys
from pathlib import Path

for line in sys.stdin:
    first = Path(json.loads(line)["in"]).name == "1.png"
    if first:
        print("page 1: Granite reached its output limit", file=sys.stderr, flush=True)
    print(json.dumps({"status": "page_failed" if first else "model_unavailable"}), flush=True)
"""
