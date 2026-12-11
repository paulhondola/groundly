import os
from pathlib import Path

import pytest
from groundly_server.modules.indexing.application import digest, walk_source
from groundly_server.modules.indexing.domain import (
    DiskFile,
    FileClass,
    Recorded,
    SourcePlan,
    plan_source,
)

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
    assert [f.relative_path for f in plan.to_index()] == ["b", "d"]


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
    assert plan.to_index() == plan.files


def test_a_returned_file_is_marked_available_without_reprocessing():
    recorded = {"a": _rec("x", available=False)}
    plan = plan_source("s", {"a": DiskFile("a", P, 5, 9)}, recorded, _no_read)
    assert plan.files[0].cls is FileClass.RETURNED
    assert plan.to_index() == []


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
    assert plan.files[0].error is not None and plan.files[0].error.startswith("cannot read: ")
    assert plan.to_index() == []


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


@pytest.mark.skipif(os.geteuid() == 0, reason="root can list any folder")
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
    assert walk.unlisted == ["locked"] and list(walk.files) == ["ok/a.pdf"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root can list any folder")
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
