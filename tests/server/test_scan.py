import asyncio
import errno
import os
import shutil
import stat
import threading
import time
from pathlib import Path

import pytest
from groundly_contracts.rag import RagFileOutcome, RagIndexDone, RagIndexedFile, RagIndexedResponse
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import RagFailed
from groundly_server.modules.indexing.application import SourceIndexer, digest, walk_source
from groundly_server.modules.indexing.domain import (
    CopyFailed,
    DiskFile,
    FileClass,
    IgnoreRules,
    Recorded,
    SourcePlan,
    parse_rules,
    plan_source,
)
from groundly_server.modules.subjects.adapters import SqlSubjectStore
from groundly_server.modules.subjects.application import link_source

from tests.server.test_handlers import FakeRag, World

P = Path("/nowhere")


def _no_read(_f: DiskFile) -> str:
    raise AssertionError("read")


def _rec(sha: str, size: int = 5, mtime: int = 9, status: str = "indexed", available: bool = True):
    return Recorded(sha, size, mtime, status, available)


def test_classification_after_edits_additions_and_deletions():
    recorded = {"a": _rec("1"), "b": _rec("2"), "c": _rec("3")}
    disk = {
        "a": DiskFile("a", P, 5, 9),
        "b": DiskFile("b", P, 6, 10),
        "d": DiskFile("d", P, 1, 1),
    }
    shas = {"b": "new-b", "d": "d"}
    plan = plan_source("s", disk, recorded, lambda f: shas[f.relative_path])
    assert {f.relative_path: f.cls for f in plan.files} == {
        "a": FileClass.UNCHANGED,
        "b": FileClass.MODIFIED,
        "c": FileClass.MISSING,
        "d": FileClass.NEW,
    }
    assert [f.relative_path for f in plan.files] == ["a", "b", "c", "d"]


def test_the_fast_path_never_reads_an_unchanged_file():
    plan = plan_source("s", {"a": DiskFile("a", P, 5, 9)}, {"a": _rec("x")}, _no_read)
    assert plan.files[0].cls is FileClass.UNCHANGED


def test_changed_stat_with_same_content_is_unchanged_and_carries_new_stat():
    plan = plan_source("s", {"a": DiskFile("a", P, 5, 99)}, {"a": _rec("x")}, lambda _f: "x")
    assert plan.files[0].cls is FileClass.UNCHANGED
    assert plan.files[0].mtime_ns == 99


def test_a_failed_file_is_retried_even_on_the_fast_path():
    recorded = {"a": _rec("x", status="failed")}
    plan = plan_source("s", {"a": DiskFile("a", P, 5, 9)}, recorded, _no_read)
    assert plan.files[0].cls is FileClass.RETRY


def test_a_file_without_an_outcome_is_retried_even_when_it_returns():
    recorded = {"a": Recorded("x", 5, 9, None, False)}
    plan = plan_source("s", {"a": DiskFile("a", P, 5, 9)}, recorded, _no_read)
    assert plan.files[0].cls is FileClass.RETRY


def test_a_returned_file_is_marked_available_without_reprocessing():
    recorded = {"a": _rec("x", available=False)}
    plan = plan_source("s", {"a": DiskFile("a", P, 5, 9)}, recorded, _no_read)
    assert plan.files[0].cls is FileClass.RETURNED


def test_a_missing_source_folder_marks_nothing_missing():
    plan = plan_source("s", None, {"a": _rec("x", 1, 1)}, _no_read)
    assert plan == SourcePlan("s", available=False, files=[])


def test_an_already_unavailable_file_is_not_missing_again():
    plan = plan_source("s", {}, {"a": _rec("x", available=False)}, _no_read)
    assert plan.files == []


def test_an_unreadable_file_is_named():
    def denied(_f: DiskFile) -> str:
        raise PermissionError("denied")

    plan = plan_source("s", {"a": DiskFile("a", P, 5, 9)}, {}, denied)
    assert plan.files[0].cls is FileClass.UNREADABLE
    assert plan.files[0].error == "cannot read: PermissionError"


def test_the_walk_skips_tooling_and_reports_symlinks(tmp_path: Path):
    root = tmp_path / "course"
    (root / "node_modules").mkdir(parents=True)
    (root / "node_modules" / "x").write_text("x")
    (root / ".git").mkdir()
    (root / ".git" / "y").write_text("y")
    (root / ".hidden").write_text("h")
    (root / "a.pdf").write_text("a")
    (root / "link").symlink_to("/etc/hosts")
    (root / "linkdir").symlink_to(tmp_path)
    walk = walk_source(root)
    assert walk is not None
    assert list(walk.files) == ["a.pdf"] and sorted(walk.symlinks) == ["link", "linkdir"]
    assert walk.outside == []
    f = walk.files["a.pdf"]
    assert (f.size, f.path) == (1, root / "a.pdf")


def test_the_walk_of_a_missing_folder_is_none(tmp_path: Path):
    assert walk_source(tmp_path / "gone") is None


def test_digest_is_sha256_and_raises_on_unreadable(tmp_path: Path):
    (tmp_path / "a").write_bytes(b"abc")
    f = DiskFile("a", tmp_path / "a", 3, 0)
    assert digest(f).startswith("ba7816bf")
    with pytest.raises(OSError):
        digest(DiskFile("b", tmp_path / "b", 0, 0))


def test_a_recorded_file_under_an_unlisted_folder_is_not_missing():
    recorded = {"sub/a": _rec("x"), "gone": _rec("y")}
    plan = plan_source("s", {}, recorded, _no_read, unlisted=["sub"])
    assert [(f.relative_path, f.cls) for f in plan.files] == [("gone", FileClass.MISSING)]


@pytest.mark.skipif(os.name != "nt" and os.geteuid() == 0, reason="root can list any folder")
def test_the_walk_reports_a_folder_it_cannot_list(tmp_path: Path):
    (tmp_path / "ok").mkdir()
    (tmp_path / "ok" / "a.pdf").write_text("a")
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        walk = walk_source(tmp_path)
    finally:
        locked.chmod(0o700)
    assert walk is not None
    assert list(walk.unlisted) == ["locked"] and list(walk.files) == ["ok/a.pdf"]


@pytest.mark.skipif(os.name != "nt" and os.geteuid() == 0, reason="root can list any folder")
def test_a_root_that_cannot_be_listed_is_unreachable(tmp_path: Path):
    root = tmp_path / "course"
    root.mkdir()
    root.chmod(0)
    try:
        assert walk_source(root) is None
    finally:
        root.chmod(0o700)


def test_a_root_that_resolves_elsewhere_is_not_walked(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "a.md").write_text("a")
    (tmp_path / "link").symlink_to(real)
    assert walk_source(tmp_path / "link") is None


def _rules(text: str) -> IgnoreRules:
    rules, faults = parse_rules(text.encode())
    assert rules is not None, faults
    return rules


def _tree(root: Path, *files: str) -> Path:
    for rel in files:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(rel)
    return root


def test_an_ignored_folder_is_not_entered(tmp_path: Path):
    root = _tree(tmp_path.resolve(), "a.md", "lab/b.md", "locked/c.md", "other/d.md")
    (root / "linked").symlink_to(root / "other")
    (root / "kept").symlink_to(root / "other")
    (root / "locked").chmod(0)
    try:
        walk = walk_source(root, _rules("lab/\nlocked/\nlinked\nkept/\n"))
    finally:
        (root / "locked").chmod(0o700)
    assert list(walk.files) == ["a.md", "other/d.md"]
    # `kept/` names folders only, and a link to one is not a folder.
    assert walk.symlinks == ["kept"]
    assert walk.unlisted == {}


def test_no_rule_brings_back_a_fixed_exclusion(tmp_path: Path):
    root = _tree(tmp_path.resolve(), "node_modules/x.md", ".hidden/y.md", ".a.pdf", "b.md")
    walk = walk_source(root, _rules("!node_modules/\n!.hidden/\n!.a.pdf\n"))
    assert list(walk.files) == ["b.md"]


def test_a_known_file_under_an_unlisted_folder_is_missing_once_a_rule_covers_it():
    recorded = {"sub/a.pdf": _rec("x"), "sub/b.md": _rec("y")}
    ignored = _rules("*.pdf\n").covers
    plan = plan_source("s", {}, recorded, _no_read, unlisted=["sub"], ignored=ignored)
    assert [(f.relative_path, f.cls) for f in plan.files] == [("sub/a.pdf", FileClass.MISSING)]


def test_a_file_that_cannot_be_looked_at_shields_no_other_name():
    recorded = {"a.md": _rec("1"), "a.md.txt": _rec("2"), "b/c.md": _rec("3")}
    plan = plan_source("s", {}, recorded, _no_read, unlisted=["a.md", "b"])
    assert [(f.relative_path, f.cls) for f in plan.files] == [("a.md.txt", FileClass.MISSING)]


class Copied:
    """Subject os with the folder `course` as a copied source."""

    def __init__(self, tmp_path: Path, files: dict[str, str] | None = None) -> None:
        self.world = World(tmp_path)
        self.folder = (tmp_path / "course").resolve()
        self.folder.mkdir()
        self.write(files or {})
        link_source(self.world.registry, "os", self.folder, None, True)
        self.copy = self.world.registry.copy_path("os", "course")
        self.transfers = self.world.registry.home / "transfers"

    def write(self, files: dict[str, str]) -> None:
        for rel, text in files.items():
            (self.folder / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.folder / rel).write_text(text)

    async def mirror(self, cancel: asyncio.Event | None = None):
        indexer = SourceIndexer(self.world.catalog, self.world.rag, self.world.evidence)
        return await indexer.run(
            "os", "default", ["course"], None, cancel, mirror={"course": str(self.folder)}
        )

    def staging(self) -> list[Path]:
        return list(self.transfers.glob("copy-*"))


def _snapshot(root: Path) -> dict[str, tuple[bytes | None, int]]:
    """Every path below `root` with its bytes and modification time."""
    return {
        p.relative_to(root).as_posix(): (
            p.read_bytes() if p.is_file() else None,
            p.lstat().st_mtime_ns,
        )
        for p in sorted(root.rglob("*"))
    }


def _files(root: Path) -> dict[str, tuple[bytes | None, int]]:
    return {k: v for k, v in _snapshot(root).items() if v[0] is not None}


async def test_the_mirror_copies_exactly_what_the_scan_would_read(tmp_path: Path):
    c = Copied(tmp_path, {"a.md": "a", "Labs/deep/b.md": "b", ".hidden": "h"})
    c.write({"node_modules/x.md": "x", ".git/y": "y"})
    (c.folder / "link.md").symlink_to(c.folder / "a.md")
    (c.folder / "linkdir").symlink_to(c.folder / "Labs")
    os.utime(c.folder / "a.md", ns=(1_000_000_000, 1_000_000_000))
    run = await c.mirror()
    wanted = _files(c.folder)
    assert _files(c.copy) == {k: wanted[k] for k in ("Labs/deep/b.md", "a.md")}
    assert sorted(p.name for p in c.copy.iterdir()) == ["Labs", "a.md"]
    assert {f.relative_path: f.status for f in run.result.files} == {
        "Labs/deep/b.md": "indexed",
        "a.md": "indexed",
    }
    assert c.staging() == []


async def test_the_original_folder_is_unchanged_by_the_mirror(tmp_path: Path):
    c = Copied(tmp_path, {"a.md": "a", "Labs/b.md": "b", ".hidden": "h"})
    before = _snapshot(c.folder)
    await c.mirror()
    await c.mirror()
    assert _snapshot(c.folder) == before


async def test_a_second_mirror_follows_added_changed_and_removed_files(tmp_path: Path):
    c = Copied(tmp_path, {"a.md": "a", "b.md": "b"})
    await c.mirror()
    c.write({"a.md": "a changed", "c.md": "c"})
    (c.folder / "b.md").unlink()
    run = await c.mirror()
    assert _files(c.copy) == _files(c.folder)
    assert {f.relative_path: f.status for f in run.result.files} == {
        "a.md": "indexed",
        "b.md": "missing",
        "c.md": "indexed",
    }
    assert not list(c.transfers.rglob("*.md"))
    assert not list(c.transfers.glob("set-aside-*")) + list(c.transfers.glob("done-*"))


def _rewrite_in_place(file: Path, text: str) -> None:
    """Other content of the same size under the same modification time."""
    before = file.stat()
    file.write_text(text)
    os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))


async def test_a_mirror_reads_a_file_that_kept_its_size_and_time(tmp_path: Path):
    c = Copied(tmp_path, {"a.md": "aaaa"})
    await c.mirror()
    _rewrite_in_place(c.folder / "a.md", "bbbb")
    assert [f.status for f in (await c.mirror()).result.files] == ["indexed"]
    assert [f.status for f in (await c.mirror()).result.files] == ["unchanged"]
    (row,) = await c.world.catalog.materials("os", "default")
    assert row.mtime_ns == (c.folder / "a.md").stat().st_mtime_ns


async def test_a_plain_run_reads_a_copy_swapped_in_before_the_run_stopped(
    tmp_path: Path, monkeypatch
):
    c = Copied(tmp_path, {"a.md": "aaaa"})
    await c.mirror()
    _rewrite_in_place(c.folder / "a.md", "bbbb")
    place = c.world.catalog.place_copy

    async def stopped(*args):
        await place(*args)
        raise RuntimeError("stopped after the swap")

    monkeypatch.setattr(c.world.catalog, "place_copy", stopped)
    with pytest.raises(RuntimeError, match="stopped"):
        await c.mirror()
    indexer = SourceIndexer(c.world.catalog, c.world.rag, c.world.evidence)
    assert [f.status for f in (await indexer.run("os", "default", None)).result.files] == [
        "indexed"
    ]


async def _mirrored_then_changed(tmp_path: Path) -> Copied:
    c = Copied(tmp_path, {"a.md": "a", "b.md": "b"})
    await c.mirror()
    c.write({"a.md": "a changed", "b.md": "b changed"})
    return c


def _on_second_copy(monkeypatch, then):
    real, calls = shutil.copy2, []

    def copy2(source, target, **kwargs):
        calls.append(source)
        if len(calls) == 2:
            then()
        return real(source, target, **kwargs)

    monkeypatch.setattr(shutil, "copy2", copy2)


async def test_a_cancel_during_the_mirror_keeps_the_previous_copy(tmp_path, monkeypatch):
    c = await _mirrored_then_changed(tmp_path)
    before, cancel = _snapshot(c.copy), asyncio.Event()
    _on_second_copy(monkeypatch, cancel.set)
    run = await c.mirror(cancel)
    assert run.stopped_on_cancel and run.result.files == []
    assert _snapshot(c.copy) == before and c.staging() == []


async def test_a_stopped_core_during_the_mirror_keeps_the_previous_copy(tmp_path, monkeypatch):
    c = await _mirrored_then_changed(tmp_path)
    before, copying = _snapshot(c.copy), threading.Event()

    def slow():
        copying.set()
        time.sleep(0.2)

    _on_second_copy(monkeypatch, slow)
    task = asyncio.create_task(c.mirror())
    await asyncio.to_thread(copying.wait)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert _snapshot(c.copy) == before and c.staging() == []


async def test_a_task_cancelled_during_the_swap_still_ends_with_one_whole_copy(
    tmp_path, monkeypatch
):
    c = await _mirrored_then_changed(tmp_path)
    old, new = _files(c.copy), _files(c.folder)
    real, swapping = os.rename, threading.Event()

    def rename(source, target):
        real(source, target)
        if not swapping.is_set():
            swapping.set()
            time.sleep(0.2)

    monkeypatch.setattr(os, "rename", rename)
    task = asyncio.create_task(c.mirror())
    await asyncio.to_thread(swapping.wait)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # The task ends only after the swap's thread has.
    assert _files(c.copy) in (old, new) and c.staging() == []


@pytest.mark.parametrize(("locked", "mode"), [("Labs", 0), ("Labs", 0o400), ("Labs/b.md", 0)])
async def test_a_folder_that_cannot_be_listed_or_a_file_that_cannot_be_read_fails_and_keeps_the_copy(
    tmp_path, locked, mode
):
    c = Copied(tmp_path, {"a.md": "a", "Labs/b.md": "b"})
    await c.mirror()
    before = _snapshot(c.copy)
    was = stat.S_IMODE((c.folder / locked).stat().st_mode)
    (c.folder / locked).chmod(mode)
    try:
        with pytest.raises(CopyFailed, match="Labs"):
            await c.mirror()
    finally:
        (c.folder / locked).chmod(was)
    assert _snapshot(c.copy) == before and c.staging() == []


async def test_an_unreachable_folder_fails_and_keeps_the_copy(tmp_path: Path):
    c = Copied(tmp_path, {"a.md": "a"})
    await c.mirror()
    before = _snapshot(c.copy)
    c.folder.rename(tmp_path / "unplugged")
    with pytest.raises(CopyFailed, match=f"cannot reach {c.folder}"):
        await c.mirror()
    assert _snapshot(c.copy) == before


async def test_an_empty_folder_is_never_copied(tmp_path: Path):
    c = Copied(tmp_path)
    refused = f"{c.folder} holds no file to index — "
    with pytest.raises(CopyFailed, match=f"{refused}nothing was copied"):
        await c.mirror()
    assert not c.copy.exists() and c.staging() == []
    c.write({"a.md": "a"})
    await c.mirror()
    before = _snapshot(c.copy)
    (c.folder / "a.md").unlink()
    with pytest.raises(CopyFailed, match=f"{refused}the copy is unchanged"):
        await c.mirror()
    assert _snapshot(c.copy) == before


def _copy_holds(c: Copied) -> dict[str, bytes]:
    return {k: v[0] for k, v in _files(c.copy).items()}


async def test_the_mirror_applies_the_originals_rules_and_keeps_them(tmp_path: Path):
    c = Copied(
        tmp_path,
        {"a.md": "a", "draft.md": "d", "lab/b.md": "b", ".groundly/ignore": "draft.md\nlab/\n"},
    )
    run = await c.mirror()
    assert _copy_holds(c) == {"a.md": b"a", ".groundly/ignore": b"draft.md\nlab/\n"}
    assert [f.relative_path for f in run.result.files] == ["a.md"]


async def test_a_copy_without_rules_drops_the_old_ones(tmp_path: Path):
    c = Copied(tmp_path, {"a.md": "a", "draft.md": "d", ".groundly/ignore": "draft.md\n"})
    await c.mirror()
    (c.folder / ".groundly" / "ignore").unlink()
    run = await c.mirror()
    assert _copy_holds(c) == {"a.md": b"a", "draft.md": b"d"}
    assert {f.relative_path: f.status for f in run.result.files} == {
        "a.md": "unchanged",
        "draft.md": "indexed",
    }


async def test_rules_that_ignore_everything_empty_the_copy(tmp_path: Path):
    c = Copied(tmp_path, {"a.md": "a", "lab/b.md": "b"})
    await c.mirror()
    c.write({".groundly/ignore": "*.md\n"})
    run = await c.mirror()
    assert _copy_holds(c) == {".groundly/ignore": b"*.md\n"}
    assert {f.relative_path: f.status for f in run.result.files} == {
        "a.md": "ignored",
        "lab/b.md": "ignored",
    }
    assert c.world.rag.held == {}


@pytest.mark.parametrize("rules", [None, "lab/\n"], ids=["no rules", "an ignored empty folder"])
async def test_an_empty_original_still_fails(tmp_path: Path, rules):
    c = Copied(tmp_path, {"a.md": "a"})
    await c.mirror()
    before = _snapshot(c.copy)
    (c.folder / "a.md").unlink()
    if rules:
        (c.folder / "lab").mkdir()
        c.write({".groundly/ignore": rules})
    with pytest.raises(CopyFailed, match=f"{c.folder} holds no file"):
        await c.mirror()
    assert _snapshot(c.copy) == before and c.staging() == []


async def test_the_copy_gets_the_bytes_that_were_checked(tmp_path, monkeypatch):
    c = Copied(tmp_path, {"a.md": "a", "b.md": "b", ".groundly/ignore": "# checked\n"})
    _on_second_copy(monkeypatch, lambda: c.write({".groundly/ignore": "*.md\n"}))
    await c.mirror()
    assert _copy_holds(c) == {"a.md": b"a", "b.md": b"b", ".groundly/ignore": b"# checked\n"}


async def test_a_swap_whose_second_rename_fails_puts_the_copy_back(tmp_path, monkeypatch):
    c = await _mirrored_then_changed(tmp_path)
    before = _snapshot(c.copy)
    real, calls = os.rename, []

    def rename(source, target):
        calls.append(source)
        if len(calls) == 2:
            raise OSError(errno.EIO, "no")
        real(source, target)

    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(CopyFailed):
        await c.mirror()
    assert _snapshot(c.copy) == before and c.staging() == []


async def test_a_full_disk_fails_and_keeps_the_copy(tmp_path, monkeypatch):
    c = await _mirrored_then_changed(tmp_path)
    before = _snapshot(c.copy)

    def copy2(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copy2", copy2)
    with pytest.raises(CopyFailed, match="the disk is full"):
        await c.mirror()
    assert _snapshot(c.copy) == before and c.staging() == []


@pytest.mark.skipif(not hasattr(os, "chflags"), reason="file flags are a BSD and macOS feature")
async def test_a_locked_file_does_not_lock_the_copy(tmp_path: Path):
    c = Copied(tmp_path, {"a.md": "a"})
    os.chflags(c.folder / "a.md", stat.UF_IMMUTABLE)
    try:
        await c.mirror()
        await c.mirror()
        c.world.registry.remove("os")  # raises while anything under it is locked
    finally:
        os.chflags(c.folder / "a.md", 0)


async def test_a_copy_that_cannot_be_put_back_is_said_to_be_set_aside(tmp_path: Path, monkeypatch):
    c = await _mirrored_then_changed(tmp_path)
    real, calls = os.rename, []

    def rename(source, target):
        calls.append(source)
        if len(calls) in (2, 3):  # swapping the new copy in, then putting the old one back
            raise OSError(13, "denied", str(source))
        real(source, target)

    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(CopyFailed) as failed:
        await c.mirror()
    assert str(failed.value) == (
        "the copy of course in os is set aside: it could not be put back (EACCES) — run "
        "`groundly stop`, then `groundly start` to bring it back, before you import or index "
        "os again"
    )
    monkeypatch.undo()
    assert not c.copy.exists()
    c.world.registry.recover()
    assert (c.copy / "a.md").read_text() == "a"


class _MultiIndexRag(FakeRag):
    """Keeps held revisions per index, and can run a callback during `prune_cache`."""

    def __init__(self, *, fail=(), on_prune=None, fail_prune=False, cancel_on_indexed=None):
        super().__init__(fail=fail)
        self.by_index: dict[str, dict[tuple[str, str], str]] = {}
        self._on_prune = on_prune
        self._fail_prune = fail_prune
        self._cancel_on_indexed = cancel_on_indexed

    async def indexed(self, subject, index):
        self.asked.append(index)
        if self._cancel_on_indexed is not None:
            self._cancel_on_indexed.set()
        files = [
            RagIndexedFile(source=src, relative_path=rel, sha256=sha)
            for (src, rel), sha in self.by_index.get(index, {}).items()
        ]
        title = {"default": "Standard", "by-line": "By line"}.get(index, index)
        return RagIndexedResponse(title=title, files=files)

    async def index(self, request, accepted=None):
        self.requests.append(request)
        bucket = self.by_index.setdefault(request.representation, {})
        for f in request.files:
            failed = f.relative_path in self.fail
            if failed:
                bucket.pop((f.source, f.relative_path), None)
            else:
                bucket[(f.source, f.relative_path)] = f.sha256
            yield RagFileOutcome(
                source=f.source,
                relative_path=f.relative_path,
                status="failed" if failed else "indexed",
                pages=1,
                chunks=1,
                error="broken" if failed else None,
                sha256=None if failed else f.sha256,
            )
        yield RagIndexDone(done=True, cancelled=False)

    async def prune_cache(self, subject, current, removed):
        if self._on_prune is not None:
            await self._on_prune(subject, removed)
        for bucket in self.by_index.values():
            for f in removed:
                bucket.pop((f.source, f.relative_path), None)
        if self._fail_prune:
            raise RagFailed("prune failed")
        return []


def _sql_world(tmp_path: Path, rag: FakeRag) -> tuple[World, Path]:
    store = SqlSubjectStore(SubjectDatabase(tmp_path / "home"))
    world = World(tmp_path, rag=rag, store=store)
    folder = (tmp_path / "course").resolve()
    folder.mkdir()
    (folder / "a.md").write_text("v1")
    link_source(world.registry, "os", folder, "src")
    return world, folder


async def test_a_run_of_one_index_leaves_the_other_waiting(tmp_path: Path):
    rag = _MultiIndexRag()
    world, folder = _sql_world(tmp_path, rag)
    await world.index("os", index="default")
    await world.index("os", index="by-line")
    by_line_before = await world.store.materials("os", "by-line")

    (folder / "a.md").write_text("v2")
    await world.index("os", index="default")

    (default_m,) = await world.store.materials("os", "default")
    (by_line_m,) = await world.store.materials("os", "by-line")
    assert default_m.searchable
    assert by_line_m.waiting and by_line_m.changed and not by_line_m.searchable
    assert by_line_m.sha256 != by_line_before[0].sha256
    assert by_line_m.indexed_at is None


@pytest.mark.parametrize("outcome", ["succeeded", "failed", "cancelled"])
@pytest.mark.parametrize("active_searchable", [True, False])
async def test_a_second_build_never_changes_the_active_index(
    tmp_path: Path, outcome: str, active_searchable: bool
):
    rag = _MultiIndexRag(fail={"a.md"} if outcome == "failed" else ())
    world, folder = _sql_world(tmp_path, rag)
    rag.fail = set()
    await world.index("os", index="default")
    if not active_searchable:
        (folder / "a.md").write_text("v2")  # default now has nothing searchable
        await world.store.save("os", "default", [])

    rag.fail = {"a.md"} if outcome == "failed" else set()
    cancel = asyncio.Event()
    if outcome == "cancelled":
        cancel.set()
    indexer = SourceIndexer(world.catalog, rag, world.evidence)
    await indexer.run("os", "by-line", None, None, cancel)

    active = [i.name for i, _ in await world.store.indexes("os") if i.active]
    assert active == ["default"]


async def test_a_cancel_during_the_scan_of_a_recorded_second_index_records_it(tmp_path: Path):
    cancel = asyncio.Event()
    rag = _MultiIndexRag(cancel_on_indexed=cancel)
    world, folder = _sql_world(tmp_path, rag)
    rag._cancel_on_indexed = None
    await world.index("os", index="default")

    # Unrecorded second index: cancelled during scan records nothing.
    rag._cancel_on_indexed = cancel
    indexer = SourceIndexer(world.catalog, rag, world.evidence)
    run = await indexer.run("os", "by-line", None, None, cancel)
    assert run.stopped_on_cancel
    assert [i.name for i, _ in await world.store.indexes("os")] == ["default"]

    # Record by-line (not active), add a file, then cancel during its scan: records what it found.
    cancel.clear()
    rag._cancel_on_indexed = None
    await world.index("os", index="by-line")
    (folder / "b.md").write_text("new file")
    rag._cancel_on_indexed = cancel
    run = await indexer.run("os", "by-line", None, None, cancel)
    assert run.stopped_on_cancel
    paths = [m.relative_path for m in await world.store.materials("os", "by-line")]
    assert paths == ["a.md", "b.md"]


@pytest.mark.parametrize("fail_prune", [False, True])
async def test_the_cleanup_drops_outcomes_before_passages(tmp_path: Path, fail_prune: bool):
    seen_before_prune: list[dict[str, str | None]] = []

    async def inspect_before_prune(subject: str, removed):
        assert [(f.source, f.relative_path) for f in removed] == [("src", "b.md")]
        seen_before_prune.append(
            {
                idx: next(
                    m.status
                    for m in await world.store.materials(subject, idx)
                    if m.relative_path == "b.md"
                )
                for idx in ("default", "by-line")
            }
        )

    rag = _MultiIndexRag()
    world, folder = _sql_world(tmp_path, rag)
    (folder / "b.md").write_text("remove me")
    await world.index("os", index="default")
    await world.index("os", index="by-line")

    rag._on_prune = inspect_before_prune
    rag._fail_prune = fail_prune
    (folder / "b.md").unlink()
    run = await SourceIndexer(world.catalog, rag, world.evidence).run("os", "default", None)
    assert seen_before_prune == [{"default": None, "by-line": None}]
    if fail_prune:
        assert "prune_failed" in run.cache_warnings
    for idx in ("default", "by-line"):
        b = next(m for m in await world.store.materials("os", idx) if m.relative_path == "b.md")
        assert b.status is None
