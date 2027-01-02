"""The count of citations that another index of the same files holds."""

import json
import shutil
import sqlite3
from pathlib import Path

import pytest
from groundly_rag.chunking import FixedChunker
from groundly_rag.document import Block, Locator, Page
from groundly_rag.embedder import HashEmbedder
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.index_store import IndexStore
from groundly_rag.spool import serialize_source_spans

from bench import prepared
from bench.retrieval import citations, engines_citations
from bench.retrieval.citations import survival

SHA = "a" * 64
# The first page is one passage of the large windows and two of the small ones; the second is the
# same passage in both.
PAGES = ("abcdefghij klmnopqrst uvwxyz", "short")


class CharTokenizer:
    def token_offsets(self, text):
        return tuple((i, i + 1) for i in range(len(text)))

    def count_tokens(self, text):
        return len(text)


def _index(path: Path, size: int, pages: tuple[str, ...], extra: tuple[str, ...] = ()) -> Path:
    return _index_files(path, size, {"a.pdf": pages, "b.pdf": extra})


def _index_files(path: Path, size: int, files: dict[str, tuple[str, ...]]) -> Path:
    chunker = FixedChunker(CharTokenizer(), size=size, overlap=0)
    store = IndexStore(path)
    for name, texts in files.items():
        chunks = [
            chunk
            for number, text in enumerate(texts, 1)
            for chunk in chunker.chunks(
                Page(number - 1, number, (Block("paragraph", text, (), 0, Locator(page=number)),))
            )
        ]
        rows = [ChunkData(c.text, "", c.page, c.token_count) for c in chunks]
        store.replace_file("lec", name, SHA, rows, HashEmbedder().encode([c.text for c in chunks]))
        with store.conn:
            for chunk, (row,) in zip(
                chunks,
                store.conn.execute(
                    "SELECT id FROM chunks WHERE relative_path = ? ORDER BY id", (name,)
                ).fetchall(),
                strict=True,
            ):
                store.conn.execute(
                    "UPDATE chunks SET source_spans = ? WHERE id = ?",
                    (serialize_source_spans(chunk.source_spans), row),
                )
    store.close()
    return path


def test_survival_counts_what_the_other_index_holds(tmp_path: Path) -> None:
    large = _index(tmp_path / "default" / "index.db", 40, PAGES, ("only here",))
    small = _index(tmp_path / "fixed" / "index.db", 16, PAGES)

    # "only here" is in no other index; the long passage is found, but no one passage holds it.
    assert survival(large, small) == {"passages": 3, "found": 2, "with_handle": 1, "identical": 1}
    # Each half of the long passage is held by it, and isn't identical to it.
    assert survival(small, large) == {"passages": 3, "found": 3, "with_handle": 3, "identical": 1}


def test_the_timer_counts_calls_texts_and_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter((10.0, 12.0, 20.0, 20.5))
    monkeypatch.setattr(citations.time, "perf_counter", lambda: next(clock))
    seen: list[list[str]] = []
    rows = HashEmbedder().encode(["one", "two"])

    class Inner:
        def encode(self, texts):
            seen.append(texts)
            return rows

    timed = citations._Timed(Inner())
    first = ["one", "two"]

    assert timed.encode(first) is rows
    assert timed.encode(["three"]) is rows
    assert seen[0] is first and seen[1] == ["three"]
    assert (timed.calls, timed.texts, timed.seconds) == (2, 3, 2.5)


def _report(**changed: dict[str, int]) -> dict[str, object]:
    all_found = {"passages": 100, "found": 100, "with_handle": 100, "identical": 100}
    rows = ("default_in_fixed", "default_in_semantic", "semantic_in_default")
    return {name: {**all_found, **changed.get(name, {})} for name in rows}


def test_a_text_that_is_not_found_fails_the_run() -> None:
    assert citations.holds(_report())
    assert citations.holds(_report(default_in_fixed={"with_handle": 97}))
    assert not citations.holds(_report(default_in_fixed={"with_handle": 96}))
    assert not citations.holds(_report(default_in_fixed={"found": 99}))
    for name in ("default_in_semantic", "semantic_in_default"):
        assert citations.holds(_report(**{name: {"with_handle": 0}}))
        assert not citations.holds(_report(**{name: {"found": 99}}))
    for name in ("default_in_fixed", "default_in_semantic", "semantic_in_default"):
        empty = {"passages": 0, "found": 0, "with_handle": 0, "identical": 0}
        assert not citations.holds(_report(**{name: empty}))


def test_survival_counts_only_the_given_suffixes(tmp_path: Path) -> None:
    files = {"a.PDF": ("one",), "b.md": ("two",)}
    held = _index_files(tmp_path / "default" / "index.db", 40, files)
    other = _index_files(tmp_path / "other" / "index.db", 40, files)

    assert survival(held, other)["passages"] == 2
    assert survival(held, other, frozenset({".pdf"}))["passages"] == 1


def _saved_home(folder: Path, preset: str, files: dict[str, tuple[str, ...]]) -> Path:
    """A home whose rows are still in the `-wal` file and that has no `-shm` file, so that
    opening it in place would make one."""
    for course in prepared.COURSES:
        tail = Path("subjects", course, "representations", preset)
        built, saved = folder.with_name(f"{folder.name}-built") / tail, folder / tail
        IndexStore(built / "index.db").close()
        # While another connection is open, closing the writer leaves its rows in the `-wal`.
        holder = sqlite3.connect(built / "index.db")
        holder.execute("SELECT count(*) FROM files").fetchone()
        _index_files(built / "index.db", 40, files)
        saved.mkdir(parents=True)
        for name in ("index.db", "index.db-wal", "manifest.json"):
            shutil.copy(built / name, saved / name)
        holder.close()
        assert (saved / "index.db-wal").stat().st_size
    record = {"preset": preset, "code": prepared._code_digest(preset)}
    (folder / prepared.RECORD).write_text(json.dumps(record))
    return folder


def _state(folder: Path) -> dict[str, tuple[int, int]]:
    return {
        str(path): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in folder.rglob("*")
        if path.is_file()
    }


HELD = {"secretname.pdf": ("the hidden words",), "gone.pdf": ("unread",), "n.md": ("note",)}
ENGINE = {"secretname.pdf": ("the hidden words",), "n.md": ("note",)}
COUNTS = {"passages": 2, "found": 1, "with_handle": 1, "identical": 1, "in_missing_files": 1}


@pytest.fixture
def homes(tmp_path: Path) -> tuple[Path, Path]:
    return (
        _saved_home(tmp_path / "default", "default", HELD),
        _saved_home(tmp_path / "granite", "granite", ENGINE),
    )


def _run(homes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """The report the command writes."""
    default, granite = homes
    monkeypatch.setattr(engines_citations, "RESULTS_DIR", tmp_path / "results")
    engines_citations.main(["--default", str(default), "--other", f"granite={granite}"])
    (written,) = (tmp_path / "results").iterdir()
    return written.read_text()


def test_passages_of_a_missing_file_are_counted_apart(homes, tmp_path, monkeypatch) -> None:
    report = json.loads(_run(homes, tmp_path, monkeypatch))

    assert report["engines"] == {"granite": {"apd": COUNTS, "passc": COUNTS}}


def test_a_saved_home_is_not_changed(homes, tmp_path, monkeypatch) -> None:
    before = [_state(home) for home in homes]

    _run(homes, tmp_path, monkeypatch)

    assert [_state(home) for home in homes] == before


def test_the_report_names_no_file(homes, tmp_path, monkeypatch, capsys) -> None:
    written = _run(homes, tmp_path, monkeypatch)

    for text in (written, capsys.readouterr().out):
        assert text.strip()
        for private in ("secretname", "gone", "hidden words", "unread", str(tmp_path)):
            assert private not in text
