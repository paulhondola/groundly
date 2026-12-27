"""Drives that go while a run reads them. Runs on Windows too."""

import errno
import itertools
import os
from pathlib import Path

import pytest
from groundly_server.modules.indexing import CopyFailed, application
from groundly_server.modules.subjects import FolderNotFound
from groundly_server.modules.subjects.application import source_availability

from tests.server.test_handlers import World, _statuses
from tests.server.test_scan import Copied, _snapshot

# Windows has no user id to ask, and no mode that takes a folder's listing away.
needs_locks = pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0, reason="a mode locks no folder here"
)


def _on_device(st: os.stat_result, device: int) -> os.stat_result:
    return os.stat_result((*st[:2], device, *st[3:10]))


class Drive:
    """A stand-in for a drive at the folder `at`, because no test can pull one. While it is out,
    the folder is gone, or an empty one on another device is left, as a mount point is."""

    def __init__(self, at: Path, monkeypatch, leaves_folder: bool = True) -> None:
        self.at = at
        self.away = at.with_name(f".{at.name}.away")
        self.leaves_folder = leaves_folder
        self.out = False
        look = application._folder

        def folder(root: Path) -> os.stat_result | None:
            st = look(root)
            if st is None or not self.out or root != at:
                return st
            return _on_device(st, st.st_dev + 1)

        monkeypatch.setattr(application, "_folder", folder)

    def pull(self) -> None:
        self.at.rename(self.away)
        if self.leaves_folder:
            self.at.mkdir()
        self.out = True

    def plug_in(self) -> None:
        if self.leaves_folder:
            self.at.rmdir()
        self.away.rename(self.at)
        self.out = False


def _after_rules(folder: Path, monkeypatch, then, faulty: bool = False) -> None:
    """Calls `then` right after the rules of `folder` were read."""
    real = application.read_rules

    def read_rules(root: Path):
        found = real(root)
        if root != folder:
            return found
        then()
        # An error while the drive goes reads as a fault of the file.
        return (None, [f"{root} cannot be read"]) if faulty else found

    monkeypatch.setattr(application, "read_rules", read_rules)


def _after_listing(folder: Path, monkeypatch, then) -> None:
    """Calls `then` once, right after os.walk yielded `folder`."""
    real = os.walk
    done = []

    def walk(*args, **kwargs):
        for entry in real(*args, **kwargs):
            if not done and Path(entry[0]) == folder:
                done.append(True)
                then()
            yield entry

    monkeypatch.setattr(os, "walk", walk)


def _before_lstat(file: Path, monkeypatch, then) -> None:
    """Calls `then` once, just before `file` is looked at."""
    real = os.lstat
    done = []

    def lstat(path, *args, **kwargs):
        if not done and os.fspath(path) == str(file):
            done.append(True)
            then()
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", lstat)


def _lstat_fails(file: Path, monkeypatch, code: int) -> None:
    real = os.lstat

    def lstat(path, *args, **kwargs):
        if os.fspath(path) == str(file):
            raise OSError(code, os.strerror(code))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", lstat)


def _before_digest(file: Path, monkeypatch, then) -> None:
    """Gives `file` a new time, so that the scan reads it, and calls `then` just before."""
    os.utime(file, (1, 1))
    real = application.digest
    done = []

    def digest(f):
        if not done and f.path == file:
            done.append(True)
            then()
        return real(f)

    monkeypatch.setattr(application, "digest", digest)


def _before_copy(file: Path, monkeypatch, then, after: bool = False) -> None:
    """Calls `then` just before `file` is copied, or right after."""
    real = application._copy

    def copy(source: Path, target: Path) -> None:
        if source == file and not after:
            then()
        real(source, target)
        if source == file and after:
            then()

    monkeypatch.setattr(application, "_copy", copy)


def _write(root: Path, *files: str) -> Path:
    for rel in files:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(rel)
    return root


async def _course(tmp_path: Path, *files: str) -> tuple[World, Path]:
    """Subject os with the indexed folder `course`."""
    course = _write(tmp_path.resolve() / "course", *files)
    w = World(tmp_path)
    await w.link_and_index("os", course)
    return w, course


async def _kept(w: World, source: str = "course"):
    """The source's rows and all passages."""
    rows = [m for m in await w.catalog.materials("os", "default") if m.source == source]
    return rows, dict(w.rag.held)


async def _everything_is_unchanged(w: World, *files: str) -> None:
    sent = len(w.rag.requests)
    result = await w.index("os")
    assert result.unavailable_sources == []
    assert _statuses(result) == dict.fromkeys(files, "unchanged")
    assert len(w.rag.requests) == sent


@pytest.mark.parametrize("leaves_folder", [True, False], ids=["empty folder left", "folder gone"])
@pytest.mark.parametrize(
    "moment", ["another is hashed", "rules", "faulty rules", "listed", "looked at", "hashed"]
)
async def test_a_course_folder_unplugged_during_a_run_loses_nothing(
    tmp_path, monkeypatch, moment, leaves_folder
):
    base = tmp_path.resolve()
    notes = _write(base / "notes", "n.md")
    course = _write(base / "course", "a.md", "b.md")
    w = World(tmp_path)
    await w.link_and_index("os", notes)
    await w.link_and_index("os", course)
    before = await _kept(w)
    drive = Drive(course, monkeypatch, leaves_folder)
    with monkeypatch.context() as patched:
        match moment:
            case "another is hashed":
                _before_digest(notes / "n.md", patched, drive.pull)
            case "rules" | "faulty rules":
                _after_rules(course, patched, drive.pull, faulty=moment == "faulty rules")
            case "listed":
                _after_listing(course, patched, drive.pull)
            case "looked at":
                _before_lstat(course / "a.md", patched, drive.pull)
            case "hashed":
                _before_digest(course / "a.md", patched, drive.pull)
        result = await w.index("os")
    assert drive.out
    assert result.unavailable_sources == ["course"]
    assert _statuses(result) == {"n.md": "unchanged"}
    assert await _kept(w) == before

    drive.plug_in()
    await _everything_is_unchanged(w, "n.md", "a.md", "b.md")


async def test_rules_read_while_the_drive_was_out_are_not_used(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    notes = _write(base / "notes", "n.md")
    course = _write(base / "course", "a.md", "draft.md")
    (course / ".groundly").mkdir()
    (course / ".groundly" / "ignore").write_text("draft.md\n")
    w = World(tmp_path)
    await w.link_and_index("os", notes)
    await w.link_and_index("os", course)
    before = await _kept(w)
    drive = Drive(course, monkeypatch)
    scan = application._scan

    def back_then_scan(*args):
        drive.plug_in()
        return scan(*args)

    _after_rules(notes, monkeypatch, drive.pull)
    monkeypatch.setattr(application, "_scan", back_then_scan)
    result = await w.index("os")
    assert result.unavailable_sources == ["course"]
    assert _statuses(result) == {"n.md": "unchanged"}
    assert await _kept(w) == before
    assert ("course", "draft.md") not in w.rag.held


@needs_locks
async def test_a_course_folder_locked_during_a_scan_loses_nothing(tmp_path, monkeypatch):
    w, course = await _course(tmp_path, "a.md", "b.md")
    before = await _kept(w)
    try:
        with monkeypatch.context() as patched:
            _after_listing(course, patched, lambda: course.chmod(0))
            result = await w.index("os")
    finally:
        course.chmod(0o700)
    assert result.unavailable_sources == ["course"] and result.files == []
    assert await _kept(w) == before
    await _everything_is_unchanged(w, "a.md", "b.md")


async def test_a_folder_that_only_gets_a_new_inode_number_is_scanned(tmp_path, monkeypatch):
    look = application._folder
    numbers = itertools.count(1)

    def renumbered(root: Path) -> os.stat_result | None:
        st = look(root)
        return None if st is None else os.stat_result((st[0], next(numbers), *st[2:10]))

    monkeypatch.setattr(application, "_folder", renumbered)
    course = _write(tmp_path.resolve() / "course", "a.md", "sub/b.md")
    w = World(tmp_path)
    result = await w.link_and_index("os", course)
    assert result.unavailable_sources == []
    assert _statuses(result) == {"a.md": "indexed", "sub/b.md": "indexed"}


@pytest.mark.skipif(os.name == "nt", reason="Windows has no device numbers to ask about")
async def test_a_folder_whose_device_is_gone_is_unavailable(tmp_path, monkeypatch):
    w, course = await _course(tmp_path, "a.md", "b.md")
    before = await _kept(w)
    blocks = tmp_path / "blocks"
    blocks.mkdir()
    entry = blocks / f"8:{os.minor(course.stat().st_dev)}"
    entry.touch()
    # A temporary folder can be on tmpfs or Btrfs, whose device number names no device.
    monkeypatch.setattr(os, "major", lambda _device: 8)
    monkeypatch.setattr(application, "_BLOCK_DEVICES", blocks)

    def pull() -> None:
        # A pulled stick on Linux stays mounted and lists part of its names without an error.
        entry.unlink()
        (course / "b.md").unlink()

    with monkeypatch.context() as patched:
        _after_listing(course, patched, pull)
        result = await w.index("os")
    assert result.unavailable_sources == ["course"] and result.files == []
    assert await _kept(w) == before

    monkeypatch.setattr(os, "major", lambda _device: 0)  # a network folder is never asked
    result = await w.index("os")
    assert result.unavailable_sources == []
    assert _statuses(result) == {"a.md": "unchanged", "b.md": "missing"}


@pytest.mark.parametrize("code", [errno.EIO, errno.EACCES, errno.ENXIO])
async def test_a_file_that_cannot_be_looked_at_keeps_what_is_known_of_it(
    tmp_path, monkeypatch, code
):
    w, course = await _course(tmp_path, "a.md", "b.md")
    before = await _kept(w)
    with monkeypatch.context() as patched:
        _lstat_fails(course / "a.md", patched, code)
        result = await w.index("os")
    assert _statuses(result) == {"a.md": "failed", "b.md": "unchanged"}
    (a, _) = result.files
    assert a.error == f"cannot look at the file: {os.strerror(code)}"
    assert await _kept(w) == before
    await _everything_is_unchanged(w, "a.md", "b.md")


async def test_a_file_that_cannot_be_looked_at_keeps_the_passages_it_had_while_missing(
    tmp_path, monkeypatch
):
    """An emptied folder keeps its passages. One file back beside it says nothing about another
    that cannot be looked at."""
    w, course = await _course(tmp_path, "a.md", "b.md")
    for name in ("a.md", "b.md"):
        (course / name).rename(course / f".{name}")
    assert _statuses(await w.index("os")) == {"a.md": "missing", "b.md": "missing"}
    held = dict(w.rag.held)
    for name in ("a.md", "b.md"):
        (course / f".{name}").rename(course / name)
    with monkeypatch.context() as patched:
        _lstat_fails(course / "a.md", patched, errno.EIO)
        result = await w.index("os")
    assert _statuses(result) == {"a.md": "failed", "b.md": "returned"}
    assert w.rag.held == held
    sent = len(w.rag.requests)
    assert _statuses(await w.index("os")) == {"a.md": "returned", "b.md": "unchanged"}
    assert len(w.rag.requests) == sent


async def test_a_file_gone_with_its_folder_is_not_deleted_but_one_gone_alone_is(
    tmp_path, monkeypatch
):
    w, course = await _course(tmp_path, "A/a.md", "r.md")
    before = await _kept(w)
    with monkeypatch.context() as patched:
        _before_lstat(course / "A" / "a.md", patched, lambda: (course / "A").rename(course / ".A"))
        result = await w.index("os")
    assert _statuses(result) == {"A/a.md": "failed", "r.md": "unchanged"}
    assert await _kept(w) == before

    (course / ".A").rename(course / "A")
    with monkeypatch.context() as patched:
        _before_lstat(course / "A" / "a.md", patched, (course / "A" / "a.md").unlink)
        result = await w.index("os")
    assert _statuses(result) == {"A/a.md": "missing", "r.md": "unchanged"}


@pytest.mark.parametrize("copy", [False, True], ids=["scan", "copy"])
@pytest.mark.parametrize("after", ["usb", "0"])
async def test_a_drive_inside_a_course_loses_nothing_once_the_scan_saw_it(
    tmp_path, monkeypatch, after, copy
):
    files = ("0/o.md", "usb/u.md")
    if copy:
        c = Copied(tmp_path, {f: f for f in files})
        await c.mirror()
        w, course, copied = c.world, c.folder, _snapshot(c.copy)
    else:
        w, course = await _course(tmp_path, *files)
    before = await _kept(w)
    drive = Drive(course / "usb", monkeypatch)
    with monkeypatch.context() as patched:
        _after_listing(course / after, patched, drive.pull)
        if copy:
            with pytest.raises(CopyFailed, match="usb.*the copy is unchanged"):
                await c.mirror()
        else:
            result = await w.index("os")
    assert drive.out
    if copy:
        assert _snapshot(c.copy) == copied and c.staging() == []
    else:
        assert result.unavailable_sources == []
        assert _statuses(result) == {"0/o.md": "unchanged", "usb": "failed"}
        assert await _kept(w) == before

    drive.plug_in()
    if copy:
        assert _statuses((await c.mirror()).result) == dict.fromkeys(files, "unchanged")
    else:
        await _everything_is_unchanged(w, *files)


@pytest.mark.parametrize("copy", [False, True], ids=["scan", "copy"])
async def test_a_drive_that_was_out_for_the_walk_alone_loses_nothing(tmp_path, monkeypatch, copy):
    files = {"a.md": "a", "draft.md": "d", ".groundly/ignore": "draft.md\n"}
    if copy:
        c = Copied(tmp_path, files)
        await c.mirror()
        w, course, copied = c.world, c.folder, _snapshot(c.copy)
    else:
        course = (tmp_path / "course").resolve()
        for rel, text in files.items():
            (course / rel).parent.mkdir(parents=True, exist_ok=True)
            (course / rel).write_text(text)
        w = World(tmp_path)
        await w.link_and_index("os", course)
    before = await _kept(w)
    drive = Drive(course, monkeypatch)
    real = application.walk_source
    calls = []

    def walk_source(*args):
        calls.append(args)
        if len(calls) > 1:
            return real(*args)
        drive.pull()
        try:
            return real(*args)
        finally:
            drive.plug_in()

    with monkeypatch.context() as patched:
        patched.setattr(application, "walk_source", walk_source)
        if copy:
            with pytest.raises(CopyFailed, match="cannot reach .* the copy is unchanged"):
                await c.mirror()
        else:
            result = await w.index("os")
    if copy:
        assert _snapshot(c.copy) == copied and c.staging() == []
    else:
        assert result.unavailable_sources == ["course"] and result.files == []
        assert await _kept(w) == before


@pytest.mark.parametrize("earlier", [False, True], ids=["first copy", "earlier copy"])
@pytest.mark.parametrize("moment", ["listed", "looked at", "copied"])
async def test_a_drive_that_goes_during_a_copy_leaves_the_copy_as_it_was(
    tmp_path, monkeypatch, moment, earlier
):
    c = Copied(tmp_path, {"a.md": "a", "b.md": "b"})
    if earlier:
        await c.mirror()
        c.write({"a.md": "a changed"})
        copied = _snapshot(c.copy)
    drive = Drive(c.folder, monkeypatch)
    match moment:
        case "listed":
            _after_listing(c.folder, monkeypatch, drive.pull)
        case "looked at":
            _before_lstat(c.folder / "a.md", monkeypatch, drive.pull)
        case "copied":
            _before_copy(c.folder / "b.md", monkeypatch, drive.pull)
    with pytest.raises(CopyFailed) as failed:
        await c.mirror()
    assert drive.out
    kept = "the copy is unchanged" if earlier else "nothing was copied"
    assert str(failed.value) == f"cannot reach {c.folder} — is its drive plugged in? {kept}"
    assert c.staging() == []
    if earlier:
        assert _snapshot(c.copy) == copied
    else:
        assert not c.copy.exists()


@needs_locks
async def test_a_copy_names_a_locked_folder_that_its_rules_leave_out(tmp_path):
    c = Copied(tmp_path, {"locked/a.md": "a", ".groundly/ignore": "locked/\n"})
    (c.folder / "locked").chmod(0)
    try:
        with pytest.raises(CopyFailed) as failed:
            await c.mirror()
    finally:
        (c.folder / "locked").chmod(0o700)
    assert str(failed.value) == (
        f"{c.folder / 'locked'}: cannot list folder — check its permissions, "
        "or whether its drive is plugged in; nothing was copied"
    )
    assert not c.copy.exists() and c.staging() == []
    assert (await c.mirror()).result.files == []


@needs_locks
async def test_a_copy_of_ignored_files_is_made_beside_an_ignored_locked_folder(tmp_path):
    c = Copied(tmp_path, {"a.md": "a", "locked/b.md": "b", ".groundly/ignore": "*.md\nlocked/\n"})
    (c.folder / "locked").chmod(0)
    try:
        assert (await c.mirror()).result.files == []
    finally:
        (c.folder / "locked").chmod(0o700)
    assert [p.name for p in c.copy.iterdir()] == [".groundly"]


async def test_a_drive_that_goes_while_the_rules_are_doubted_is_named(tmp_path, monkeypatch):
    c = Copied(tmp_path, {"a.md": "a", ".groundly/ignore": "*.md\n"})
    drive = Drive(c.folder, monkeypatch)
    real = application.walk_source

    def walk_source(root, rules=None, before=None):
        if rules is None:
            drive.pull()
        return real(root, rules, before)

    monkeypatch.setattr(application, "walk_source", walk_source)
    with pytest.raises(CopyFailed) as failed:
        await c.mirror()
    assert drive.out
    assert str(failed.value) == (
        f"cannot reach {c.folder} — is its drive plugged in? nothing was copied"
    )
    assert not c.copy.exists()


async def test_a_copy_that_had_read_every_file_is_complete(tmp_path, monkeypatch):
    c = Copied(tmp_path, {"a.md": "a", "r.md": "r"})
    drive = Drive(c.folder, monkeypatch)
    _before_copy(c.folder / "r.md", monkeypatch, drive.pull, after=True)
    run = await c.mirror()
    assert drive.out
    assert _statuses(run.result) == {"a.md": "indexed", "r.md": "indexed"}
    assert sorted(p.name for p in c.copy.iterdir()) == ["a.md", "r.md"]


@pytest.mark.parametrize("drive_at", ["usb", "course"])
async def test_files_hashed_while_their_drive_was_out_keep_their_records(
    tmp_path, monkeypatch, drive_at
):
    w, course = await _course(tmp_path, "0.md", "usb/a.md", "usb/r.md")
    rows, held = await _kept(w)
    drive = Drive(course / "usb" if drive_at == "usb" else course, monkeypatch)
    with monkeypatch.context() as patched:
        _before_digest(course / "usb" / "a.md", patched, drive.pull)
        if drive_at == "course":  # back before the next file is read
            _before_digest(course / "usb" / "r.md", patched, drive.plug_in)
        result = await w.index("os")
    assert result.unavailable_sources == []
    assert _statuses(result) == {"0.md": "unchanged", "usb/a.md": "failed", "usb/r.md": "unchanged"}
    after, passages = await _kept(w)
    assert passages == held
    assert [m for m in after if m.relative_path == "usb/a.md"] == [
        m for m in rows if m.relative_path == "usb/a.md"
    ]

    if drive.out:
        drive.plug_in()
    await _everything_is_unchanged(w, "0.md", "usb/a.md", "usb/r.md")


@needs_locks
async def test_a_file_hashed_after_its_folder_was_locked_keeps_its_record(tmp_path, monkeypatch):
    w, course = await _course(tmp_path, "A/a.md", "r.md")
    before = await _kept(w)
    try:
        with monkeypatch.context() as patched:
            _before_digest(course / "A" / "a.md", patched, lambda: (course / "A").chmod(0))
            result = await w.index("os")
    finally:
        (course / "A").chmod(0o700)
    assert _statuses(result) == {"A/a.md": "failed", "r.md": "unchanged"}
    assert await _kept(w) == before
    await _everything_is_unchanged(w, "A/a.md", "r.md")


@needs_locks
async def test_a_folder_below_a_locked_one_is_unavailable(tmp_path):
    base = tmp_path.resolve()
    course = _write(base / "outer" / "course", "a.md")
    other = _write(base / "other", "b.md")
    w = World(tmp_path)
    await w.link_and_index("os", course)
    await w.link_and_index("os", other)
    (base / "outer").chmod(0)
    try:
        available = await source_availability(w.registry, "os")
        result = await w.index("os")
        with pytest.raises(FolderNotFound):
            await w.link("os", course)
    finally:
        (base / "outer").chmod(0o700)
    assert available == {"course": False, "other": True}
    assert result.unavailable_sources == ["course"]
    assert _statuses(result) == {"b.md": "unchanged"}


async def test_a_new_file_that_cannot_be_looked_at_is_reported_and_indexed_later(
    tmp_path, monkeypatch
):
    course = _write(tmp_path.resolve() / "course", "a.md", "b.md")
    w = World(tmp_path)
    await w.link("os", course)
    with monkeypatch.context() as patched:
        _lstat_fails(course / "a.md", patched, errno.EIO)
        result = await w.index("os")
    assert _statuses(result) == {"a.md": "failed", "b.md": "indexed"}
    assert [m.relative_path for m in await w.catalog.materials("os", "default")] == ["b.md"]
    assert _statuses(await w.index("os")) == {"a.md": "indexed", "b.md": "unchanged"}


async def test_a_copy_is_compared_with_itself_not_with_the_folder_it_came_from(
    tmp_path, monkeypatch
):
    """A copy from a stick onto the home disk is on another device than its original."""
    c = Copied(tmp_path, {"a.md": "a"})
    look = application._folder

    def on_a_stick(root: Path) -> os.stat_result | None:
        st = look(root)
        return _on_device(st, st.st_dev + 1) if st is not None and root == c.folder else st

    monkeypatch.setattr(application, "_folder", on_a_stick)
    monkeypatch.setattr(application, "_plugged", lambda _st: True)  # the number names no device
    run = await c.mirror()
    assert run.result.unavailable_sources == []
    assert _statuses(run.result) == {"a.md": "indexed"}
