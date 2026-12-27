"""The `.groundly/ignore` file of a source: which paths its rules leave out, and which files are
refused. Runs on Windows too."""

import errno
import os
import sqlite3
import time
import unicodedata
from pathlib import Path

import pytest
from fastmcp import Client
from groundly_server.modules.indexing import IgnoreRulesFaulty, application
from groundly_server.modules.indexing.application import check_rules, read_rules
from groundly_server.modules.indexing.domain import MAX_RULES_BYTES, parse_rules

from tests.conftest import indexed


def _nfd(text: str) -> str:
    return unicodedata.normalize("NFD", text)


@pytest.mark.parametrize(
    ("rules", "path", "left_out"),
    [
        ("*.pdf", "a.pdf", True),
        ("*.pdf", "b/c/a.pdf", True),
        ("*.pdf", "a.md", False),
        ("*.PDF", "a.pdf", False),
        ("/a.pdf", "a.pdf", True),
        ("/a.pdf", "b/a.pdf", False),
        ("lab/", "lab", False),
        ("lab/", "lab/a.pdf", True),
        ("lab/", "b/lab/a.pdf", True),
        ("lab/notes", "lab/notes", True),
        ("lab/notes", "b/lab/notes", False),
        ("**/tmp", "tmp", True),
        ("**/tmp", "a/b/tmp", True),
        ("a/**", "a", False),
        ("a/**", "a/b/c.pdf", True),
        ("a/**/b", "a/b", True),
        ("a/**/b", "a/x/y/b", True),
        ("a/**/b", "c/a/b", False),
        ("*\n!*/\n!*.pdf", "a.pdf", False),
        ("*\n!*/\n!*.pdf", "b/c/a.pdf", False),
        ("*\n!*/\n!*.pdf", "b/a.md", True),
        ("a/**\n!a/a.pdf", "a/a.pdf", False),
        ("a/**\n!a/a.pdf", "a/b.pdf", True),
        ("lab[!1]", "lab2", True),
        ("lab[!1]", "lab1", False),
        ("lab[^1]", "lab2", True),
        ("lab[^1]", "lab1", False),
        ("[a-c]?.txt", "b1.txt", True),
        ("[a-c]?.txt", "d1.txt", False),
        ("[a-c]?.txt", "b.txt", False),
        ("\\#x", "#x", True),
        ("\\!x", "!x", True),
        ("x\\ ", "x ", True),
        ("x\\ ", "x", False),
        ("x   ", "x", True),
        ("# a.pdf\n\n", "a.pdf", False),
        ("# a.pdf\n\n", "# a.pdf", False),
        # A folder that is left out is not entered, so nothing inside it comes back.
        ("lab/\n!lab/a.pdf", "lab/a.pdf", True),
        ("cărți/", "cărți/a.pdf", True),
        ("cărți/", _nfd("cărți/a.pdf"), True),
        (_nfd("cărți/"), "cărți/a.pdf", True),
        ("ș*.pdf", "ș1.pdf", True),
        ("ș*.pdf", _nfd("ș1.pdf"), True),
        ("\ufeffa.pdf\r\nb.pdf\r\n", "a.pdf", True),
        ("\ufeffa.pdf\r\nb.pdf\r\n", "b.pdf", True),
    ],
)
def test_rules_decide_as_git_does(rules: str, path: str, left_out: bool):
    parsed, faults = parse_rules(rules.encode())
    assert faults == [] and parsed is not None
    assert parsed.covers(path) is left_out


@pytest.mark.parametrize(
    ("pattern", "path"),
    [
        ("*a*a*a*a*a*a*b", "a" * 200),
        ("**/a/**/a/**/a/**/a/**/a/x", "a/" * 100 + "y"),
    ],
)
def test_a_hostile_pattern_answers_within_a_second(pattern: str, path: str):
    started = time.monotonic()
    parsed, _ = parse_rules(pattern.encode())
    assert parsed is not None and not parsed.covers(path)
    assert time.monotonic() - started < 1


@pytest.mark.parametrize(
    ("pattern", "fix"),
    [
        ("secret[[:digit:]]", "write [0-9]"),
        ("secret[b", "add ]"),
        ("secret[z-a]", "swap its two ends"),
        ("secret//b", "write a single /"),
        ("secret\\", "remove it, or write \\\\"),
        ("!", "remove it"),
        ("/", "remove it"),
    ],
)
def test_each_pattern_fault_names_its_line_and_the_fix(pattern: str, fix: str):
    parsed, faults = parse_rules(f"good.pdf\n{pattern}\n".encode())
    assert parsed is None
    [fault] = faults
    assert fault.startswith("line 2: ") and fix in fault and "secret" not in fault


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("this platform does not let the test make a link")


def _lock(path: Path) -> None:
    path.chmod(0)
    if os.access(path, os.R_OK):
        path.chmod(0o700)
        pytest.skip("this platform or user can read a locked path")


def _write(root: Path, raw: bytes = b"a.pdf\n") -> Path:
    (root / ".groundly").mkdir(parents=True, exist_ok=True)
    (root / ".groundly" / "ignore").write_bytes(raw)
    return root


def _fault(root: Path) -> str:
    rules, [fault] = read_rules(root)
    assert rules is None
    return fault


def test_each_file_fault_names_the_file(tmp_path: Path):
    path = tmp_path / ".groundly" / "ignore"
    assert read_rules(_write(tmp_path, b"a" * MAX_RULES_BYTES))[1] == []
    _write(tmp_path, b"a" * (MAX_RULES_BYTES + 1))
    assert _fault(tmp_path) == f"{path} is over 64 KB — shorten it"
    _write(tmp_path, "a.pdf\n".encode("utf-16"))
    assert _fault(tmp_path) == f"{path}, line 1: not UTF-8 — save the file as UTF-8"
    _write(tmp_path, b"ok\nok\na[b\n")
    assert _fault(tmp_path).startswith(f"{path}, line 3: ")


def test_a_folder_in_the_files_place_is_refused(tmp_path: Path):
    path = tmp_path / ".groundly" / "ignore"
    path.mkdir(parents=True)
    assert _fault(tmp_path) == f"{path} is not a text file — replace it with one"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes here")
def test_a_pipe_is_refused_without_being_opened(tmp_path: Path):
    (tmp_path / ".groundly").mkdir()
    path = tmp_path / ".groundly" / "ignore"
    os.mkfifo(path)
    assert _fault(tmp_path) == f"{path} is not a text file — replace it with one"


def test_a_file_where_the_folder_should_be_is_refused(tmp_path: Path):
    (tmp_path / ".groundly").write_bytes(b"")
    expected = f"{tmp_path / '.groundly'} is not a folder — rename or remove it"
    assert _fault(tmp_path) == expected


def test_a_linked_rules_file_is_refused(tmp_path: Path):
    (tmp_path / ".groundly").mkdir()
    (tmp_path / "rules").write_bytes(b"a.pdf\n")
    path = tmp_path / ".groundly" / "ignore"
    _symlink(path, tmp_path / "rules")
    assert _fault(tmp_path) == f"{path} is a link — replace it with a file"


def test_a_linked_rules_folder_is_refused(tmp_path: Path):
    _write(tmp_path / "other")
    (tmp_path / "s").mkdir()
    _symlink(tmp_path / "s" / ".groundly", tmp_path / "other" / ".groundly")
    expected = f"{tmp_path / 's' / '.groundly'} is a link — replace it with a folder"
    assert _fault(tmp_path / "s") == expected


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
def test_a_junction_counts_as_a_link(tmp_path: Path):
    import _winapi

    _write(tmp_path / "other")
    (tmp_path / "s").mkdir()
    _winapi.CreateJunction(str(tmp_path / "other" / ".groundly"), str(tmp_path / "s" / ".groundly"))
    expected = f"{tmp_path / 's' / '.groundly'} is a link — replace it with a folder"
    assert _fault(tmp_path / "s") == expected


@pytest.mark.skipif(os.name != "nt", reason="junctions are a Windows feature")
def test_the_walk_never_follows_a_junction(tmp_path: Path):
    import _winapi

    root = tmp_path.resolve()
    (root / "real").mkdir()
    (root / "real" / "a.md").write_text("a")
    _winapi.CreateJunction(str(root / "real"), str(root / "junction"))
    rules, _ = parse_rules(b"junction/\n")
    walk = application.walk_source(root, rules)
    assert walk is not None
    assert list(walk.files) == ["real/a.md"]
    # `junction/` names folders only, and a link to one is not a folder.
    assert walk.symlinks == ["junction"]


def test_a_locked_file_is_a_fault(tmp_path: Path):
    path = _write(tmp_path) / ".groundly" / "ignore"
    _lock(path)
    try:
        fault = _fault(tmp_path)
    finally:
        path.chmod(0o600)
    assert fault.startswith(f"{path} cannot be read: ")
    assert fault.endswith(" — check its permissions")


def test_an_unreadable_file_never_means_no_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    path = _write(tmp_path) / ".groundly" / "ignore"

    def refuse(*_args: object, **_kwargs: object) -> int:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "open", refuse)
    expected = f"{path} cannot be read: Permission denied — check its permissions"
    assert _fault(tmp_path) == expected


def test_no_file_means_no_rules(tmp_path: Path):
    assert read_rules(tmp_path) == (None, [])
    (tmp_path / ".groundly").mkdir()
    assert read_rules(tmp_path) == (None, [])


def test_the_rules_keep_the_bytes_that_were_checked(tmp_path: Path):
    raw = b"\xef\xbb\xbfa.pdf\r\n"
    rules = check_rules({"s": _write(tmp_path, raw)})["s"]
    assert rules is not None and rules.raw == raw and rules.ignores("a.pdf", False)


def test_faults_of_all_sources_are_in_one_line(tmp_path: Path):
    folders = {
        "a": _write(tmp_path / "a", b"[b\n" * 6),
        "b": _write(tmp_path / "b", b"[b\n" * 6),
    }
    with pytest.raises(IgnoreRulesFaulty) as raised:
        check_rules(folders)
    text = str(raised.value)
    assert "\n" not in text and text.endswith("; and 2 more")
    assert text.count(str(folders["a"] / ".groundly" / "ignore")) == 6
    assert text.count(str(folders["b"] / ".groundly" / "ignore")) == 4


def test_a_folder_that_cannot_be_reached_is_left_out(tmp_path: Path):
    (tmp_path / "plain").mkdir()
    (tmp_path / "file").write_bytes(b"")
    folders = {name: tmp_path / name for name in ("plain", "file", "gone")}
    assert check_rules(folders) == {"plain": None}


def test_a_folder_that_leads_elsewhere_is_left_out(tmp_path: Path):
    _write(tmp_path / "real", b"[b\n")
    _symlink(tmp_path / "linked", tmp_path / "real")
    assert check_rules({"s": tmp_path / "linked"}) == {}


@pytest.mark.parametrize("mode", [0o000, 0o600])
def test_a_folder_that_cannot_be_listed_or_entered_is_left_out(tmp_path: Path, mode: int):
    root = _write(tmp_path / "s", b"[b\n")
    root.chmod(mode)
    try:
        if os.access(root, os.X_OK):
            pytest.skip("this platform or user can enter a locked folder")
        assert check_rules({"s": root}) == {}
    finally:
        root.chmod(0o700)


def test_a_folder_gone_while_its_rules_were_read_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root = _write(tmp_path / "s")
    real = application.read_rules

    def unplug(folder: Path):
        folder.rename(tmp_path / "away")
        return real(folder)

    monkeypatch.setattr(application, "read_rules", unplug)
    assert check_rules({"s": root}) == {}


# Plain text: the cases below are about the scan, not the parser.
_CITED = "zebrafish quorum ledger harmonica lantern"
_WORDS = {"a.txt": "pelican abacus marigold tundra", "b.txt": _CITED, "c.txt": "quokka marmalade"}


async def _mapped(app, client, tmp_path: Path, **index) -> Path:
    """Subject `demo` over a folder of three files, with a topic that cites b.md."""
    folder = tmp_path / "corpus"
    folder.mkdir()
    for name, words in _WORDS.items():
        (folder / name).write_text(f"# {name[0]}\n\n{words}\n")
    await indexed(client, "demo", path=str(folder), **index)
    async with Client(app.state.mcp) as mcp:
        tree = [{"title": "zebrafish quorum ledger", "summary": _CITED}]
        r = await mcp.call_tool("submit_tree", {"subject": "demo", "tree": tree})
        assert r.structured_content["accepted"], r.structured_content
    return folder


async def _kept(client, tmp_path: Path):
    """The rows, the passages and the state of the topic's evidence."""
    subject = tmp_path / "home" / "subjects" / "demo"
    found = []
    for db, tables in (("subject.db", ("materials", "index_outcomes")), ("index.db", ("chunks",))):
        conn = sqlite3.connect(next(subject.rglob(db)))
        found += [conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in tables]
        conn.close()
    tree = (await client.get("/api/subjects/demo/tree")).json()
    return found, [s["state"] for s in tree["topics"][0]["sources"]]


@pytest.mark.parametrize("when", ["walk", "walk, empty folder left", "stat", "hash"])
async def test_a_source_unplugged_during_a_scan_loses_nothing(core, tmp_path, monkeypatch, when):
    app, client = core
    folder = await _mapped(app, client, tmp_path)
    before = await _kept(client, tmp_path)
    assert before[1] == ["current"]
    away = tmp_path / "away"

    def unplug():
        if not away.exists():
            folder.rename(away)
            if when == "walk, empty folder left":
                folder.mkdir()

    with monkeypatch.context() as patched:
        if when == "walk, empty folder left":  # only the device tells the two folders apart
            look = application._folder

            def on_another_device(root):
                st = look(root)
                if st is None or not away.exists() or root != folder.resolve():
                    return st
                return os.stat_result((*st[:2], st.st_dev + 1, *st[3:10]))

            patched.setattr(application, "_folder", on_another_device)
        if when == "stat":  # after the walk looked at the file
            resolve = Path.resolve

            def resolving(path, strict=False):
                if path.name == "b.txt":
                    unplug()
                return resolve(path, strict)

            patched.setattr(Path, "resolve", resolving)
        else:
            name = "digest" if when == "hash" else "DiskFile"
            real = getattr(application, name)
            if when == "hash":
                for file in folder.iterdir():
                    os.utime(file, (1, 1))  # a new time: the scan hashes the file again

            def unplugging(*args):
                unplug()
                return real(*args)

            patched.setattr(application, name, unplugging)
        job = await indexed(client, "demo")
    assert away.exists()
    assert (job["state"], job["items"], job["unavailable_sources"]) == ("succeeded", [], ["corpus"])
    assert await _kept(client, tmp_path) == before

    if folder.exists():
        folder.rmdir()
    away.rename(folder)
    job = await indexed(client, "demo")
    assert job["unavailable_sources"] == []
    assert [i["status"] for i in job["items"]] == ["unchanged"] * 3
    assert (await _kept(client, tmp_path))[1] == ["current"]


async def test_a_file_that_cannot_be_looked_at_keeps_its_evidence(core, tmp_path, monkeypatch):
    app, client = core
    folder = await _mapped(app, client, tmp_path)
    before = await _kept(client, tmp_path)
    assert before[1] == ["current"]
    cited, lstat = str(folder.resolve() / "b.txt"), os.lstat

    def failing(path, *args, **kwargs):
        if os.fspath(path) == cited:
            raise OSError(errno.EIO, os.strerror(errno.EIO))
        return lstat(path, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(os, "lstat", failing)
        job = await indexed(client, "demo")
    statuses = {i["relative_path"]: i["status"] for i in job["items"]}
    assert statuses == {"a.txt": "unchanged", "b.txt": "failed", "c.txt": "unchanged"}
    assert await _kept(client, tmp_path) == before


@pytest.mark.parametrize("copy", [False, True])
async def test_a_source_that_stays_is_scanned_as_it_is(core, tmp_path, copy):
    """A deleted file is missing, and neither the folder nor the copy that replaced another one
    counts as unplugged."""
    app, client = core
    mirror = {"copy": True} if copy else {}
    folder = await _mapped(app, client, tmp_path, **mirror)
    (folder / "a.txt").unlink()
    (folder / "c.txt").write_text("# c\n\nedited words\n")
    job = await indexed(client, "demo", **({"path": str(folder), **mirror} if copy else {}))
    assert job["unavailable_sources"] == []
    statuses = {i["relative_path"]: i["status"] for i in job["items"]}
    assert statuses == {"a.txt": "missing", "b.txt": "unchanged", "c.txt": "indexed"}


async def test_a_newly_ignored_file_reads_ignored(core, tmp_path):
    _app, client = core
    folder = tmp_path / "corpus"
    folder.mkdir()
    for name, words in _WORDS.items():
        (folder / name).write_text(f"# {name[0]}\n\n{words}\n")
    await indexed(client, "demo", path=str(folder))
    _write(folder, b"a.txt\n")
    (folder / "b.txt").unlink()
    job = await indexed(client, "demo")
    statuses = {i["relative_path"]: i["status"] for i in job["items"]}
    assert statuses == {"a.txt": "ignored", "b.txt": "missing", "c.txt": "unchanged"}
    job = await indexed(client, "demo")
    assert [i["relative_path"] for i in job["items"]] == ["c.txt"]
