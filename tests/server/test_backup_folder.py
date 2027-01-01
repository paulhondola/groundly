"""The folder a backup is written to: what is refused, and that no cut leaves half a file."""

import hashlib
import io
import json
import os
from pathlib import Path

import pytest
from groundly_server.modules.sharing import (
    MARKER,
    BackupFolderFailed,
    BackupFolderRefused,
    BackupList,
    BackupStopped,
    Found,
    NotABackup,
    OtherList,
    SourceGone,
    SourceUnreadable,
    adapters,
)
from groundly_server.modules.sharing.adapters import FolderBackups

AWAY = "the backup folder can't be reached"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tree(root: Path) -> dict[str, object]:
    """Every entry below `root`: a link by its target, a file by its bytes."""
    found: dict[str, object] = {}
    for folder, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(folder, name)
            key = str(path.relative_to(root))
            if path.is_symlink():
                found[key] = ("link", os.readlink(path))
            elif path.is_dir():
                found[key] = "folder"
            elif path.is_file():
                found[key] = path.read_bytes()
            else:
                found[key] = "special"
    return found


@pytest.fixture(params=[True, False], ids=["descriptors", "paths"])
def backups(request, monkeypatch) -> FolderBackups:
    monkeypatch.setattr(adapters, "_ANCHORED", request.param and adapters._ANCHORED)
    return FolderBackups()


@pytest.fixture
def folder(tmp_path: Path, backups: FolderBackups) -> Path:
    path = tmp_path / "backup"
    backups.prepare(path)
    return path


def never() -> bool:
    return False


def source(data: bytes):
    return lambda: io.BytesIO(data)


def store(backups: FolderBackups, folder: Path, data: bytes, **given) -> str:
    return backups.store(
        folder,
        "apd",
        given.get("digest", sha(data)),
        given.get("size", len(data)),
        given.get("opened", source(data)),
        given.get("stop", never),
        given.get("wrote", lambda written: None),
    )


def listed_raw() -> bytes:
    return json.dumps(
        {
            "subject": "apd",
            "title": None,
            "parts": ["materials", "map", "questions", "progress"],
            "files": [],
            "entries": [
                {"path": path, "sha256": sha(b""), "size": 0}
                for path in (
                    "map/topics.jsonl",
                    "map/evidence.jsonl",
                    "questions/questions.jsonl",
                    "questions/evidence.jsonl",
                    "progress/tests.jsonl",
                )
            ],
            "pin": None,
            "representation": "classic-rag",
            "representation_kind": None,
            "passages": 0,
            "topics": 0,
            "questions": 0,
            "tests": 0,
            "written_at": "2027-01-01T10:00:00+00:00",
            "groundly_version": "2.0.0",
            "format": 1,
        }
    ).encode()


@pytest.mark.parametrize(
    "case",
    [
        "relative",
        "nul",
        "file",
        "no parent",
        "home",
        "inside home",
        "around home",
        "a link into home",
        "linked",
        "inside linked",
        "around linked",
        "an unplugged linked folder",
        "not empty",
        "marker is a link",
        "marker is not readable",
        "marker is garbage",
        "marker of a later format",
        "cannot be listed",
    ],
)
def test_a_folder_is_refused_and_nothing_is_written(case, tmp_path, backups):
    home = tmp_path / "home"
    linked = tmp_path / "outer" / "Course"
    target = tmp_path / "target"
    for made in (home, linked, target):
        made.mkdir(parents=True)
    closed = [home, linked, tmp_path / "away" / "unplugged"]
    folder, cause = target, "outside it"
    match case:
        case "relative":
            folder, cause = Path("backup"), "absolute"
        case "nul":
            folder, cause = tmp_path / "a\0b", "not the path"
        case "file":
            folder, cause = tmp_path / "plain", "is a file"
            folder.write_text("x")
        case "no parent":
            folder, cause = tmp_path / "none" / "backup", "doesn't exist"
        case "home":
            folder = home
        case "inside home":
            folder = home / "backup"
        case "around home":
            folder = tmp_path
        case "a link into home":
            folder = tmp_path / "shortcut"
            folder.symlink_to(home)
        case "linked":
            folder = linked
        case "inside linked":
            folder = linked / "backup"
        case "around linked":
            folder = linked.parent
        case "an unplugged linked folder":
            (tmp_path / "away").mkdir()
            folder = tmp_path / "away" / "unplugged"
        case "not empty":
            (target / "notes.pdf").write_text("x")
            cause = "not empty"
        case "marker is a link":
            (tmp_path / "real").write_text('{"format": 1}')
            (target / MARKER).symlink_to(tmp_path / "real")
            cause = "is a link"
        case "marker is not readable":
            (target / MARKER).write_text('{"format": 1}')
            (target / MARKER).chmod(0)
            cause = "can't be read"
        case "marker is garbage":
            (target / MARKER).write_text("[" * 100_000)
            cause = "can't be read"
        case "marker of a later format":
            (target / MARKER).write_text('{"format": 2}')
            cause = "made by a later Groundly"
        case "cannot be listed":
            target.chmod(0o300)
            cause = "can't be read"
    if case in ("marker is not readable", "cannot be listed") and os.geteuid() == 0:
        pytest.skip("root reads everything")
    locked = case == "marker is not readable"

    def snapshot() -> dict[str, object]:
        for path, mode in ((target / MARKER, 0o600), (target, 0o700)):
            if case in ("marker is not readable", "cannot be listed") and path.exists():
                path.chmod(mode)
        found = tree(tmp_path)
        if locked:
            (target / MARKER).chmod(0)
        if case == "cannot be listed":
            target.chmod(0o300)
        return found

    before = snapshot()
    with pytest.raises(BackupFolderRefused, match=cause):
        backups.check(folder, closed)
    assert snapshot() == before
    target.chmod(0o700)


def test_another_spelling_of_the_case_is_refused(tmp_path, backups):
    home = tmp_path / "Home"
    home.mkdir()
    if not (tmp_path / "home").exists():
        pytest.skip("this disk tells the spellings apart")
    for folder in (tmp_path / "home", tmp_path / "home" / "backup"):
        with pytest.raises(BackupFolderRefused, match="outside it"):
            backups.check(folder, [home])
    assert list(home.iterdir()) == []


def test_an_empty_folder_and_a_cut_one_are_taken(tmp_path, backups):
    folder = tmp_path / "backup"
    assert backups.check(folder, [tmp_path / "home"]) == folder.resolve()
    assert not folder.exists()
    folder.mkdir()
    cut = folder / f".{MARKER}.{'a' * 32}.part"
    cut.write_text("{")
    (folder / ".DS_Store").write_text("x")
    (folder / ".notes.part").write_text("x")
    named = folder / f".{MARKER}.{'b' * 32}.part"
    named.mkdir()
    assert backups.check(folder, []) == folder.resolve()
    backups.prepare(folder)
    assert not cut.exists()
    assert (folder / ".notes.part").exists() and named.is_dir()
    assert json.loads((folder / MARKER).read_bytes()) == {"format": 1}
    assert (folder / MARKER).stat().st_mode & 0o777 == 0o600
    backups.prepare(folder)  # again, with its marker there
    assert backups.check(folder, []) == folder.resolve()


def test_a_file_is_stored_whole_or_not_at_all(folder, backups, monkeypatch):
    data = b"x" * (adapters._CHUNK * 2 + 1)
    files = folder / "apd" / "files"
    assert store(backups, folder, data, digest=sha(b"other")) == "changed"
    assert store(backups, folder, data, size=len(data) - 1) == "changed"
    assert store(backups, folder, data, size=len(data) + 1) == "changed"
    asked = []

    def stop() -> bool:
        asked.append(1)
        return len(asked) > 1

    with pytest.raises(BackupStopped):
        store(backups, folder, data, stop=stop)
    with monkeypatch.context() as patch:

        def full(fd: int) -> None:
            raise OSError(28, "no space")

        patch.setattr(adapters, "_sync", full)
        with pytest.raises(BackupFolderFailed, match="the disk is full"):
            store(backups, folder, data)
    assert list(files.iterdir()) == []

    written: list[int] = []
    assert store(backups, folder, data, wrote=written.append) == "stored"
    assert written == [adapters._CHUNK, adapters._CHUNK * 2, len(data)]
    assert (files / sha(data)).read_bytes() == data
    assert (files / sha(data)).stat().st_mode & 0o777 == 0o600
    assert [p.name for p in files.iterdir()] == [sha(data)]


class Breaks(io.BytesIO):
    def read(self, size: int | None = -1) -> bytes:
        if self.tell():
            raise OSError(5, "io")
        return super().read(size)


@pytest.mark.parametrize("error", [SourceGone("x"), SourceUnreadable("x"), OSError(5, "io")])
def test_a_failed_source_is_told_from_a_failed_folder(folder, backups, error):
    data = b"y" * (adapters._CHUNK + 1)

    def opened():
        raise error

    reason = "gone" if isinstance(error, SourceGone) else "unreadable"
    assert store(backups, folder, data, opened=opened) == reason
    assert store(backups, folder, data, opened=lambda: Breaks(data)) == "unreadable"
    assert list((folder / "apd" / "files").glob("*")) == []


def test_a_failed_folder_raises(folder, backups, monkeypatch):
    data = b"y" * (adapters._CHUNK + 1)
    (folder / "apd").write_text("in the way")
    with pytest.raises(BackupFolderFailed):
        store(backups, folder, data)
    with pytest.raises(BackupFolderFailed, match="a file where a folder belongs"):
        backups.held(folder, "apd")
    (folder / "apd").unlink()

    def gone(written: int) -> None:
        raise OSError(2, "gone")

    with pytest.raises(BackupFolderFailed, match=AWAY):
        store(backups, folder, data, wrote=gone)
    assert list((folder / "apd" / "files").iterdir()) == []


def test_without_its_marker_a_folder_gets_nothing(folder, backups, monkeypatch):
    backups.replace_list(folder, "apd", b"old", [], never)
    (folder / MARKER).unlink()
    before = tree(folder)
    with pytest.raises(BackupFolderFailed, match=AWAY):
        store(backups, folder, b"data")
    with pytest.raises(BackupFolderFailed, match=AWAY):
        backups.held(folder, "apd")
    with pytest.raises(BackupFolderFailed, match=AWAY):
        backups.delete(folder, "apd", [], sha(b"old"), never)
    with pytest.raises(NotABackup):
        backups.courses(folder)
    assert tree(folder) == before

    (folder / MARKER).write_text('{"format": 1}')
    before = tree(folder)
    real = adapters._sync

    def unmarked(fd: int) -> None:
        real(fd)
        (folder / MARKER).unlink(missing_ok=True)

    monkeypatch.setattr(adapters, "_sync", unmarked)
    with pytest.raises(BackupFolderFailed, match=AWAY):
        backups.replace_list(folder, "apd", b"new", [sha(b"old")], never)
    del before[MARKER]
    assert tree(folder) == before


def test_a_folder_without_a_list_is_not_listed(folder, backups):
    (folder / "apd").mkdir()
    (folder / "os").mkdir()
    (folder / "os" / "bundle.json").write_text("garbage")
    (folder / "pass").mkdir()
    (folder / "pass" / "bundle.json").mkdir()
    (folder / ".hidden").mkdir()
    (folder / "plain.txt").write_text("x")
    (folder / "other").symlink_to(folder / "os")
    assert sorted(backups.courses(folder), key=lambda found: found.name) == [
        Found("apd", link=False, listed=False),
        Found("os", link=False, listed=True),
        Found("other", link=True, listed=False),
        Found("pass", link=False, listed=True),
    ]


def test_what_a_course_holds(folder, backups):
    nothing = backups.held(folder, "apd")
    assert (nothing.raw, nothing.digest, nothing.listed, nothing.cause) == (None,) * 4
    assert (nothing.names, nothing.temporary) == ({}, ())
    assert not (folder / "apd").exists()

    raw = listed_raw()
    backups.replace_list(folder, "apd", raw, [], never)
    assert store(backups, folder, b"one") == "stored"
    files = folder / "apd" / "files"
    part = f".{'c' * 64}.{'d' * 32}.part"
    (files / part).write_text("x")
    (folder / "apd" / f".bundle.json.{'e' * 32}.part").write_text("x")
    (files / "notes.pdf").write_text("x")
    held = backups.held(folder, "apd")
    assert (held.raw, held.digest, held.cause) == (raw, sha(raw), None)
    assert isinstance(held.listed, BackupList) and held.listed.subject == "apd"
    assert held.names == {sha(b"one"): 3}
    assert sorted(held.temporary) == sorted([part, f".bundle.json.{'e' * 32}.part"])

    (folder / "apd" / "bundle.json").write_bytes(b"{")
    broken = backups.held(folder, "apd")
    assert (broken.raw, broken.digest, broken.listed) == (b"{", sha(b"{"), None)
    assert broken.cause
    with backups.open_file(folder, "apd", sha(b"one")) as stored:
        assert stored.read() == b"one"
    with pytest.raises(SourceGone):
        backups.open_file(folder, "apd", sha(b"two"))


def test_another_list_is_never_replaced(folder, backups, monkeypatch):
    listing = folder / "apd" / "bundle.json"
    backups.replace_list(folder, "apd", b"one", [], never)  # absent: anything goes
    backups.replace_list(folder, "apd", b"two", [sha(b"one")], never)
    with pytest.raises(OtherList):
        backups.replace_list(folder, "apd", b"three", [sha(b"one")], never)
    assert listing.read_bytes() == b"two"
    real = adapters._sync

    def arrives(fd: int) -> None:
        real(fd)
        listing.write_bytes(b"from the drive")

    monkeypatch.setattr(adapters, "_sync", arrives)
    with pytest.raises(OtherList):
        backups.replace_list(folder, "apd", b"three", [sha(b"two")], never)
    assert listing.read_bytes() == b"from the drive"
    assert [p.name for p in (folder / "apd").iterdir() if p.is_file()] == ["bundle.json"]


def test_a_stop_after_the_flush_keeps_the_list(folder, backups, monkeypatch):
    backups.replace_list(folder, "apd", b"one", [], never)
    flushed: list[int] = []
    real = adapters._sync

    def sync(fd: int) -> None:
        real(fd)
        flushed.append(1)

    monkeypatch.setattr(adapters, "_sync", sync)
    with pytest.raises(BackupStopped):
        backups.replace_list(folder, "apd", b"two", [sha(b"one")], lambda: bool(flushed))
    assert flushed and (folder / "apd" / "bundle.json").read_bytes() == b"one"
    assert [p.name for p in (folder / "apd").iterdir() if p.is_file()] == ["bundle.json"]


def test_a_stop_while_the_list_is_written_keeps_the_list(folder, backups, monkeypatch):
    backups.replace_list(folder, "apd", b"one", [], never)
    flushed: list[int] = []
    monkeypatch.setattr(adapters, "_sync", flushed.append)
    asked: list[int] = []

    def stop() -> bool:
        asked.append(1)
        return len(asked) > 1

    with pytest.raises(BackupStopped):
        backups.replace_list(folder, "apd", b"x" * adapters._CHUNK * 3, [sha(b"one")], stop)
    assert not flushed and (folder / "apd" / "bundle.json").read_bytes() == b"one"
    assert [p.name for p in (folder / "apd").iterdir() if p.is_file()] == ["bundle.json"]


@pytest.mark.parametrize("point", ["opened", "after the first chunk"])
def test_a_folder_that_fails_while_written_is_not_the_source(folder, backups, monkeypatch, point):
    real = adapters._Folder.writer

    class Full:
        def __init__(self, out) -> None:
            self.out, self.writes = out, 0

        def __enter__(self):
            return self

        def __exit__(self, *raised) -> None:
            self.out.close()

        def write(self, chunk: bytes) -> int:
            self.writes += 1
            if self.writes > 1:
                raise OSError(28, "no space")
            return self.out.write(chunk)

    def writer(self, name: str):
        if point == "opened":
            raise OSError(28, "no space")
        return Full(real(self, name))

    monkeypatch.setattr(adapters._Folder, "writer", writer)
    with pytest.raises(BackupFolderFailed, match="the disk is full"):
        store(backups, folder, b"y" * (adapters._CHUNK + 1))
    assert list((folder / "apd" / "files").iterdir()) == []


def test_only_names_a_backup_makes_are_deleted(folder, backups):
    backups.replace_list(folder, "apd", b"list", [], never)
    assert store(backups, folder, b"one") == "stored"
    apd, files = folder / "apd", folder / "apd" / "files"
    digest = sha(b"one")
    part = f".{digest}.{'a' * 32}.part"
    list_part = f".bundle.json.{'b' * 32}.part"
    (files / part).write_text("x")
    (apd / list_part).write_text("x")
    (files / ("f" * 64)).mkdir()
    kept = [f"._{digest}", ".DS_Store", "notes.pdf", "desktop.ini", digest.upper()[::-1]]
    for name in kept:
        (files / name).write_text("x")
    bad = [*kept, "A" * 64, "a" * 64 + "\n", "../bundle.json", "bundle.json", MARKER]
    before = tree(folder)
    for name in bad:
        with pytest.raises(ValueError):
            backups.delete(folder, "apd", [digest, name], sha(b"list"), never)
    with pytest.raises(OtherList):
        backups.delete(folder, "apd", [digest], sha(b"another"), never)
    with pytest.raises(BackupStopped):
        backups.delete(folder, "apd", [digest], sha(b"list"), lambda: True)
    assert tree(folder) == before
    backups.delete(
        folder, "apd", [digest, part, list_part, "f" * 64, "0" * 64], sha(b"list"), never
    )
    gone = {f"apd/files/{digest}", f"apd/files/{part}", f"apd/{list_part}"}
    assert tree(folder) == {key: value for key, value in before.items() if key not in gone}


@pytest.mark.parametrize("subject", ["..", "a/b", "", ".hidden"])
def test_a_course_is_one_plain_name(folder, backups, subject):
    with pytest.raises(ValueError):
        backups.held(folder, subject)


def test_a_course_file_is_opened_below_its_source(tmp_path, backups):
    root = tmp_path / "real"
    (root / "week").mkdir(parents=True)
    (root / "week" / "notes.pdf").write_bytes(b"notes")
    alias = tmp_path / "alias"
    alias.symlink_to(root)  # the source's own path may go through a link
    with backups.open_source(alias, "week/notes.pdf") as opened:
        assert opened.read() == b"notes"
    (root / "linked").symlink_to(root / "week")
    (root / "week" / "link.pdf").symlink_to(root / "week" / "notes.pdf")
    for path in (
        "week/none.pdf",
        "none/notes.pdf",
        "linked/notes.pdf",
        "week/link.pdf",
        "week",
        "week/notes.pdf/x",
        "../real/week/notes.pdf",
    ):
        with pytest.raises(SourceGone):
            backups.open_source(root, path)
    with pytest.raises(SourceGone):
        backups.open_source(tmp_path / "unplugged", "notes.pdf")
    if os.geteuid():
        (root / "week" / "notes.pdf").chmod(0)
        with pytest.raises(SourceUnreadable):
            backups.open_source(root, "week/notes.pdf")
