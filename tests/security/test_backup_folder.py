"""A backup folder is shared with a drive's app and whoever else writes there: no link in it is
followed, and nothing in it hangs Core or fills its memory."""

import hashlib
import io
import os
import shutil
import threading
import tracemalloc
from collections.abc import Callable
from pathlib import Path

import pytest
from groundly_server.modules.sharing import (
    MARKER,
    BackupFolderFailed,
    BackupFolderRefused,
    NotABackup,
    SourceGone,
    adapters,
)
from groundly_server.modules.sharing.adapters import FolderBackups

DATA = b"the course file"
SHA = hashlib.sha256(DATA).hexdigest()
PART = f".{SHA}.{'a' * 32}.part"


@pytest.fixture(params=[True, False], ids=["descriptors", "paths"])
def backups(request, monkeypatch) -> FolderBackups:
    monkeypatch.setattr(adapters, "_ANCHORED", request.param and adapters._ANCHORED)
    return FolderBackups()


def never() -> bool:
    return False


def listed(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def backup(backups: FolderBackups, folder: Path) -> None:
    backups.prepare(folder)
    backups.replace_list(folder, "apd", b"list", [], never)
    assert store(backups, folder) == "stored"


def store(backups: FolderBackups, folder: Path) -> str:
    return backups.store(
        folder, "apd", SHA, len(DATA), lambda: io.BytesIO(DATA), never, lambda n: None
    )


def tree(root: Path) -> dict[str, bytes]:
    return {
        str(Path(folder, name).relative_to(root)): Path(folder, name).read_bytes()
        for folder, _, names in os.walk(root)
        for name in names
    }


def every_call(backups: FolderBackups, folder: Path) -> list[Callable[[], object]]:
    return [
        lambda: backups.held(folder, "apd"),
        lambda: store(backups, folder),
        lambda: backups.replace_list(folder, "apd", b"new", [listed(b"list")], never),
        lambda: backups.delete(folder, "apd", [SHA, PART], listed(b"list"), never),
        lambda: backups.open_file(folder, "apd", SHA),
    ]


@pytest.mark.parametrize("place", ["apd", "apd/files", "apd/bundle.json"])
def test_no_link_inside_is_followed(place, tmp_path, backups):
    folder, outside = tmp_path / "backup", tmp_path / "outside"
    backup(backups, folder)
    (folder / "apd" / "files" / PART).write_bytes(b"cut")
    outside.mkdir()
    moved = outside / "moved"
    (folder / place).rename(moved)
    (folder / place).symlink_to(moved)
    before = tree(outside)
    calls = every_call(backups, folder)
    if place == "apd/bundle.json":
        del calls[4], calls[1]  # neither reads the list
    if place == "apd/files":
        del calls[2]  # replacing the list never looks under `files/`
    for call in calls:
        with pytest.raises(BackupFolderFailed, match="apd in the backup folder is a link"):
            call()
        assert tree(outside) == before


@pytest.mark.parametrize("name", [SHA, PART])
def test_a_link_as_a_file_is_neither_read_nor_written_through(name, tmp_path, backups):
    folder, outside = tmp_path / "backup", tmp_path / "outside"
    backup(backups, folder)
    outside.write_bytes(DATA)
    place = folder / "apd" / "files" / name
    place.unlink(missing_ok=True)
    place.symlink_to(outside)
    held = backups.held(folder, "apd")
    assert name not in held.names and name not in held.temporary
    backups.delete(folder, "apd", [name], listed(b"list"), never)
    assert place.is_symlink()
    if name == SHA:
        with pytest.raises(SourceGone):
            backups.open_file(folder, "apd", SHA)
        assert store(backups, folder) == "stored"  # the rename takes the link's place
        assert not place.is_symlink() and place.read_bytes() == DATA
    assert outside.read_bytes() == DATA


def test_a_folder_swapped_for_a_link_is_not_followed(tmp_path, backups):
    folder, outside = tmp_path / "backup", tmp_path / "outside"
    backup(backups, folder)
    backup(backups, outside)
    shutil.rmtree(folder)
    folder.symlink_to(outside)
    before = tree(outside)
    for call in every_call(backups, folder):
        with pytest.raises(BackupFolderFailed, match="the backup folder can't be reached"):
            call()
    with pytest.raises(NotABackup):
        backups.courses(folder)
    assert tree(outside) == before


def within_a_second(call: Callable[[], object]) -> None:
    """The call answers or refuses; in a thread, so a hang fails instead of stopping the run."""
    done: list[object] = []

    def run() -> None:
        try:
            done.append(call())
        except Exception as error:  # noqa: BLE001
            done.append(error)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(1)
    assert done, "hangs"


def pipe(path: Path) -> None:
    path.unlink(missing_ok=True)
    os.mkfifo(path)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes here")
def test_a_pipe_hangs_nothing(tmp_path, backups):
    folder = tmp_path / "backup"

    backup(backups, folder)
    pipe(folder / "apd" / "bundle.json")
    for call in every_call(backups, folder):
        within_a_second(call)
    with pytest.raises(BackupFolderFailed):
        backups.held(folder, "apd")

    pipe(folder / "apd" / "bundle.json")
    (folder / "apd" / "bundle.json").unlink()
    backups.replace_list(folder, "apd", b"list", [], never)
    pipe(folder / "apd" / "files" / SHA)
    within_a_second(lambda: backups.held(folder, "apd"))
    assert backups.held(folder, "apd").names == {}
    within_a_second(lambda: backups.open_file(folder, "apd", SHA))
    with pytest.raises(SourceGone):
        backups.open_file(folder, "apd", SHA)
    within_a_second(lambda: store(backups, folder))

    pipe(folder / MARKER)
    for call in [
        *every_call(backups, folder),
        lambda: backups.check(folder, []),
        lambda: backups.prepare(folder),
        lambda: backups.courses(folder),
    ]:
        within_a_second(call)
    with pytest.raises(BackupFolderRefused):
        backups.check(folder, [])

    source = tmp_path / "source"
    source.mkdir()
    os.mkfifo(source / "notes.pdf")
    within_a_second(lambda: backups.open_source(source, "notes.pdf"))
    with pytest.raises(SourceGone):
        backups.open_source(source, "notes.pdf")


def test_an_endless_list_is_not_loaded(tmp_path, backups):
    folder = tmp_path / "backup"
    backup(backups, folder)
    size = adapters.MAX_MANIFEST_BYTES + 1
    with (folder / "apd" / "bundle.json").open("wb") as listing:
        listing.truncate(size)  # sparse
    expected = hashlib.sha256()
    for start in range(0, size, 2**20):
        expected.update(bytes(min(2**20, size - start)))
    tracemalloc.start()
    try:
        held = backups.held(folder, "apd")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert (held.raw, held.listed, held.digest) == (None, None, expected.hexdigest())
    assert held.cause and "MiB" in held.cause
    assert peak < 8 * 2**20
    backups.replace_list(folder, "apd", b"new", [expected.hexdigest()], never)
    assert (folder / "apd" / "bundle.json").read_bytes() == b"new"
