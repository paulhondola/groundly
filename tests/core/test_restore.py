"""Restoring a backup: a folder or Drive's zips of one, checked course by course against
backup.json and the import checks, each course placed whole or not at all. Backups are made
with run_backup in home A, then restored into home B."""

import errno
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import zipfile

import pytest

from groundly.core import backup, bundle
from groundly.core import restore as restore_mod
from groundly.core.backup import BackupError, BusyError, machine_lock, read_index, run_backup
from groundly.core.config import load_settings, set_key
from groundly.core.manifest import Embedding, Manifest
from groundly.core.paths import groundly_home, subject_dir
from groundly.core.progress import AnswerWrite, ProgressStore
from groundly.core.restore import CoursePreview, inspect, open_source, restore
from groundly.core.store import SubjectStore
from groundly.core.subject import Subject
from groundly.retrieval.vector import search
from tests.conftest import StubEmbedder, seed_course, use

PAGE_PIN = (
    "built with a different embedding model — run `groundly restore` in a terminal to re-embed it"
)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _backup(home_a, dest, names=("apd", "gac")):
    use(home_a)
    for name in names:
        seed_course(name, content=f"{name} lecture".encode())
    ProgressStore(subject_dir("apd") / "progress.db").add_attempt(
        "tok", None, [AnswerWrite(1, 1, "single", [0], True)]
    )
    run_backup(dest)
    return read_index(dest)


def _restore(paths, courses=("apd", "gac"), **kw):
    kw.setdefault("replace", set())
    kw.setdefault("restore_config", False)
    kw.setdefault("reembed", None)
    with open_source(paths) as src:
        return restore(src, list(courses), **kw)


def _restamp(dest, name, field, path):
    """Record path's current hash in backup.json, as a tamperer would."""
    raw = json.loads((dest / "backup.json").read_text())
    raw["courses"][name][field] = _sha(path)
    (dest / "backup.json").write_text(json.dumps(raw))


def _edit_db(path, *statements):
    conn = sqlite3.connect(path)
    try:
        for s in statements:
            conn.execute(s)
        conn.commit()
    finally:
        conn.close()
    for side in ("-wal", "-shm"):
        path.with_name(path.name + side).unlink(missing_ok=True)


def _imports_left():
    imports = groundly_home() / ".imports"
    return list(imports.iterdir()) if imports.exists() else []


def test_round_trip_restores_courses_and_history(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    use(home_b)

    with open_source([dest]) as src:
        previews, problems = inspect(src)
        assert problems == []
        assert [(p.name, p.status, p.tests, p.pin_matches) for p in previews] == [
            ("apd", "new", 1, True),
            ("gac", "new", 0, True),
        ]
        assert all(p.bytes > 0 for p in previews)
        result = restore(
            src,
            ["apd", "gac"],
            replace=set(),
            restore_config=False,
            reembed=lambda p: pytest.fail("a matching pin must not re-embed"),
        )

    assert result.restored == ["apd", "gac"]
    assert result.skipped == {} and result.failed == {}
    for name in ("apd", "gac"):
        a, b = (
            ProgressStore(home_a / name / "progress.db"),
            ProgressStore(home_b / name / "progress.db"),
        )
        assert a.attempts() == b.attempts()
        assert a.answers() == b.answers()
        assert (home_b / name / "materials" / "lec.pdf").read_bytes() == f"{name} lecture".encode()
    assert len(ProgressStore(home_b / "apd" / "progress.db").attempts()) == 1
    assert search("apd", "deadlock", rerank=False, embedder=StubEmbedder())
    assert _imports_left() == []


def test_restore_from_split_zips(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    parts = tmp_path / "Groundly-001.zip", tmp_path / "Groundly-002.zip"
    files = sorted(p for p in dest.rglob("*") if p.is_file())
    with zipfile.ZipFile(parts[0], "w") as z1, zipfile.ZipFile(parts[1], "w") as z2:
        z1.writestr("Groundly/", "")  # Drive lists folders as entries too
        for i, path in enumerate(files):
            (z1, z2)[i % 2].write(path, "Groundly/" + path.relative_to(dest).as_posix())
    use(home_b)

    result = _restore(list(parts))

    assert result.restored == ["apd", "gac"], result.failed
    assert len(ProgressStore(home_b / "apd" / "progress.db").attempts()) == 1
    assert _imports_left() == []


def test_restore_names_a_share_bundle(home, tmp_path):
    seed_course("apd")
    bundle.export_subject(Subject("apd"), tmp_path / "apd.groundly")

    _refused(
        [tmp_path / "apd.groundly"], "this is a share bundle — import it with `groundly import`"
    )


def _refused(paths, match):
    with pytest.raises(BackupError, match=match), open_source(paths):
        pass


def _zip_with(path, *entries):
    with zipfile.ZipFile(path, "w") as zf:
        for entry in entries:
            if isinstance(entry, zipfile.ZipInfo):
                zf.writestr(entry, "lec.pdf")
            else:
                zf.writestr(entry, "{}")
    return path


def _symlink_entry(name):
    info = zipfile.ZipInfo(name)
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    return info


@pytest.mark.filterwarnings("ignore:Duplicate name")
@pytest.mark.parametrize(
    ("entry", "cause"),
    [
        ("../x", "escapes"),
        ("/etc/passwd", "unsafe path"),
        ("apd/evil.sh", "'apd/evil.sh' is outside the backup allowlist — rejected"),
        ("apd/materials/sub/x.pdf", "outside the backup allowlist"),
        ("bad name/store.db", "outside the backup allowlist"),
        ("remote.db", "outside the backup allowlist"),
        ("apd/store.db-wal", "outside the backup allowlist"),
        (_symlink_entry("apd/materials/l.pdf"), "symlink"),
        ("backup.json", "appears twice"),
    ],
)
def test_zip_slip_and_allowlist_refused(home, tmp_path, entry, cause):
    path = _zip_with(tmp_path / "bk.zip", "backup.json", entry)
    _refused([path], cause)
    assert _imports_left() == []


def test_duplicate_across_parts_refused(home, tmp_path):
    z1 = _zip_with(tmp_path / "1.zip", "Groundly/backup.json", "Groundly/apd/store.db")
    z2 = _zip_with(tmp_path / "2.zip", "Groundly/apd/store.db")
    _refused([z1, z2], "'apd/store.db' appears twice")


def test_not_a_backup_refused(home, tmp_path):
    z = _zip_with(tmp_path / "x.zip", "apd/store.db")
    _refused([z], r"is not a Groundly backup \(no backup.json\)")
    (tmp_path / "folder").mkdir()
    _refused([tmp_path / "folder"], r"is not a Groundly backup \(no backup.json\)")


def test_folder_with_a_symlink_refused(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    (dest / "apd" / "materials" / "l.pdf").symlink_to(tmp_path / "elsewhere")
    use(home_b)
    _refused([dest], "symlink")


def test_folder_reached_through_a_symlink_is_read(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    (tmp_path / "link").symlink_to(dest)
    use(home_b)
    assert _restore([tmp_path / "link"]).restored == ["apd", "gac"]


def _free(monkeypatch, n):
    monkeypatch.setattr(
        restore_mod.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10**12, 0, n)
    )


def test_zip_needs_twice_its_size_free(home, tmp_path, monkeypatch):
    path = _zip_with(tmp_path / "bk.zip", "backup.json", "apd/store.db")  # 4 bytes declared
    _free(monkeypatch, 5)
    _refused([path], "backup needs 8 B free, 5 B available")


def test_folder_needs_its_size_free(two_homes, tmp_path, monkeypatch):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    use(home_b)
    size = sum(p.stat().st_size for p in dest.rglob("*") if p.is_file())
    _free(monkeypatch, size - 1)
    _refused([dest], "backup needs")
    _free(monkeypatch, size)
    with open_source([dest]):
        pass


def test_hash_mismatch_refuses_only_that_course(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    shutil.copyfile(home_a / "gac" / "progress.db", dest / "apd" / "progress.db")
    use(home_b)

    result = _restore([dest])

    assert "do not match the backup" in result.failed["apd"]
    assert result.restored == ["gac"]
    assert not (home_b / "apd").exists()
    assert _imports_left() == []


def test_missing_material_refuses_course(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    (dest / "apd" / "materials" / "lec.pdf").unlink()
    use(home_b)

    with open_source([dest]) as src:
        previews, problems = inspect(src)
    assert [p.name for p in previews] == ["gac"]
    assert len(problems) == 1 and problems[0].startswith("apd: ")

    result = _restore([dest])
    assert result.failed["apd"].startswith("1 course files missing or changed")
    assert result.restored == ["gac"]
    assert not (home_b / "apd").exists()


def test_changed_material_refuses_course(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    (dest / "apd" / "materials" / "lec.pdf").write_bytes(b"half-synced")
    use(home_b)
    assert _restore([dest]).failed["apd"].startswith("1 course files missing or changed")


def test_hostile_progress_refused(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    progress_db = dest / "apd" / "progress.db"
    _edit_db(progress_db, "CREATE VIEW v AS SELECT * FROM attempts")
    _restamp(dest, "apd", "progress", progress_db)
    use(home_b)

    result = _restore([dest])

    assert "views or triggers" in result.failed["apd"]
    assert result.restored == ["gac"]


def test_manifest_naming_another_course_refused(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    shutil.copyfile(dest / "gac" / "manifest.json", dest / "apd" / "manifest.json")
    _restamp(dest, "apd", "manifest", dest / "apd" / "manifest.json")
    use(home_b)
    assert "'gac'" in _restore([dest]).failed["apd"]


def test_existing_course_kept_unless_replaced(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    use(home_b)
    seed_course("apd", content=b"mine")

    with open_source([dest]) as src:
        assert [p.status for p in inspect(src)[0]] == ["exists", "new"]
    result = _restore([dest])
    assert result.skipped == {"apd": "already here — choose replace to overwrite"}
    assert result.restored == ["gac"]
    assert (home_b / "apd" / "materials" / "lec.pdf").read_bytes() == b"mine"

    result = _restore([dest], courses=["apd"], replace={"apd"})
    assert result.restored == ["apd"]
    assert (home_b / "apd" / "materials" / "lec.pdf").read_bytes() == b"apd lecture"
    assert len(ProgressStore(home_b / "apd" / "progress.db").attempts()) == 1
    assert _imports_left() == []


def test_restore_copy_failure_leaves_no_partial_course(two_homes, tmp_path, monkeypatch):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    use(home_b)
    real = restore_mod._copy_in

    def copy_in(root, rel, out):
        if rel == "apd/materials/lec.pdf":
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(root, rel, out)

    monkeypatch.setattr(restore_mod, "_copy_in", copy_in)
    result = _restore([dest])

    assert "No space left on device" in result.failed["apd"]
    assert result.restored == ["gac"]
    assert not (home_b / "apd").exists()
    assert _imports_left() == []


def _other_pin(dest):
    path = dest / "apd" / "manifest.json"
    raw = json.loads(path.read_text())
    raw["embedding"]["hf_revision"] = "0" * 40
    path.write_text(json.dumps(raw))
    _restamp(dest, "apd", "manifest", path)


def test_pin_mismatch_skipped_without_reembed(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    _other_pin(dest)
    use(home_b)

    with open_source([dest]) as src:
        assert [p.pin_matches for p in inspect(src)[0]] == [False, True]
    result = _restore([dest])

    assert result.skipped == {"apd": PAGE_PIN}
    assert result.restored == ["gac"]
    assert not (home_b / "apd").exists()


def test_pin_mismatch_reembeds_with_callable(two_homes, tmp_path, stub_embedder):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    _other_pin(dest)
    use(home_b)
    embedder, seen = stub_embedder(), []

    def reembed(path):
        seen.append(path.name)
        bundle.re_embed(path, embedder)

    result = _restore([dest], reembed=reembed)

    assert result.restored == ["apd", "gac"]
    assert seen == ["store.db"]
    assert len(embedder.encoded) == 2
    assert Manifest.load(home_b / "apd" / "manifest.json").embedding == Embedding()


_SOURCE_CONFIG = """
[ingestion]
max_pages = 500
timeout_seconds = "soon"

[retrieval]
top_k = 12
bogus = 1

[web]
tailscale = true

[backup]
dir = "/somewhere/else"
auto = true
"""


def test_config_restores_only_ingestion_and_retrieval(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    use(home_a)
    seed_course("apd")
    (home_a / "config.toml").write_text(_SOURCE_CONFIG)
    run_backup(dest)
    use(home_b)
    set_key("backup.dir", "/mine")

    kept = (home_b / "config.toml").read_text()
    result = _restore([dest], courses=["apd"])
    assert (home_b / "config.toml").read_text() == kept
    assert "config.toml" not in result.skipped

    result = _restore([dest], courses=[], restore_config=True)
    settings = load_settings()
    assert settings.ingestion.max_pages == 500
    assert settings.ingestion.timeout_seconds == 300
    assert settings.retrieval.top_k == 12
    assert settings.web.tailscale is False
    assert (settings.backup.dir, settings.backup.auto) == ("/mine", False)
    assert "ingestion.timeout_seconds" in result.skipped["config.toml"]
    assert "retrieval.bogus" in result.skipped["config.toml"]


def test_config_merged_only_when_asked_even_on_a_fresh_home(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    use(home_a)
    seed_course("apd")
    set_key("retrieval.top_k", "12")
    run_backup(dest)
    use(home_b)

    _restore([dest], courses=[])
    assert not (home_b / "config.toml").exists()

    _restore([dest], courses=[], restore_config=True)
    assert load_settings().retrieval.top_k == 12


def test_restore_adopts_install_id_only_when_it_brought_back_every_course(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    index = _backup(home_a, dest)
    use(home_b)
    own = backup.install_id()

    _restore([dest], courses=[])
    assert backup.install_id() == own

    assert _restore([dest], courses=["apd"]).restored == ["apd"]
    assert backup.install_id() == own
    with pytest.raises(backup.ForeignBackupError):  # gac's only copy is never pruned
        run_backup(dest)
    assert read_index(dest).install_id == index.install_id

    # apd is here but this run kept it: the next backup must ask before overwriting
    # the backup's copy of apd with this home's
    assert _restore([dest], courses=["gac"]).restored == ["gac"]
    assert backup.install_id() == own
    with pytest.raises(backup.ForeignBackupError):
        run_backup(dest)

    result = _restore([dest], courses=["apd", "gac"], replace={"apd", "gac"})
    assert result.restored == ["apd", "gac"]
    assert backup.install_id() == index.install_id


def test_restore_takes_the_lock(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    use(home_b)
    with open_source([dest]) as src, machine_lock(), pytest.raises(BusyError):
        restore(src, ["apd"], replace=set(), restore_config=False, reembed=None)
    assert not (home_b / "apd").exists()


def test_inspect_writes_nothing_beside_source_files(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    use(home_b)
    before = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*"))

    with open_source([dest]) as src:
        previews, _ = inspect(src)

    assert isinstance(previews[0], CoursePreview)
    assert sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*")) == before


def test_index_omitting_an_indexed_material_fails_course(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    raw = json.loads((dest / "backup.json").read_text())
    raw["courses"]["apd"]["materials"] = {}
    (dest / "backup.json").write_text(json.dumps(raw))
    (dest / "apd" / "materials" / "lec.pdf").unlink()
    use(home_b)

    result = _restore([dest])

    assert result.failed["apd"].startswith("1 course files missing or changed")
    assert result.restored == ["gac"]


def test_failed_extraction_needs_no_file(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    use(home_a)
    seed_course("apd")
    SubjectStore(subject_dir("apd") / "store.db").add_extraction_failed("scan.pdf", "b" * 64, "x")
    run_backup(dest)
    use(home_b)

    assert _restore([dest], courses=["apd"]).restored == ["apd"]


def test_hidden_entries_are_skipped(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    for hidden in (dest / ".DS_Store", dest / "apd" / ".DS_Store"):
        hidden.write_bytes(b"finder")
    (dest / "apd" / "materials" / ".hidden-link").symlink_to(tmp_path / "elsewhere")
    zipped = tmp_path / "Groundly.zip"
    with zipfile.ZipFile(zipped, "w") as zf:
        for path in sorted(p for p in dest.rglob("*") if p.is_file() and not p.is_symlink()):
            zf.write(path, "Groundly/" + path.relative_to(dest).as_posix())
    use(home_b)

    assert _restore([dest]).restored == ["apd", "gac"]
    assert not list((home_b).rglob(".DS_Store"))
    shutil.rmtree(home_b / "apd")
    shutil.rmtree(home_b / "gac")
    assert _restore([zipped]).restored == ["apd", "gac"]
    assert not list((home_b).rglob(".DS_Store"))


def test_folder_restore_into_a_home_that_does_not_exist_yet(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    fresh = use(home_b / "not" / "yet")

    assert _restore([dest]).restored == ["apd", "gac"]
    assert (fresh / "apd" / "manifest.json").is_file()


def test_a_failed_put_back_keeps_the_original_course(two_homes, tmp_path, monkeypatch):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    use(home_b)
    seed_course("apd", content=b"mine")
    target = home_b / "apd"
    real = restore_mod.Path.rename

    def rename(self, to):
        if restore_mod.Path(to) == target:
            raise OSError(errno.EIO, "I/O error")
        return real(self, to)

    monkeypatch.setattr(restore_mod.Path, "rename", rename)
    result = _restore([dest], courses=["apd"], replace={"apd"})
    monkeypatch.undo()

    cause = result.failed["apd"]
    kept = next(p for p in (home_b / ".imports").rglob("lec.pdf") if p.read_bytes() == b"mine")
    assert str(kept.parent.parent) in cause
    assert (kept.parent.parent / "manifest.json").is_file()
    assert not target.exists()


def test_a_course_named_like_groundlys_own_folder_is_refused(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    use(home_a)
    seed_course("models")
    run_backup(dest)
    use(home_b)
    (home_b / "models").mkdir()
    (home_b / "models" / "w.bin").write_bytes(b"weights")

    with open_source([dest]) as src:
        previews, problems = inspect(src)
    assert previews == []
    assert problems == ["models is the name of one of Groundly's own folders — not restored"]

    result = _restore([dest], courses=["models"], replace={"models"})
    assert result.failed == {
        "models": "models is the name of one of Groundly's own folders — not restored"
    }
    assert sorted(p.name for p in (home_b / "models").iterdir()) == ["w.bin"]
    assert (home_b / "models" / "w.bin").read_bytes() == b"weights"


@pytest.mark.parametrize("names", [("models", "Install-ID"), ("MODELS", "install-id")])
def test_groundlys_own_names_are_refused_on_a_fresh_home(two_homes, tmp_path, names):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    raw = json.loads((dest / "backup.json").read_text())
    for old, new in zip(("apd", "gac"), names):
        (dest / old).rename(dest / new)
        raw["courses"][new] = raw["courses"].pop(old)
    (dest / "backup.json").write_text(json.dumps(raw))
    use(home_b)

    with open_source([dest]) as src:
        previews, problems = inspect(src)
    taken = [f"{n} is the name of one of Groundly's own folders — not restored" for n in names]
    assert previews == [] and problems == taken

    result = _restore([dest], courses=names)
    assert result.failed == dict(zip(names, taken))
    assert sorted(p.name for p in home_b.iterdir() if not p.name.startswith(".")) == ["backup.lock"]
    assert len(backup.install_id()) == 32


def test_a_course_appearing_mid_restore_is_not_replaced(two_homes, tmp_path, monkeypatch):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    use(home_b)
    real = restore_mod._assemble

    def assemble(*args):
        skip = real(*args)
        seed_course("apd", content=b"made here meanwhile")  # an index run, no lock
        return skip

    monkeypatch.setattr(restore_mod, "_assemble", assemble)
    result = _restore([dest], courses=["apd"])

    assert "appeared here while restoring" in result.failed["apd"]
    assert (home_b / "apd" / "materials" / "lec.pdf").read_bytes() == b"made here meanwhile"


def test_an_interrupted_replace_puts_the_original_back(two_homes, tmp_path, monkeypatch):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    use(home_b)
    seed_course("apd", content=b"mine")
    real = restore_mod.Path.rename

    def rename(self, target):
        if self.name == "apd" and "restore-" in str(self):  # the checked course, going in
            raise KeyboardInterrupt
        return real(self, target)

    monkeypatch.setattr(restore_mod.Path, "rename", rename)
    with pytest.raises(KeyboardInterrupt):
        _restore([dest], courses=["apd"], replace={"apd"})
    monkeypatch.undo()

    assert (home_b / "apd" / "materials" / "lec.pdf").read_bytes() == b"mine"


@pytest.mark.parametrize("rel", ["apd/store.db", "apd/materials/lec.pdf"])
def test_a_symlink_swapped_in_after_inspect_is_not_followed(two_homes, tmp_path, rel):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    use(home_b)
    secret = tmp_path / "secret"
    secret.write_bytes(b"not course material")

    with open_source([dest]) as src:
        inspect(src)
        (dest / rel).unlink()
        (dest / rel).symlink_to(secret)
        result = restore(src, ["apd"], replace=set(), restore_config=False, reembed=None)

    assert "is a symlink" in result.failed["apd"]
    assert not (home_b / "apd").exists()


def test_a_symlinked_config_is_not_read(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    use(home_b)
    (tmp_path / "other.toml").write_text("[retrieval]\ntop_k = 3\n")

    with open_source([dest]) as src:
        (dest / "config.toml").unlink()
        (dest / "config.toml").symlink_to(tmp_path / "other.toml")
        result = restore(src, [], replace=set(), restore_config=True, reembed=None)

    assert "symlink" in result.skipped["config.toml"]
    assert load_settings().retrieval.top_k == 8


def test_an_encrypted_zip_entry_is_named(home, tmp_path):
    path = tmp_path / "bk.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("backup.json", "{}")
        zf.writestr("apd/store.db", b"x")
    raw = bytearray(path.read_bytes())
    # set the encrypted flag on every local and central header
    for sig, off in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        at = raw.find(sig)
        while at != -1:
            raw[at + off] |= 1
            at = raw.find(sig, at + 4)
    path.write_bytes(bytes(raw))
    _refused([path], "is encrypted")


@pytest.mark.parametrize("name", ["C:x", "a:b"])
def test_a_material_name_naming_a_drive_is_refused(home, tmp_path, name):
    _refused([_zip_with(tmp_path / "bk.zip", "backup.json", f"apd/materials/{name}")], "allowlist")


def test_a_failed_config_write_keeps_the_old_config(two_homes, tmp_path, monkeypatch):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    use(home_a)
    seed_course("apd")
    set_key("retrieval.top_k", "12")
    run_backup(dest)
    use(home_b)
    set_key("backup.dir", "/mine")
    before = (home_b / "config.toml").read_text()
    real = restore_mod.Path.write_text

    def write_text(self, data, *a, **kw):
        real(self, data[: len(data) // 2], *a, **kw)
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(restore_mod.Path, "write_text", write_text)
    result = _restore([dest], courses=[], restore_config=True)
    monkeypatch.undo()

    assert "No space left on device" in result.skipped["config.toml"]
    assert (home_b / "config.toml").read_text() == before
    assert sorted(p.name for p in home_b.iterdir() if "config" in p.name) == ["config.toml"]


def test_config_not_rewritten_when_the_source_adds_nothing(two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    use(home_a)
    seed_course("apd")
    (home_a / "config.toml").write_text("[web]\ntailscale = true\n")
    run_backup(dest)
    use(home_b)
    (home_b / "config.toml").write_text("# mine\n")

    _restore([dest], courses=[], restore_config=True)

    assert (home_b / "config.toml").read_text() == "# mine\n"


def test_a_material_name_escaping_the_course_is_never_joined(two_homes, tmp_path, monkeypatch):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    (dest / "escape").write_bytes(b"outside")
    store_db = dest / "apd" / "store.db"
    _edit_db(
        store_db,
        "UPDATE materials SET filename = '../../escape', "
        f"sha256 = '{hashlib.sha256(b'outside').hexdigest()}'",
    )
    _restamp(dest, "apd", "store", store_db)
    use(home_b)
    monkeypatch.setattr(restore_mod.bundle, "check_store", lambda *a: None)
    copied, real = [], shutil.copyfile
    monkeypatch.setattr(
        shutil, "copyfile", lambda s, d, **kw: copied.append((str(s), str(d))) or real(s, d, **kw)
    )

    result = _restore([dest], courses=["apd"])

    assert result.failed["apd"].startswith("1 course files missing or changed")
    assert not any("escape" in s or "escape" in d for s, d in copied)
    assert not (home_b / "apd").exists()


def test_restore_opens_sources_in_binary_mode(two_homes, tmp_path, monkeypatch):
    # Windows descriptors default to text mode, which rewrites CRLF and stops at 0x1A.
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup(home_a, dest)
    use(home_b)
    monkeypatch.setattr(os, "O_BINARY", 0x40000000, raising=False)
    seen, real_open = [], os.open

    def spy(path, flags, *args, **kw):
        if str(path).startswith(str(dest)):
            seen.append(flags)
        return real_open(path, flags & ~0x40000000, *args, **kw)

    monkeypatch.setattr(os, "open", spy)
    result = _restore([dest])

    assert result.restored == ["apd", "gac"]
    assert seen and all(f & 0x40000000 for f in seen)
