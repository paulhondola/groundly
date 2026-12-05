"""Writing a backup: a mirror folder of every course plus config.toml, indexed by
backup.json, written last. Real SQLite; courses seeded directly (no pipeline)."""

import hashlib
import json
import os
import shutil
import sqlite3

import pytest

from groundly.core import backup
from groundly.core.backup import (
    BackupError,
    BackupIndex,
    BusyError,
    ForeignBackupError,
    install_id,
    machine_lock,
    read_index,
    read_state,
    run_backup,
)
from groundly.core.paths import groundly_home, subject_dir
from groundly.core.progress import AnswerWrite, ProgressStore
from tests.conftest import seed_course, use


def _files(folder):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _add_attempt(name):
    ProgressStore(subject_dir(name) / "progress.db").add_attempt(
        "tok", None, [AnswerWrite(1, 1, "single", [0], True)]
    )


def test_backup_writes_allowlist_only(home, tmp_path):
    seed_course("apd")
    (groundly_home() / "remote.db").write_bytes(b"x")
    (groundly_home() / "activity.db").write_bytes(b"x")
    (groundly_home() / "start.json").write_text("{}")
    (groundly_home() / "models").mkdir()
    (groundly_home() / "models" / "w.bin").write_bytes(b"x")
    (subject_dir("apd") / "materials" / "orphan.pdf").write_bytes(b"not indexed")
    install_id()
    seen = []

    run_backup(tmp_path / "bk", on_course=seen.append)

    assert seen == ["apd"]

    assert _files(tmp_path / "bk") == [
        "apd/manifest.json",
        "apd/materials/lec.pdf",
        "apd/progress.db",
        "apd/store.db",
        "backup.json",
        "config.toml",
    ]
    assert not (groundly_home() / ".backup-work").exists()


def test_index_hashes_match_files(home, tmp_path):
    seed_course("apd")
    dest = tmp_path / "bk"
    run_backup(dest)

    index = read_index(dest)
    assert index is not None and index.format == backup.BACKUP_FORMAT
    assert index.install_id == install_id()
    course = index.courses["apd"]
    assert course.manifest == _sha(dest / "apd" / "manifest.json")
    assert course.store == _sha(dest / "apd" / "store.db")
    assert course.progress == _sha(dest / "apd" / "progress.db")
    assert course.materials == {"lec.pdf": _sha(dest / "apd" / "materials" / "lec.pdf")}


def test_unchanged_course_is_not_rewritten(home, tmp_path):
    seed_course("apd")
    dest = tmp_path / "bk"
    run_backup(dest)
    mtime = (dest / "apd" / "store.db").stat().st_mtime_ns

    result = run_backup(dest)

    assert result.unchanged == ["apd"] and result.written == []
    assert (dest / "apd" / "store.db").stat().st_mtime_ns == mtime


def test_progress_change_rewrites_course(home, tmp_path):
    seed_course("apd")
    dest = tmp_path / "bk"
    run_backup(dest)
    _add_attempt("apd")

    result = run_backup(dest)

    assert result.written == ["apd"]
    assert read_index(dest).courses["apd"].progress == _sha(dest / "apd" / "progress.db")


def _assert_index_matches_files(dest):
    index = read_index(dest)
    expected = ["backup.json", "config.toml"]
    for name, course in index.courses.items():
        expected += [f"{name}/{f}" for f in ("manifest.json", "progress.db", "store.db")]
        expected += [f"{name}/materials/{m}" for m in course.materials]
        for m, sha in course.materials.items():
            assert _sha(dest / name / "materials" / m) == sha
    assert _files(dest) == sorted(expected)


def test_course_renamed_by_case_only_stays_backed_up(home, tmp_path):
    seed_course("APD")
    dest = tmp_path / "bk"
    run_backup(dest)
    os.rename(subject_dir("APD"), home / "apd-tmp")
    os.rename(home / "apd-tmp", home / "apd")

    run_backup(dest)

    assert set(read_index(dest).courses) == {"apd"}
    _assert_index_matches_files(dest)


def test_material_renamed_by_case_only_stays_backed_up(home, tmp_path):
    seed_course("apd", filename="Lec.pdf")
    dest = tmp_path / "bk"
    run_backup(dest)
    materials = subject_dir("apd") / "materials"
    os.rename(materials / "Lec.pdf", materials / "tmp.pdf")
    os.rename(materials / "tmp.pdf", materials / "lec.pdf")
    conn = sqlite3.connect(subject_dir("apd") / "store.db")
    conn.execute("UPDATE materials SET filename = 'lec.pdf'")
    conn.commit()
    conn.close()

    run_backup(dest)

    assert list(read_index(dest).courses["apd"].materials) == ["lec.pdf"]
    _assert_index_matches_files(dest)


def test_files_missing_from_the_folder_are_written_again(home, tmp_path):
    seed_course("apd")
    dest = tmp_path / "bk"
    run_backup(dest)
    (dest / "apd" / "store.db").unlink()
    (dest / "apd" / "materials" / "lec.pdf").unlink()

    result = run_backup(dest)

    assert result.written == ["apd"]
    _assert_index_matches_files(dest)
    assert read_index(dest).courses["apd"].store == _sha(dest / "apd" / "store.db")


def test_course_without_progress_db_gets_an_empty_one(home, tmp_path):
    seed_course("apd")
    (subject_dir("apd") / "progress.db").unlink()

    run_backup(tmp_path / "bk")

    copy = sqlite3.connect(tmp_path / "bk" / "apd" / "progress.db")
    assert copy.execute("SELECT COUNT(*) FROM attempts").fetchone() == (0,)
    copy.close()


def test_removed_course_and_material_are_pruned(home, tmp_path):
    seed_course("apd")
    seed_course("os", filename="a.pdf", content=b"a")
    seed_course("os", filename="b.pdf", content=b"b")
    dest = tmp_path / "bk"
    run_backup(dest)
    (dest / "apd" / "notes.txt").write_text("the student's own file")  # not named by the index

    shutil.rmtree(subject_dir("apd"))
    conn = sqlite3.connect(subject_dir("os") / "store.db")
    conn.execute("DELETE FROM materials WHERE filename = 'b.pdf'")
    conn.commit()
    conn.close()
    (subject_dir("os") / "materials" / "b.pdf").unlink()

    result = run_backup(dest)

    assert result.removed == ["apd"] and result.written == ["os"]
    assert _files(dest) == [
        "apd/notes.txt",
        "backup.json",
        "config.toml",
        "os/manifest.json",
        "os/materials/a.pdf",
        "os/progress.db",
        "os/store.db",
    ]
    assert set(read_index(dest).courses) == {"os"}


def test_hidden_files_leave_a_folder_empty(home, tmp_path):
    seed_course("apd")
    dest = tmp_path / "bk"
    dest.mkdir()
    (dest / ".DS_Store").write_bytes(b"finder")

    run_backup(dest)

    assert (dest / ".DS_Store").read_bytes() == b"finder"
    assert read_index(dest) is not None


def test_backup_refuses_non_empty_folder_without_index(home, tmp_path):
    seed_course("apd")
    dest = tmp_path / "Documents"
    dest.mkdir()
    (dest / "taxes.pdf").write_bytes(b"x")

    with pytest.raises(BackupError, match="holds other files and no backup.json"):
        run_backup(dest)
    assert _files(dest) == ["taxes.pdf"]


def test_backup_refuses_inside_or_containing_home(home, tmp_path):
    seed_course("apd")
    with pytest.raises(BackupError, match="must not be inside Groundly's own folder"):
        run_backup(home / "bk")
    with pytest.raises(BackupError, match="must not be inside Groundly's own folder"):
        run_backup(home)
    with pytest.raises(BackupError, match="must not contain Groundly's own folder"):
        run_backup(tmp_path)
    assert not (home / "bk").exists()


def test_backup_refuses_when_parent_missing(home, tmp_path):
    seed_course("apd")
    dest = tmp_path / "gone" / "Groundly"

    with pytest.raises(BackupError) as exc:
        run_backup(dest)

    assert str(exc.value) == (
        f"the backup folder's parent {dest.parent} does not exist — is the drive connected?"
    )
    assert not (tmp_path / "gone").exists()


def test_foreign_backup_needs_replace(two_homes, tmp_path):
    _, home_b = two_homes
    dest = tmp_path / "bk"
    seed_course("apd")
    seed_course("os")
    run_backup(dest)
    theirs = read_index(dest)

    use(home_b)
    seed_course("db")
    with pytest.raises(ForeignBackupError) as exc:
        run_backup(dest)
    assert (exc.value.machine, exc.value.courses, exc.value.created_at) == (
        theirs.machine,
        2,
        theirs.created_at,
    )
    assert read_index(dest) == theirs

    result = run_backup(dest, replace_foreign=True)

    assert result.written == ["db"] and sorted(result.removed) == ["apd", "os"]
    assert read_index(dest).install_id == install_id() != theirs.install_id


def test_second_runner_gets_busy(home, tmp_path):
    seed_course("apd")
    with machine_lock(), pytest.raises(BusyError, match="^a backup or restore is already running$"):
        run_backup(tmp_path / "bk")
    assert not (tmp_path / "bk").exists()


def test_no_tmp_files_left_and_index_last(home, tmp_path, monkeypatch):
    seed_course("apd")
    replaced = []
    real_replace = os.replace

    def recording_replace(src, dst):
        replaced.append((os.path.basename(src), os.path.basename(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(backup.os, "replace", recording_replace)
    dest = tmp_path / "bk"
    run_backup(dest)

    in_dest = [(s, d) for s, d in replaced if d != "backup-state.json"]
    assert all(s == f".{d}.tmp" for s, d in in_dest)
    assert in_dest[-1][1] == "backup.json"
    assert not [p for p in dest.rglob("*") if p.name.endswith(".tmp")]


def test_backup_while_store_is_open_is_consistent(home, tmp_path):
    seed_course("apd")
    writer = sqlite3.connect(subject_dir("apd") / "store.db", isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("DELETE FROM chunks")
    try:
        run_backup(tmp_path / "bk")
    finally:
        writer.execute("ROLLBACK")
        writer.close()

    copy = tmp_path / "bk" / "apd" / "store.db"
    conn = sqlite3.connect(f"file:{copy}?mode=ro&immutable=1", uri=True)
    assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    conn.close()
    assert not [p for p in (tmp_path / "bk").rglob("*") if p.name.endswith(("-wal", "-shm"))]


def test_run_records_its_outcome(home, tmp_path):
    seed_course("apd")
    dest = tmp_path / "bk"
    run_backup(dest)
    state = read_state()
    assert state["ok"] is True and state["error"] is None and state["dir"] == str(dest)
    assert state["blocked_machine"] is None and state["finished_at"]

    with pytest.raises(BackupError):
        run_backup(tmp_path / "gone" / "bk")
    state = read_state()
    assert state["ok"] is False and "does not exist" in state["error"]

    index = read_index(dest).model_dump()
    index["install_id"], index["machine"] = "f" * 32, "laptop"
    (dest / "backup.json").write_text(json.dumps(index))
    with pytest.raises(ForeignBackupError):
        run_backup(dest)
    assert read_state()["blocked_machine"] == "laptop"

    before = read_state()
    with machine_lock(), pytest.raises(BusyError):
        run_backup(dest)
    assert read_state() == before  # the run holding the lock records, not this one


def test_read_state_is_empty_when_absent_or_unreadable(home):
    assert read_state() == {}
    backup.state_path().write_text("not json")
    assert read_state() == {}


def test_read_index_refuses_bad_files(home, tmp_path):
    assert read_index(tmp_path) is None
    (tmp_path / "backup.json").write_text("{")
    with pytest.raises(BackupError, match="backup.json"):
        read_index(tmp_path)

    index = BackupIndex(
        format=backup.BACKUP_FORMAT + 1,
        groundly_version="9",
        created_at="2026-12-05T00:00:00+00:00",
        install_id="a" * 32,
        machine="m",
        courses={},
    )
    (tmp_path / "backup.json").write_text(index.model_dump_json())
    with pytest.raises(BackupError, match="newer"):
        read_index(tmp_path)

    (tmp_path / "backup.json").write_bytes(b" " * (4 * 1024 * 1024 + 1))
    with pytest.raises(BackupError, match="too large"):
        read_index(tmp_path)


def test_index_names_that_escape_the_folder_are_refused(home, tmp_path):
    good = {"manifest": "a" * 64, "store": "a" * 64, "progress": "a" * 64, "materials": {}}
    for courses in ({"../x": good}, {"apd": {**good, "materials": {"../../x": "a" * 64}}}):
        raw = {
            "format": 1,
            "groundly_version": "1",
            "created_at": "2026-12-05T00:00:00+00:00",
            "install_id": "a" * 32,
            "machine": "m",
            "courses": courses,
        }
        (tmp_path / "backup.json").write_text(json.dumps(raw))
        with pytest.raises(BackupError):
            read_index(tmp_path)


def test_install_id_is_stable_private_and_adoptable(home):
    first = install_id()
    assert first == install_id() and len(first) == 32
    assert (home / "install-id").stat().st_mode & 0o777 == 0o600
    backup.adopt_install_id("b" * 32)
    assert install_id() == "b" * 32


def _raw_index(**over):
    raw = {
        "format": 1,
        "groundly_version": "1",
        "created_at": "2026-12-05T00:00:00+00:00",
        "install_id": "a" * 32,
        "machine": "m",
        "courses": {},
    }
    return json.dumps({**raw, **over})


@pytest.mark.parametrize("name", ["C:x", "a:b"])
def test_index_material_names_naming_a_drive_are_refused(home, tmp_path, name):
    good = {"manifest": "a" * 64, "store": "a" * 64, "progress": "a" * 64}
    course = {**good, "materials": {name: "a" * 64}}
    (tmp_path / "backup.json").write_text(_raw_index(courses={"apd": course}))
    with pytest.raises(BackupError, match="not a plain file name"):
        read_index(tmp_path)


def test_a_damaged_index_names_its_first_error_only(home, tmp_path):
    (tmp_path / "backup.json").write_text(_raw_index(install_id="nope"))
    with pytest.raises(BackupError) as exc:
        read_index(tmp_path)
    assert "install_id" in str(exc.value)
    assert "errors.pydantic.dev" not in str(exc.value)

    (tmp_path / "backup.json").write_text(_raw_index(created_at="x" * 65))
    with pytest.raises(BackupError, match="created_at"):
        read_index(tmp_path)

    # a deep stack parses this and fails the shape check; a shallow one hits RecursionError
    (tmp_path / "backup.json").write_text("[" * 100_000 + "]" * 100_000)
    with pytest.raises(BackupError, match="backup.json is damaged — "):
        read_index(tmp_path)


def test_an_install_id_that_is_not_a_file_is_named(home):
    (home / "install-id").mkdir()
    with pytest.raises(BackupError, match="install-id is not a readable install id file"):
        install_id()


def test_one_broken_course_leaves_the_others_backed_up(two_homes, tmp_path):
    from groundly.core.restore import open_source, restore

    _, home_b = two_homes
    dest = tmp_path / "bk"
    for name in ("apd", "bad", "gac"):
        seed_course(name)
    run_backup(dest)
    _add_attempt("apd")
    _add_attempt("gac")
    store_db = subject_dir("bad") / "store.db"
    for side in ("-wal", "-shm"):
        store_db.with_name(store_db.name + side).unlink(missing_ok=True)
    store_db.write_bytes(b"not a database" * 100)

    result = run_backup(dest)

    assert result.written == ["apd", "gac"] and list(result.failed) == ["bad"]
    state = read_state()
    assert state["ok"] is False and "course bad could not be backed up" in state["error"]
    assert "bad" in read_index(dest).courses  # its previous copy is still restorable
    use(home_b)
    with open_source([dest]) as src:
        restored = restore(
            src, ["apd", "bad", "gac"], replace=set(), restore_config=False, reembed=None
        )
    assert restored.restored == ["apd", "bad", "gac"]


def test_a_symlinked_materials_folder_is_never_written_or_pruned_through(home, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "lec.pdf").write_bytes(b"someone else's file")
    seed_course("apd")
    seed_course("gac")
    dest = tmp_path / "bk"
    run_backup(dest)
    shutil.rmtree(dest / "apd" / "materials")
    (dest / "apd" / "materials").symlink_to(outside)

    _add_attempt("apd")
    result = run_backup(dest)
    assert "is a symlink or not a folder" in result.failed["apd"]

    shutil.rmtree(subject_dir("apd"))
    result = run_backup(dest)
    assert "is a symlink or not a folder" in result.failed["apd"]
    assert (outside / "lec.pdf").read_bytes() == b"someone else's file"


def test_an_unwritable_folder_is_a_named_backup_error(home, tmp_path):
    seed_course("apd")
    parent = tmp_path / "locked"
    parent.mkdir()
    parent.chmod(0o500)
    try:
        with pytest.raises(BackupError, match=f"backup to {parent / 'bk'} failed"):
            run_backup(parent / "bk")
    finally:
        parent.chmod(0o700)


def test_home_named_in_another_case_is_still_groundlys_folder(home, tmp_path):
    other_case = home.parent / home.name.upper()
    if not other_case.exists():
        pytest.skip("case-sensitive filesystem")
    seed_course("apd")
    with pytest.raises(BackupError, match="must not be inside Groundly's own folder"):
        run_backup(other_case / "sub")


def test_a_home_path_with_uri_characters_backs_up(monkeypatch, tmp_path):
    home = tmp_path / "a?b#c"
    home.mkdir()
    monkeypatch.setenv("GROUNDLY_HOME", str(home))
    seed_course("apd")
    run_backup(tmp_path / "bk")
    assert read_index(tmp_path / "bk").courses["apd"].materials
