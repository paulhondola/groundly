import asyncio
import contextlib
import errno
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import threading
from pathlib import Path

import pytest
from groundly_server.infra.subject_db import SubjectDatabase, marker_at, subject_table
from groundly_server.modules.subjects import (
    Imported,
    LeftoverSubjectData,
    Manifest,
    Source,
    SourceName,
    SourcesFileInvalid,
    SubjectExists,
    SubjectNotFound,
    check_link,
)
from groundly_server.modules.subjects.adapters import FileRegistry, files
from groundly_server.modules.subjects.application import SubjectCatalog, link_source
from groundly_server.modules.subjects.domain import (
    InvalidSourceName,
    ReplacedCopySetAside,
    ReplacedSubjectSetAside,
    SourceNameTaken,
    SourceNested,
)

from tests.server.bundles import CaseTellingRegistry
from tests.server.fakes import InMemorySubjectStore
from tests.server.test_scan import _snapshot

NOTE = Imported("2026-12-01T10:00:00+00:00", "2.0.0")


def test_source_names_derive_from_the_folder():
    assert SourceName.derive(Path("/x/Operating Systems")) == "Operating-Systems"
    assert SourceName.derive(Path("/x/__Labs (2026)__")) == "Labs-2026"
    assert SourceName.derive(Path("/x/ăîș")) == "source"
    with pytest.raises(InvalidSourceName):
        SourceName.parse("-bad")


def test_nested_or_containing_folders_and_taken_names_are_refused(tmp_path):
    (tmp_path / "corpus" / "Labs").mkdir(parents=True)
    (tmp_path / "other").mkdir()
    a = Source("corpus", tmp_path / "corpus")
    with pytest.raises(SourceNested, match="inside source corpus"):
        check_link([a], tmp_path / "corpus" / "Labs", "Labs")
    with pytest.raises(SourceNested, match="contains source corpus"):
        check_link([a], tmp_path, "root")
    with pytest.raises(SourceNameTaken, match="--name"):
        check_link([a], tmp_path / "other", "corpus")
    check_link([a], tmp_path / "other", "other")


def test_manifest_and_sources_round_trip_atomically(tmp_path):
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", "Operating Systems", "2026-12-10T00:00:00+00:00"))
    src = Source("lab-1", tmp_path / 'a "b" c')
    reg.write_sources("os", [src])
    assert reg.manifest("os").title == "Operating Systems"
    assert reg.sources("os") == [src]
    assert not list((tmp_path / "subjects" / "os").glob("*.tmp"))


def _bad(tmp_path, body: str) -> FileRegistry:
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", None, "t"))
    (tmp_path / "subjects/os/sources.toml").write_text(body)
    return reg


def test_a_malformed_sources_file_names_the_entry(tmp_path):
    reg = _bad(
        tmp_path, '[[sources]]\nname = "a"\nmode = "linked"\npath = "rel/x"\ncolour = "red"\n'
    )
    with pytest.raises(SourcesFileInvalid, match=r"source a: unknown key 'colour'"):
        reg.sources("os")
    assert isinstance(reg.manifests()[0], SourcesFileInvalid)


@pytest.mark.parametrize(
    ("body", "match"),
    [
        ('name = "a"\nmode = "linked"\npath = "rel/x"', r"source a: path 'rel/x' is not absolute"),
        (
            'name = "a"\nmode = "copy"\npath = "/x"',
            r"source a: mode 'copy' is not 'linked' or 'copied'",
        ),
        ('name = "-a"\nmode = "linked"\npath = "/x"', r"source -a: invalid source name"),
    ],
)
def test_invalid_entries_are_named(tmp_path, body, match):
    reg = _bad(tmp_path, f"[[sources]]\n{body}\n")
    with pytest.raises(SourcesFileInvalid, match=match):
        reg.sources("os")


def test_duplicate_and_nested_entries_are_refused(tmp_path):
    one = '[[sources]]\nname = "a"\nmode = "linked"\npath = "/x"\n'
    reg = _bad(tmp_path, one + one)
    with pytest.raises(SourcesFileInvalid, match="source a: name appears twice"):
        reg.sources("os")
    nested = one + '[[sources]]\nname = "b"\nmode = "linked"\npath = "/x/y"\n'
    reg = _bad(tmp_path, nested)
    with pytest.raises(SourcesFileInvalid, match="source b: nests with source a"):
        reg.sources("os")


def test_control_characters_in_a_path_round_trip(tmp_path):
    reg = FileRegistry(tmp_path)
    src = Source("lab-1", tmp_path / "a\x7fb\x01c\u00e9")
    reg.write_sources("os", [src])
    assert reg.sources("os") == [src]


@pytest.mark.parametrize("body", ["{not json", "[1, 2]", '{"name": "os"}', "\xff"])
def test_an_unreadable_manifest_is_named(tmp_path, body):
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", None, "t"))
    (tmp_path / "subjects/os/manifest.json").write_bytes(body.encode("latin-1"))
    with pytest.raises(SourcesFileInvalid, match=r"manifest\.json: manifest: "):
        reg.manifest("os")


def test_a_folder_without_a_manifest_is_leftover_not_a_subject(tmp_path):
    (tmp_path / "subjects/old").mkdir(parents=True)
    reg = FileRegistry(tmp_path)
    assert reg.leftover("old") and reg.manifest("old") is None and reg.manifests() == []


def test_remove_deletes_only_the_subject_folder(tmp_path):
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", None, "t"))
    reg.write_manifest(Manifest("db", None, "t"))
    reg.remove("os")
    assert reg.manifest("os") is None and reg.manifest("db") is not None
    assert [m.name for m in reg.manifests()] == ["db"]


@pytest.mark.parametrize(
    "body",
    [
        'sources = "x"\n',
        "[[sources]]\nname = 5\nmode = 'linked'\npath = '/x'\n",
        "[[sources]]\nname = 'a'\nmode = 'linked'\npath = 5\n",
        "[[sources\n",
    ],
)
def test_wrong_typed_or_broken_toml_is_sources_file_invalid(tmp_path, body):
    with pytest.raises(SourcesFileInvalid):
        _bad(tmp_path, body).sources("os")


def test_remove_never_follows_a_symlinked_subject_folder(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x")
    (tmp_path / "subjects").mkdir()
    (tmp_path / "subjects" / "os").symlink_to(outside, target_is_directory=True)
    reg = FileRegistry(tmp_path)
    reg.remove("os")
    assert (outside / "keep.txt").exists() and not (tmp_path / "subjects" / "os").exists()
    reg.remove("os")  # already missing is fine


def test_remove_deletes_in_place_when_subjects_is_on_another_disk(tmp_path, monkeypatch):
    home, course = tmp_path / "home", tmp_path / "course"
    _write(course / "a.md", "a")
    registry = FileRegistry(home)
    before = _tree(course)

    def refuse(code):
        def rename(*_args):
            raise OSError(code, os.strerror(code))

        monkeypatch.setattr(files.os, "rename", rename)

    link_source(registry, "os", course, None)
    refuse(errno.EXDEV)
    registry.remove("os")
    assert not (home / "subjects/os").exists() and _tree(course) == before
    assert list((home / "transfers").iterdir()) == []

    link_source(registry, "db", course, None)
    refuse(errno.EACCES)
    with pytest.raises(PermissionError):
        registry.remove("db")
    assert registry.manifest("db") and registry.sources("db") and _tree(course) == before


def test_remove_reports_a_failed_delete(tmp_path):
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", None, "t"))
    folder = tmp_path / "subjects" / "os"
    folder.chmod(0o500)
    try:
        with pytest.raises(OSError):
            reg.remove("os")
    finally:
        folder.chmod(0o700)


class _Cut(BaseException):
    """A stop in the middle of a delete: nothing handles it."""


def _linking(home: Path) -> tuple[FileRegistry, Path]:
    """A course `os` that links one folder."""
    linked = home / "linked"
    _write(linked / "week1" / "a.md", "a")
    registry = FileRegistry(home)
    registry.write_manifest(Manifest("os", None, "t"))
    registry.write_sources("os", [Source("linked", linked)])
    return registry, linked


def test_a_removal_that_is_cut_off_is_finished_by_the_next_start(tmp_path, monkeypatch):
    registry, linked = _linking(tmp_path)
    before = _snapshot(linked)

    def cut(path, *args, **kwargs):
        raise _Cut

    with monkeypatch.context() as patch:
        patch.setattr(files.shutil, "rmtree", cut)
        with pytest.raises(_Cut):
            registry.remove("os")
    assert registry.manifests() == [] and registry.leftover("os") is None
    registry.write_manifest(Manifest("os", "New", "t"))
    registry.recover()
    assert registry.manifest("os") == Manifest("os", "New", "t")
    assert list((tmp_path / "transfers").iterdir()) == []
    assert _snapshot(linked) == before


def test_a_failed_delete_is_reported_and_the_course_is_gone(tmp_path, monkeypatch):
    registry, _linked = _linking(tmp_path)

    def locked(path, *args, **kwargs):
        raise PermissionError(13, "locked", str(path))

    with monkeypatch.context() as patch:
        patch.setattr(files.shutil, "rmtree", locked)
        with pytest.raises(PermissionError):
            registry.remove("os")
    assert registry.manifests() == [] and registry.leftover("os") is None
    registry.recover()
    assert list((tmp_path / "transfers").iterdir()) == []


def test_a_copied_source_is_stored_without_a_path(tmp_path):
    reg = FileRegistry(tmp_path)
    src = Source("notes", reg.copy_path("os", "notes"), "copied")
    assert src.path == tmp_path.resolve() / "subjects/os/materials/notes"
    reg.write_sources("os", [src])
    assert "path" not in (tmp_path / "subjects/os/sources.toml").read_text()
    assert reg.sources("os") == [src]


@pytest.mark.parametrize(
    ("body", "match"),
    [
        ('name = "a"\nmode = "copied"\npath = "/x"', r"source a: a copied source has no path"),
        ('name = "a"\nmode = "linked"', r"source a: missing key 'path'"),
    ],
)
def test_a_copied_entry_with_a_path_and_a_linked_one_without_are_invalid(tmp_path, body, match):
    reg = _bad(tmp_path, f"[[sources]]\n{body}\n")
    with pytest.raises(SourcesFileInvalid, match=match):
        reg.sources("os")


def test_an_unknown_mode_is_invalid(tmp_path):
    reg = _bad(tmp_path, '[[sources]]\nname = "a"\nmode = "moved"\npath = "/x"\n')
    with pytest.raises(SourcesFileInvalid, match="mode 'moved' is not 'linked' or 'copied'"):
        reg.sources("os")


def test_linked_and_copied_sources_live_side_by_side(tmp_path):
    reg = FileRegistry(tmp_path)
    home = tmp_path.resolve()
    # A linked folder around the copy's own path never counts as nesting.
    sources = [
        Source("all", home),
        Source("notes", reg.copy_path("os", "notes"), "copied"),
        Source("labs", reg.copy_path("os", "labs"), "copied"),
    ]
    reg.write_sources("os", sources)
    assert reg.sources("os") == sources
    reg.write_sources("os", sources[::-1])
    assert reg.sources("os") == sources[::-1]


def _stage(home: Path, name: str = "os", note: Imported | None = None) -> Path:
    """A staged subject with a manifest, sources and one copied file; returns its home."""
    staged = FileRegistry(home).transfer("import")
    twin = FileRegistry(home).at(staged)
    twin.write_manifest(Manifest(name, "new", "t2", imported=note or NOTE))
    twin.write_sources(name, [Source("lab", twin.copy_path(name, "lab"), "copied")])
    _write(twin.copy_path(name, "lab") / "new.pdf", "new")
    return staged


def _old(home: Path, name: str = "os", marker: str | None = None) -> Path:
    """With `marker`, the course has a real subject.db created at that time."""
    reg = FileRegistry(home)
    reg.write_manifest(Manifest(name, "old", "t1"))
    folder = home / "subjects" / name
    if marker is not None:
        with SubjectDatabase(home).engine(name).begin() as conn:
            conn.execute(subject_table.update().values(created_at=marker))
    for relative in ("progress.db", "cache/extraction.json", "materials/lab/old.pdf"):
        _write(folder / relative, "old")
    return folder


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _tree(folder: Path) -> dict[str, str]:
    """A digest of every file under `folder`, by relative path."""
    return {
        p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in folder.rglob("*")
        if p.is_file()
    }


def _renames(monkeypatch, fail: tuple[int, ...] = (), after: dict | None = None) -> None:
    """Make the nth `os.rename` calls fail, or run something after one."""
    real, calls = os.rename, []

    def rename(source, target):
        calls.append(source)
        number = len(calls)
        if number in fail:
            raise OSError(5, "boom", str(source))
        real(source, target)
        if after and number in after:
            after[number]()

    monkeypatch.setattr(os, "rename", rename)


def _done(home: Path) -> list[Path]:
    """The half-deleted folders, which the next start clears."""
    return list((home / "transfers").glob("done-*"))


def _set_aside(home: Path) -> list[str]:
    """What an earlier Groundly set aside, by name, then the folders that have an owner."""
    replaced = home / "transfers" / "replaced"
    legacy = sorted(p.name for p in replaced.iterdir()) if replaced.is_dir() else []
    return legacy + sorted(p.name for p in (home / "transfers").glob("set-aside-*"))


def _manifest_json(folder: Path) -> dict:
    return json.loads((folder / "manifest.json").read_text(encoding="utf-8"))


def _but_manifest(tree: dict[str, str]) -> dict[str, str]:
    return {name: digest for name, digest in tree.items() if name != "manifest.json"}


def _replaced_by(folder: Path, files: dict, note: dict, marker: str = "t1") -> None:
    """The staged course stands at `folder`, and only its manifest gained whom it replaced."""
    assert _but_manifest(_tree(folder)) == _but_manifest(files)
    assert _manifest_json(folder) == {**note, "replaced": marker}


def test_a_manifest_keeps_its_imported_note(tmp_path):
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", None, "t", imported=NOTE))
    assert reg.manifest("os").imported == NOTE
    assert reg.manifests()[0].imported == NOTE


def test_a_manifest_without_one_is_written_as_before(tmp_path):
    reg = FileRegistry(tmp_path)
    reg.write_manifest(Manifest("os", None, "t"))
    keys = json.loads((tmp_path / "subjects/os/manifest.json").read_text()).keys()
    assert sorted(keys) == ["created_at", "format", "name", "title"]


def test_placing_moves_the_staged_subject_in_whole(tmp_path):
    staged = _stage(tmp_path)
    files = _tree(staged / "subjects" / "os")
    FileRegistry(tmp_path).place(staged, "os", replace=False)
    assert _tree(tmp_path / "subjects" / "os") == files
    assert not list((staged / "subjects").iterdir())


@pytest.mark.parametrize("replace", [False, True])
def test_a_first_placing_on_a_fresh_home_works(tmp_path, replace):
    FileRegistry(tmp_path).place(_stage(tmp_path), "os", replace=replace)
    assert FileRegistry(tmp_path).manifest("os").imported == NOTE


def test_placing_over_an_existing_subject_is_refused_without_replace(tmp_path):
    folder, staged = _old(tmp_path), _stage(tmp_path)
    before, waiting = _tree(folder), _tree(staged)
    with pytest.raises(SubjectExists):
        FileRegistry(tmp_path).place(staged, "os", replace=False)
    assert _tree(folder) == before and _tree(staged) == waiting


@pytest.mark.parametrize("replace", [False, True])
def test_placing_over_a_subject_that_differs_only_in_case_is_refused(tmp_path, replace):
    """The manifest at the target names another spelling, as a disk that ignores case shows it."""
    folder, staged = _old(tmp_path), _stage(tmp_path)
    (folder / "manifest.json").write_text(
        '{"name": "OS", "title": null, "created_at": "t"}', encoding="utf-8"
    )
    before, waiting = _tree(folder), _tree(staged)
    with pytest.raises(SubjectExists, match="^OS already exists, and os differs"):
        FileRegistry(tmp_path).place(staged, "os", replace=replace)
    assert _tree(folder) == before and _tree(staged) == waiting


def test_a_replace_removes_everything_the_old_subject_had(tmp_path):
    folder, staged = _old(tmp_path), _stage(tmp_path)
    _write(tmp_path / "transfers/replaced-copies/os/lab/old.pdf", "old")
    files = _tree(staged / "subjects" / "os")
    note = _manifest_json(staged / "subjects" / "os")
    FileRegistry(tmp_path).place(staged, "os", replace=True)
    _replaced_by(folder, files, note)
    assert _set_aside(tmp_path) == []
    assert not (tmp_path / "transfers/replaced-copies/os").exists()


def test_a_replace_whose_rename_fails_puts_the_old_subject_back(tmp_path, monkeypatch):
    folder, staged = _old(tmp_path), _stage(tmp_path)
    before = _tree(folder)
    _renames(monkeypatch, fail=(2,))
    with pytest.raises(OSError, match="boom"):
        FileRegistry(tmp_path).place(staged, "os", replace=True)
    assert _tree(folder) == before and _set_aside(tmp_path) == []


@pytest.mark.parametrize("second_fails", [False, True])
def test_a_folder_recreated_between_the_two_renames_does_not_lose_the_old_subject(
    tmp_path, monkeypatch, second_fails
):
    folder, staged = _old(tmp_path), _stage(tmp_path)
    before, new = _tree(folder), _tree(staged / "subjects" / "os")
    note = _manifest_json(staged / "subjects" / "os")
    # As a reader that passed the manifest check just before the first rename would.
    after = {1: lambda: _write(folder / "subject.db", "fresh")}
    _renames(monkeypatch, fail=(2,) if second_fails else (), after=after)
    with pytest.raises(OSError) if second_fails else contextlib.nullcontext():
        FileRegistry(tmp_path).place(staged, "os", replace=True)
    if second_fails:
        assert _tree(folder) == before
    else:
        _replaced_by(folder, new, note)


@pytest.mark.parametrize("damaged", ["other", 7])
def test_placing_over_a_damaged_manifest_name_goes_by_the_subjects_own(tmp_path, damaged):
    folder, staged = _old(tmp_path), _stage(tmp_path)
    (folder / "manifest.json").write_text(
        json.dumps({"name": damaged, "title": None, "created_at": "t"}), encoding="utf-8"
    )
    with pytest.raises(SubjectExists, match="^os already exists — "):
        FileRegistry(tmp_path).place(staged, "os", replace=False)
    FileRegistry(tmp_path).place(staged, "os", replace=True)
    assert FileRegistry(tmp_path).manifest("os").name == "os"


@pytest.mark.parametrize("replace", [False, True])
def test_a_folder_without_a_manifest_at_the_target_refuses_the_placing(tmp_path, replace):
    folder = tmp_path / "subjects" / "os"
    _write(folder / "index.db", "early")
    with pytest.raises(LeftoverSubjectData):
        FileRegistry(tmp_path).place(_stage(tmp_path), "os", replace=replace)
    assert list(_tree(folder)) == ["index.db"]


def test_a_failed_delete_of_the_old_subject_still_counts_as_placed(tmp_path, monkeypatch, caplog):
    folder, staged = _old(tmp_path), _stage(tmp_path)
    new = _tree(staged / "subjects" / "os")
    note = _manifest_json(staged / "subjects" / "os")

    def boom(path, *args, **kwargs):
        raise OSError(5, "boom", str(path))

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", boom)
        FileRegistry(tmp_path).place(staged, "os", replace=True)
    _replaced_by(folder, new, note)
    assert "OSError" in caplog.text and str(tmp_path) not in caplog.text
    assert _set_aside(tmp_path) == [] and _done(tmp_path)
    FileRegistry(tmp_path).recover()
    assert _done(tmp_path) == []


@pytest.mark.parametrize("cancels", [1, 2])
async def test_a_task_cancelled_during_placing_still_ends_with_one_whole_subject(
    tmp_path, monkeypatch, cancels
):
    folder, staged = _old(tmp_path), _stage(tmp_path)
    new = _tree(staged / "subjects" / "os")
    note = _manifest_json(staged / "subjects" / "os")
    moving, release = threading.Event(), threading.Event()

    def slow():
        moving.set()
        release.wait(10)

    _renames(monkeypatch, after={1: slow})
    catalog = SubjectCatalog(FileRegistry(tmp_path), InMemorySubjectStore())

    async def place_then_clean():
        try:
            await catalog.place(staged, "os", True)
        finally:
            shutil.rmtree(staged)  # what an import job does with its staged home

    task = asyncio.create_task(place_then_clean())
    await asyncio.to_thread(moving.wait, 10)
    for _ in range(cancels):
        task.cancel()
        await asyncio.sleep(0.05)
    assert not task.done() and staged.exists()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    _replaced_by(folder, new, note)


def test_recover_puts_back_a_subject_moved_aside_and_clears_the_rest(tmp_path):
    transfers = tmp_path / "transfers"
    reg = FileRegistry(tmp_path)
    # "gone" was moved aside and nothing took its place; "stray" has a folder with no manifest.
    for name in ("gone", "stray"):
        reg.write_manifest(Manifest(name, "old", "t"))
        (transfers / "replaced").mkdir(parents=True, exist_ok=True)
        os.rename(tmp_path / "subjects" / name, transfers / "replaced" / name)
    _write(tmp_path / "subjects/stray/subject.db", "fresh")
    reg.write_manifest(Manifest("new", None, "t", imported=NOTE))
    _write(transfers / "replaced/new/manifest.json", "{}")
    # Copies: "a" was moved aside and not replaced; "b" has its new copy.
    reg.write_manifest(Manifest("os", None, "t"))
    _write(transfers / "replaced-copies/os/a/a.pdf", "a")
    _write(transfers / "replaced-copies/os/b/b.pdf", "old")
    _write(tmp_path / "subjects/os/materials/b/b.pdf", "new")
    _write(transfers / "replaced-copies/gone/c/c.pdf", "c")  # its subject is restored first
    _write(transfers / "import-123/subjects/x/manifest.json", "{}")
    _write(transfers / "stray.txt", "x")
    _write(tmp_path / "staging/keep", "rag")

    reg.recover()

    assert reg.manifest("gone").title == "old" and reg.manifest("stray").title == "old"
    assert not (tmp_path / "subjects/stray/subject.db").exists()
    assert reg.manifest("new").imported == NOTE
    assert (tmp_path / "subjects/os/materials/a/a.pdf").read_text() == "a"
    assert (tmp_path / "subjects/os/materials/b/b.pdf").read_text() == "new"
    assert (tmp_path / "subjects/gone/materials/c/c.pdf").read_text() == "c"
    assert not list(transfers.rglob("*.pdf")) and _set_aside(tmp_path) == []
    assert sorted(p.name for p in transfers.iterdir()) == ["replaced", "replaced-copies"]
    assert (tmp_path / "staging/keep").exists()


def test_recover_never_restores_what_a_finished_replace_set_aside(tmp_path):
    transfers = tmp_path / "transfers"
    _write(transfers / f"done-{'0' * 32}/manifest.json", "{}")
    _write(transfers / f"done-{'1' * 32}/a.pdf", "a")
    _write(transfers / "replaced-copies/removed/lab/a.pdf", "a")
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    FileRegistry(tmp_path).recover()
    assert not (tmp_path / "subjects/os/materials").exists()
    assert not (tmp_path / "subjects/removed").exists()
    assert not list(transfers.rglob("*.pdf")) and _set_aside(tmp_path) == []


def test_recover_keeps_an_unmarked_subject_when_another_was_made_at_its_name(tmp_path):
    reg = FileRegistry(tmp_path)
    _write(tmp_path / "transfers/replaced/os/progress.db", "old")
    reg.write_manifest(Manifest("os", None, "t"))  # as `groundly index` makes one
    reg.recover()
    reg.recover()
    assert _set_aside(tmp_path) == ["os"]
    reg.write_manifest(Manifest("os", None, "t", imported=NOTE))
    reg.recover()
    assert _set_aside(tmp_path) == []


@pytest.mark.parametrize("replace", [False, True])
def test_a_subject_left_set_aside_survives_a_later_import_at_its_name(tmp_path, replace):
    _write(tmp_path / "transfers/replaced/os/progress.db", "kept")
    if replace:
        FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    FileRegistry(tmp_path).place(_stage(tmp_path), "os", replace=replace)
    FileRegistry(tmp_path).recover()
    [kept] = _set_aside(tmp_path)
    assert kept.startswith("os.kept-")
    assert (tmp_path / "transfers/replaced" / kept / "progress.db").read_text() == "kept"


def test_a_failed_placing_leaves_a_subject_set_aside_earlier_where_recover_finds_it(
    tmp_path, monkeypatch
):
    _write(tmp_path / "transfers/replaced/os/manifest.json", "{}")
    staged = _stage(tmp_path)
    _renames(monkeypatch, fail=(2,))
    with pytest.raises(OSError):
        FileRegistry(tmp_path).place(staged, "os", replace=False)
    assert _set_aside(tmp_path) == ["os"]


def test_recover_puts_back_a_kept_subject_when_its_name_is_free(tmp_path):
    """A server stopped during a placing that had just moved an earlier subject out of the way."""
    kept = tmp_path / "transfers" / "replaced" / f"os.kept-{'0' * 32}"
    _write(kept / "manifest.json", '{"name": "os", "title": "old", "created_at": "t"}')
    FileRegistry(tmp_path).recover()
    assert FileRegistry(tmp_path).manifest("os").title == "old"
    assert _set_aside(tmp_path) == []


def test_recover_refuses_to_follow_a_link(tmp_path):
    outside = tmp_path / "outside"
    _write(outside / "os/manifest.json", "{}")
    _write(outside / "lab/a.pdf", "a")
    before = _tree(outside)
    home = tmp_path / "home"
    home.mkdir()
    (home / "transfers").symlink_to(outside, target_is_directory=True)
    FileRegistry(home).recover()
    assert not (home / "transfers").is_symlink() and _tree(outside) == before

    FileRegistry(home).write_manifest(Manifest("db", None, "t"))
    for link in ("replaced/os", "replaced-copies/db/lab", "replaced-copies/x", "import-1/in"):
        path = home / "transfers" / link
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(outside, target_is_directory=True)
    FileRegistry(home).recover()
    assert _tree(outside) == before
    assert not [p for p in (home / "transfers").rglob("*") if p.is_symlink()]
    assert not (home / "subjects/os").exists() and not (home / "subjects/db/materials").exists()

    shutil.rmtree(home / "transfers" / "replaced")
    (home / "transfers" / "replaced").symlink_to(outside, target_is_directory=True)
    FileRegistry(home).recover()
    assert _tree(outside) == before and not (home / "transfers" / "replaced").is_symlink()


def test_recover_never_raises(tmp_path, monkeypatch, caplog):
    for name in ("aa", "bb"):
        _write(tmp_path / f"transfers/replaced/{name}/manifest.json", "{}")
    _renames(monkeypatch, fail=(1,))
    FileRegistry(tmp_path).recover()
    assert len(_set_aside(tmp_path)) == 1  # the other one was still put back
    assert "OSError" in caplog.text and str(tmp_path) not in caplog.text


class _Cut(BaseException):
    pass


def _cut(*_args, **_kwargs):
    raise _Cut


@pytest.mark.parametrize(
    "module, name",
    [(files.tempfile, "mkstemp"), (files.os, "replace")],
    ids=["after mkdir", "before the manifest rename"],
)
def test_recover_clears_what_a_cut_first_link_left(tmp_path, monkeypatch, module, name):
    home, course = tmp_path / "home", tmp_path / "course"
    course.mkdir()
    registry = FileRegistry(home)
    with monkeypatch.context() as patch:
        patch.setattr(module, name, _cut)
        patch.setattr(files.Path, "unlink", lambda *_a, **_k: None)  # a cut runs no cleanup
        with pytest.raises(_Cut):
            link_source(registry, "os", course, None)
    assert registry.leftover("os")
    registry.recover()
    assert not (home / "subjects/os").exists()
    assert link_source(registry, "os", course, None).created


def test_recover_keeps_a_folder_that_holds_anything_else(tmp_path):
    subjects, outside = tmp_path / "subjects", tmp_path / "outside"
    for name in ("subject.db", ".DS_Store", "sources.toml"):
        _write(subjects / name / name, "data")
        _write(subjects / name / "manifest.jsonabc.tmp", "{")
    (subjects / "folder/manifest.jsonabc.tmp").mkdir(parents=True)
    _write(outside / "temp-only/manifest.jsonabc.tmp", "{")
    (outside / "empty").mkdir()
    (subjects / "file").mkdir()
    (subjects / "file/manifest.jsonabc.tmp").symlink_to(outside / "temp-only/manifest.jsonabc.tmp")
    for name in ("empty", "temp-only"):
        (subjects / name).symlink_to(outside / name, target_is_directory=True)
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    FileRegistry(tmp_path).recover()
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == before


def test_recover_skips_what_it_cannot_list(tmp_path, monkeypatch, caplog):
    for name in ("aa", "bb"):
        (tmp_path / "subjects" / name).mkdir(parents=True)
    scandir = os.scandir

    def locked(path):
        if Path(path).name == refused:
            raise PermissionError(13, "Permission denied", str(path))
        return scandir(path)

    monkeypatch.setattr(files.os, "scandir", locked)
    refused = "aa"
    FileRegistry(tmp_path).recover()
    assert os.listdir(tmp_path / "subjects") == ["aa"]
    refused = "subjects"
    FileRegistry(tmp_path).recover()
    assert os.listdir(tmp_path / "subjects") == ["aa"]
    assert "PermissionError" in caplog.text and str(tmp_path) not in caplog.text


@pytest.mark.parametrize("replace", [False, True])
def test_placing_beside_another_case_of_a_subject_is_refused_where_case_tells_apart(
    tmp_path, replace
):
    folder, staged = _old(tmp_path), _stage(tmp_path)
    (staged / "subjects/os").rename(staged / "subjects/OS")
    before, waiting = _tree(folder), _tree(staged)
    with pytest.raises(SubjectExists, match="^os already exists, and OS differs"):
        CaseTellingRegistry(tmp_path).place(staged, "OS", replace=replace)
    assert _tree(folder) == before and _tree(staged) == waiting


def _imported(home: Path) -> None:
    """What makes a set-aside folder a finished replace: the subject there came from an import."""
    FileRegistry(home).write_manifest(Manifest("os", "new", "t2", imported=NOTE))


def test_remove_takes_what_a_replace_set_aside_but_not_a_kept_subject(tmp_path):
    folder = _old(tmp_path)
    _imported(tmp_path)
    replaced = tmp_path / "transfers/replaced"
    copies = tmp_path / "transfers/replaced-copies/os"
    gone = [replaced / "os", copies]
    kept = [replaced / "os.kept-1", replaced / "other"]
    for aside in (*gone, *kept):
        shutil.copytree(folder, aside)

    registry = FileRegistry(tmp_path)
    registry.remove("os")
    assert [p for p in gone if p.exists()] == [] and all(p.exists() for p in kept)
    (replaced / "other").rename(tmp_path / "other")
    registry.recover()
    assert registry.manifest("os") is not None  # the kept subject was never replaced


def test_remove_under_another_spelling_takes_what_was_set_aside(tmp_path):
    folder = _old(tmp_path)
    _imported(tmp_path)
    aside = tmp_path / "transfers/replaced/os"
    shutil.copytree(folder, aside)
    typed = tmp_path / "subjects/OS"
    typed.mkdir(exist_ok=True)  # on a disk that ignores case this is the folder itself
    if not typed.samefile(folder):
        pytest.skip("this disk tells case apart: OS is another subject")
    FileRegistry(tmp_path).remove("OS")
    assert not aside.exists() and not folder.exists()


def test_an_undeletable_set_aside_does_not_stop_a_removal_and_never_comes_back(
    tmp_path, monkeypatch
):
    folder = _old(tmp_path)
    _imported(tmp_path)
    shutil.copytree(folder, tmp_path / "transfers/replaced/os")
    _write(tmp_path / "transfers/replaced-copies/os/lab/old.pdf", "old")

    def locked(path, *args, **kwargs):
        raise OSError(13, "locked", str(path))

    registry = FileRegistry(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(files, "_delete", locked)
        registry.remove("os")
        registry.recover()  # still locked
    assert not folder.exists() and _set_aside(tmp_path) == [] and len(_done(tmp_path)) == 2
    registry.recover()
    assert not folder.exists() and _done(tmp_path) == []


def test_a_removal_that_cannot_move_a_set_aside_folder_fails_and_keeps_the_subject(
    tmp_path, monkeypatch
):
    folder = _old(tmp_path)
    _imported(tmp_path)
    shutil.copytree(folder, tmp_path / "transfers/replaced/os")
    _renames(monkeypatch, fail=(1,))
    with pytest.raises(OSError):
        FileRegistry(tmp_path).remove("os")
    assert folder.is_dir()


@pytest.mark.parametrize("length", [218, 255])
def test_a_long_subject_name_is_replaced_and_removed_whole(tmp_path, length):
    name = "a" * length
    folder, staged = _old(tmp_path, name), _stage(tmp_path, name)
    registry = FileRegistry(tmp_path)
    registry.place(staged, name, replace=True)
    assert _set_aside(tmp_path) == [] and _done(tmp_path) == []
    shutil.copytree(folder, tmp_path / "transfers/replaced" / name)
    registry.remove(name)
    assert not folder.exists() and _set_aside(tmp_path) == []


async def test_a_copy_with_a_long_source_name_leaves_nothing_set_aside(tmp_path):
    _old(tmp_path)
    registry, source = FileRegistry(tmp_path), "s" * 255
    for text in ("first", "second"):
        staged = registry.transfer("copy")
        _write(staged / "a.pdf", text)
        registry.place_copy("os", source, staged)
    assert (registry.copy_path("os", source) / "a.pdf").read_text() == "second"
    assert not list((tmp_path / "transfers").rglob("*.pdf"))
    assert _left(tmp_path) == []


@pytest.mark.parametrize("damaged", ["../../subjects/other", "{home}/subjects/other", "", 7])
def test_remove_never_takes_a_path_from_a_damaged_manifest_name(tmp_path, damaged):
    folder = _old(tmp_path)
    other = tmp_path / "subjects/other"
    beside = tmp_path / "transfers/replaced-copies/beside"
    shutil.copytree(folder, other)
    shutil.copytree(folder, beside)
    if isinstance(damaged, str):
        damaged = damaged.format(home=tmp_path)
    (folder / "manifest.json").write_text(
        json.dumps({"name": damaged, "title": None, "created_at": "t"}), encoding="utf-8"
    )

    FileRegistry(tmp_path).remove("os")
    assert other.is_dir() and beside.is_dir() and not folder.exists()


def test_remove_leaves_the_subject_of_an_unfinished_replace_to_come_back(tmp_path):
    """Its put-back failed and `index` then made a new subject at the name: the only copy."""
    folder = _old(tmp_path)
    old, copies = tmp_path / "transfers/replaced/os", tmp_path / "transfers/replaced-copies/os"
    shutil.copytree(folder, old)
    _write(copies / "lab/only.pdf", "old")
    held = _tree(old), _tree(copies)

    registry = FileRegistry(tmp_path)
    registry.remove("os")
    assert not folder.exists() and (_tree(old), _tree(copies)) == held
    registry.recover()
    assert registry.manifest("os").title == "old"


def test_remove_takes_the_copy_a_subject_that_replaced_nothing_set_aside(tmp_path):
    _old(tmp_path)
    copies = tmp_path / "transfers/replaced-copies/os"
    _write(copies / "lab/only.pdf", "old")
    FileRegistry(tmp_path).remove("os")
    assert not copies.exists()


def test_remove_deletes_no_set_aside_folder_when_the_manifest_cannot_be_read(tmp_path):
    folder = _old(tmp_path)
    asides = [tmp_path / "transfers" / name for name in ("replaced/os", "replaced-copies/os")]
    for aside in asides:
        shutil.copytree(folder, aside)
    (folder / "manifest.json").write_text("{", encoding="utf-8")

    FileRegistry(tmp_path).remove("os")
    assert not folder.exists() and all(aside.is_dir() for aside in asides)


def test_a_removal_whose_rename_fails_keeps_the_course(tmp_path, monkeypatch):
    folder = _old(tmp_path)
    before = _tree(folder)
    with monkeypatch.context() as patch:
        _renames(patch, fail=(1,))
        with pytest.raises(OSError, match="boom"):
            FileRegistry(tmp_path).remove("os")
    assert _tree(folder) == before
    FileRegistry(tmp_path).recover()
    assert _tree(folder) == before and not list((tmp_path / "transfers").iterdir())


@pytest.mark.parametrize("content", [None, "not a database", "without the table"])
def test_a_marker_is_read_without_leaving_a_file(tmp_path, content):
    path = tmp_path / "subject.db"
    if content == "without the table":
        with contextlib.closing(sqlite3.connect(path)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE other (id)")
    elif content is not None:
        _write(path, content)
    before = _tree(tmp_path)
    assert marker_at(tmp_path) is None
    assert _tree(tmp_path) == before


def test_a_marker_is_the_time_the_database_was_created(tmp_path):
    folder = _old(tmp_path, marker="m1")
    before = _tree(folder)
    assert marker_at(folder) == "m1"
    assert _tree(folder) == before


@pytest.mark.parametrize("marker, recorded", [("m1", "m1"), (None, "t1")])
def test_a_replace_records_whom_it_replaced(tmp_path, marker, recorded):
    _old(tmp_path, marker=marker)
    registry = FileRegistry(tmp_path)
    registry.place(_stage(tmp_path), "os", replace=True)
    assert registry.manifest("os").replaced == recorded
    registry.place(_stage(tmp_path, "db"), "db", replace=True)
    assert "replaced" not in _manifest_json(tmp_path / "subjects" / "db")


def test_the_owner_is_written_before_the_course_moves(tmp_path, monkeypatch):
    folder, staged = _old(tmp_path, marker="m1"), _stage(tmp_path)
    before = _tree(folder)
    with monkeypatch.context() as patch:
        patch.setattr(files.os, "rename", _cut)
        with pytest.raises(_Cut):
            FileRegistry(tmp_path).place(staged, "os", replace=True)
    [aside] = (tmp_path / "transfers").glob("set-aside-*")
    owner = json.loads((aside / "owner.json").read_text(encoding="utf-8"))
    assert (owner["subject"], owner["marker"]) == ("os", "m1") and owner["at"]
    assert _tree(folder) == before
    FileRegistry(tmp_path).recover()
    assert _tree(folder) == before and _set_aside(tmp_path) == []


@pytest.mark.parametrize(
    "module, name, of_aside",
    [
        (files.tempfile, "mkstemp", lambda _a, k: k["dir"]),
        (files.os, "replace", lambda a, _k: Path(a[1]).parent),
    ],
    ids=["after mkdir", "before the owner rename"],
)
def test_a_cut_before_the_owner_is_in_place_leaves_nothing(
    tmp_path, monkeypatch, module, name, of_aside
):
    folder, staged = _old(tmp_path), _stage(tmp_path)
    before, real = _tree(folder), getattr(module, name)

    def cut(*args, **kwargs):
        if Path(of_aside(args, kwargs)).name.startswith("set-aside-"):
            raise _Cut
        return real(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(module, name, cut)
        patch.setattr(files.Path, "unlink", lambda *_a, **_k: None)  # a cut runs no cleanup
        with pytest.raises(_Cut):
            FileRegistry(tmp_path).place(staged, "os", replace=True)
    assert _set_aside(tmp_path) and _tree(folder) == before
    FileRegistry(tmp_path).recover()
    assert _tree(folder) == before and _set_aside(tmp_path) == []


def _replace_stopped(home: Path, monkeypatch, how: str) -> None:
    """A real replace that leaves the old course set aside and nothing at its name: `cut` after
    the first rename, or `failed` when neither the new course nor the old one could be moved."""
    staged = _stage(home)
    with monkeypatch.context() as patch:
        if how == "cut":
            _renames(patch, after={1: _cut})
            raised = _Cut
        else:
            _renames(patch, fail=(2, 3))
            raised = ReplacedSubjectSetAside
        with pytest.raises(raised):
            FileRegistry(home).place(staged, "os", replace=True)


def test_a_replace_cut_between_its_renames_is_put_back(tmp_path, monkeypatch):
    folder = _old(tmp_path, marker="m1")
    before = _tree(folder)
    _replace_stopped(tmp_path, monkeypatch, "cut")
    assert not folder.exists()
    FileRegistry(tmp_path).recover()
    assert _tree(folder) == before and _set_aside(tmp_path) == []


@pytest.mark.parametrize("marker", ["m1", None])
def test_a_replace_cut_after_its_renames_is_finished(tmp_path, monkeypatch, marker):
    folder, staged = _old(tmp_path, marker=marker), _stage(tmp_path)
    new, note = _tree(staged / "subjects" / "os"), _manifest_json(staged / "subjects" / "os")
    with monkeypatch.context() as patch:
        _renames(patch, after={2: _cut})
        with pytest.raises(_Cut):
            FileRegistry(tmp_path).place(staged, "os", replace=True)
    assert _set_aside(tmp_path)
    FileRegistry(tmp_path).recover()
    _replaced_by(folder, new, note, marker or "t1")
    assert _set_aside(tmp_path) == [] and _done(tmp_path) == []


def test_a_finished_replace_whose_retire_failed_is_finished(tmp_path, monkeypatch):
    folder, staged = _old(tmp_path), _stage(tmp_path)
    new, note = _tree(staged / "subjects" / "os"), _manifest_json(staged / "subjects" / "os")
    with monkeypatch.context() as patch:
        _renames(patch, fail=(3,))
        FileRegistry(tmp_path).place(staged, "os", replace=True)
    assert _set_aside(tmp_path)
    FileRegistry(tmp_path).recover()
    _replaced_by(folder, new, note)
    assert _set_aside(tmp_path) == []


def test_a_put_back_that_failed_is_done_by_the_next_start(tmp_path, monkeypatch):
    folder = _old(tmp_path)
    before = _tree(folder)
    _replace_stopped(tmp_path, monkeypatch, "failed")
    FileRegistry(tmp_path).recover()
    assert _tree(folder) == before and _set_aside(tmp_path) == []


def test_a_failed_put_back_at_start_is_tried_again(tmp_path, monkeypatch, caplog):
    folder = _old(tmp_path)
    before = _tree(folder)
    _replace_stopped(tmp_path, monkeypatch, "cut")
    with monkeypatch.context() as patch:
        _renames(patch, fail=(1,))
        FileRegistry(tmp_path).recover()
    assert _set_aside(tmp_path) and not (folder / "manifest.json").exists()
    assert "OSError" in caplog.text and str(tmp_path) not in caplog.text
    FileRegistry(tmp_path).recover()
    assert _tree(folder) == before and _set_aside(tmp_path) == []


@pytest.mark.parametrize(
    "later",
    [
        Manifest("os", None, "t"),
        Manifest("os", None, "t", imported=NOTE),
        Manifest("os", None, "t", replaced="another"),
    ],
    ids=["indexed", "imported", "replaced another"],
)
@pytest.mark.parametrize("how, marker", [("failed", "m1"), ("cut", None)])
def test_a_set_aside_course_is_kept_while_another_is_at_its_name(
    tmp_path, monkeypatch, how, marker, later
):
    folder = _old(tmp_path, marker=marker)
    before = _tree(folder)
    _replace_stopped(tmp_path, monkeypatch, how)
    [aside] = (tmp_path / "transfers").glob("set-aside-*")
    held = _tree(aside)
    registry = FileRegistry(tmp_path)
    registry.write_manifest(later)
    registry.recover()
    assert _tree(aside) == held and _manifest_json(folder)["created_at"] == "t"
    shutil.rmtree(folder)
    registry.recover()
    assert _tree(folder) == before and _set_aside(tmp_path) == []


def _aside(
    home: Path,
    folder: str,
    owner: str | None,
    payload: str = "course",
    replaced: str | None = None,
    name: str = "os",
) -> Path:
    """A set-aside folder written by hand: `owner` is the text of its owner.json."""
    aside = home / "transfers" / f"set-aside-{folder}"
    course = Manifest(name, folder, "t", replaced=replaced)
    FileRegistry(aside).write_manifest(course)
    os.rename(aside / "subjects" / name, aside / payload)
    shutil.rmtree(aside / "subjects")
    if owner is not None:
        _write(aside / "owner.json", owner)
    return aside


def _owner(marker: str, at: str = "2026-01-01T00:00:00.000000+00:00", **more) -> str:
    return json.dumps({"subject": "os", "marker": marker, "at": at, **more})


@pytest.mark.parametrize("replaced_older", [False, True])
def test_the_newest_set_aside_course_comes_back_first(tmp_path, replaced_older):
    _aside(tmp_path, "a-older", _owner("m1", "2026-01-01T00:00:00.000000+00:00"))
    _aside(
        tmp_path,
        "b-newer",
        _owner("m2", "2026-02-01T00:00:00.000000+00:00"),
        replaced="m1" if replaced_older else None,
    )
    registry = FileRegistry(tmp_path)
    registry.recover()
    assert registry.manifest("os").title == "b-newer"
    assert _set_aside(tmp_path) == ([] if replaced_older else ["set-aside-a-older"])


def test_a_second_replace_takes_what_the_first_left(tmp_path, monkeypatch):
    _old(tmp_path)
    registry = FileRegistry(tmp_path)
    with monkeypatch.context() as patch:
        _renames(patch, fail=(3,))
        registry.place(_stage(tmp_path), "os", replace=True)
    assert _set_aside(tmp_path)
    registry.place(_stage(tmp_path), "os", replace=True)
    assert _set_aside(tmp_path) == [] and _done(tmp_path) == []


@pytest.mark.parametrize(
    "owner",
    [
        None,
        "{",
        "[]",
        _owner("m", subject="../x"),
        _owner("m", source="../x"),
        _owner("m", source=None),
        json.dumps({"subject": "secretcourse", "marker": 7, "at": "t"}),
        json.dumps({"subject": "secretcourse", "marker": "m"}),
    ],
    ids=["missing", "broken", "list", "subject", "source", "null source", "marker", "no time"],
)
def test_a_set_aside_folder_without_a_readable_owner_is_kept(tmp_path, caplog, owner):
    payload = "copy" if owner and '"source"' in owner else "course"
    aside = _aside(tmp_path, "secretcourse", owner, payload, name="secretcourse")
    held = _tree(aside)
    FileRegistry(tmp_path).recover()
    assert _tree(aside) == held and not (tmp_path / "subjects").exists()
    assert caplog.records
    assert str(tmp_path) not in caplog.text and "secretcourse" not in caplog.text


def test_recover_never_follows_a_linked_set_aside(tmp_path):
    outside, transfers = tmp_path / "outside", tmp_path / "home" / "transfers"
    _write(outside / "whole/course/manifest.json", "{}")
    _write(outside / "whole/owner.json", _owner("m1"))
    _write(outside / "course/manifest.json", "{}")
    before = _tree(outside)
    transfers.mkdir(parents=True)
    (transfers / "set-aside-folder").symlink_to(outside / "whole", target_is_directory=True)
    _write(transfers / "set-aside-payload/owner.json", _owner("m2"))
    (transfers / "set-aside-payload/course").symlink_to(
        outside / "course", target_is_directory=True
    )
    FileRegistry(tmp_path / "home").recover()
    assert _tree(outside) == before and not list(transfers.iterdir())
    assert not (tmp_path / "home/subjects").exists()


def test_a_name_that_cannot_be_reached_is_not_free(tmp_path, monkeypatch):
    aside = _aside(tmp_path, "a", _owner("m1"))
    held, real = _tree(aside), files._exists

    def unreachable(path):
        if path.parent.name == "os":
            raise OSError(5, "boom", str(path))
        return real(path)

    monkeypatch.setattr(files, "_exists", unreachable)
    FileRegistry(tmp_path).recover()
    assert _tree(aside) == held and not (tmp_path / "subjects/os").exists()


def _staged_copy(registry: FileRegistry, text: str) -> Path:
    staged = registry.transfer("copy")
    _write(staged / "a.pdf", text)
    return staged


def _with_copy(home: Path, text: str = "first", marker: str | None = None) -> FileRegistry:
    """A course "os" whose source "lab" holds `a.pdf`."""
    _old(home, marker=marker)
    registry = FileRegistry(home)
    shutil.rmtree(home / "subjects/os/materials")
    registry.place_copy("os", "lab", _staged_copy(registry, text))
    return registry


def _copy_stopped(registry: FileRegistry, monkeypatch, how: str) -> None:
    """A real copy swap that leaves the old copy set aside and nothing in its place."""
    staged = _staged_copy(registry, "second")
    with monkeypatch.context() as patch:
        if how == "cut":
            _renames(patch, after={1: _cut})
            raised = _Cut
        else:
            _renames(patch, fail=(2, 3))
            raised = ReplacedCopySetAside
        with pytest.raises(raised):
            registry.place_copy("os", "lab", staged)


def _asides(home: Path, payload: str) -> list[Path]:
    return [p.parent for p in sorted((home / "transfers").glob(f"set-aside-*/{payload}"))]


def _left(home: Path) -> list[str]:
    """Whatever is under transfers/ but its legacy folders and staged homes."""
    return [
        p.name for p in (home / "transfers").iterdir() if p.name.startswith(("set-aside-", "done-"))
    ]


@pytest.mark.parametrize("marker", ["m1", None])
def test_a_copy_swap_cut_between_its_renames_is_put_back(tmp_path, monkeypatch, marker):
    registry = _with_copy(tmp_path, marker=marker)
    source = registry.copy_path("os", "lab")
    before = _tree(source)
    _copy_stopped(registry, monkeypatch, "cut")
    assert not source.exists()
    registry.recover()
    assert _tree(source) == before and _left(tmp_path) == []


def test_a_copy_swap_cut_after_its_renames_is_finished(tmp_path, monkeypatch):
    registry = _with_copy(tmp_path)
    source = registry.copy_path("os", "lab")
    staged = _staged_copy(registry, "second")
    new = _tree(staged)
    with monkeypatch.context() as patch:
        _renames(patch, after={2: _cut})
        with pytest.raises(_Cut):
            registry.place_copy("os", "lab", staged)
    assert _asides(tmp_path, "copy")
    registry.recover()
    assert _tree(source) == new and _left(tmp_path) == []


def test_a_copy_whose_put_back_failed_comes_back(tmp_path, monkeypatch):
    registry = _with_copy(tmp_path)
    source = registry.copy_path("os", "lab")
    before = _tree(source)
    _copy_stopped(registry, monkeypatch, "failed")
    registry.recover()
    assert _tree(source) == before and _left(tmp_path) == []


def test_a_finished_swap_whose_retire_failed_is_finished(tmp_path, monkeypatch):
    registry = _with_copy(tmp_path)
    source = registry.copy_path("os", "lab")
    staged = _staged_copy(registry, "second")
    new = _tree(staged)
    with monkeypatch.context() as patch:
        _renames(patch, fail=(3,))
        registry.place_copy("os", "lab", staged)
    assert _asides(tmp_path, "copy")
    registry.recover()
    assert _tree(source) == new and _left(tmp_path) == []


def test_a_swap_takes_the_older_set_asides_of_its_source_only(tmp_path, monkeypatch):
    registry = _with_copy(tmp_path)
    _copy_stopped(registry, monkeypatch, "failed")
    other = _aside_copy(tmp_path, "other", "another-course")
    exam = _aside_copy(tmp_path, "exam", "t1", "exam")  # the same course, another source
    legacy = tmp_path / "transfers/replaced-copies/os/lab"
    _write(legacy / "old.pdf", "old")
    registry.place_copy("os", "lab", _staged_copy(registry, "third"))
    assert _asides(tmp_path, "copy") == [exam, other] and not legacy.exists()
    assert _done(tmp_path) == []


def test_a_copy_without_a_manifest_is_placed_only_where_none_is(tmp_path):
    registry = FileRegistry(tmp_path)
    registry.place_copy("os", "lab", _staged_copy(registry, "first"))
    source = registry.copy_path("os", "lab")
    before = _tree(source)
    staged = _staged_copy(registry, "second")
    with pytest.raises(SubjectNotFound):
        registry.place_copy("os", "lab", staged)
    assert _tree(source) == before and not staged.exists()
    (tmp_path / "subjects/os/manifest.json").write_text("{", encoding="utf-8")
    staged = _staged_copy(registry, "second")
    with pytest.raises(SourcesFileInvalid):
        registry.place_copy("os", "lab", staged)
    assert _tree(source) == before and not staged.exists() and _left(tmp_path) == []


def _aside_copy(home: Path, folder: str, marker: str, source: str = "lab") -> Path:
    """A set-aside copy written by hand."""
    aside = home / "transfers" / f"set-aside-{folder}"
    _write(aside / "copy/a.pdf", folder)
    _write(aside / "owner.json", _owner(marker, source=source))
    return aside


def _course_and_copy_aside(home: Path, monkeypatch, how: str) -> dict[str, str]:
    """A real swap and then a real replace stop that way; returns the source's first tree."""
    registry = _with_copy(home, marker="m1")
    before = _tree(registry.copy_path("os", "lab"))
    _copy_stopped(registry, monkeypatch, how)
    _replace_stopped(home, monkeypatch, how)
    assert _asides(home, "copy") and _asides(home, "course")
    return before


@pytest.mark.parametrize("how", ["failed", "cut"])
def test_a_copy_stays_with_its_set_aside_course(tmp_path, monkeypatch, how):
    before = _course_and_copy_aside(tmp_path, monkeypatch, how)
    [copy], [course] = _asides(tmp_path, "copy"), _asides(tmp_path, "course")
    held = _tree(copy), _tree(course)
    registry = FileRegistry(tmp_path)
    registry.write_manifest(Manifest("os", None, "t"))
    registry.recover()
    assert (_tree(copy), _tree(course)) == held
    shutil.rmtree(tmp_path / "subjects/os")
    registry.recover()
    assert _tree(registry.copy_path("os", "lab")) == before and _left(tmp_path) == []


@pytest.mark.parametrize("has", ["nothing", "the source", "no readable manifest"])
@pytest.mark.parametrize("how", ["failed", "cut"])
def test_a_copy_is_never_given_to_another_course(tmp_path, monkeypatch, how, has):
    registry = _with_copy(tmp_path, marker="m1")
    _copy_stopped(registry, monkeypatch, how)
    [aside] = _asides(tmp_path, "copy")
    held = _tree(aside)
    folder = tmp_path / "subjects/os"
    shutil.rmtree(folder)
    registry.write_manifest(Manifest("os", None, "another"))
    if has == "the source":
        _write(folder / "materials/lab/theirs.pdf", "theirs")
    if has == "no readable manifest":
        (folder / "manifest.json").write_text("{", encoding="utf-8")
    present = _tree(folder)
    registry.recover()
    assert _tree(aside) == held and _tree(folder) == present


def test_a_copy_waits_while_a_set_aside_course_has_no_readable_owner(tmp_path, monkeypatch):
    before = _course_and_copy_aside(tmp_path, monkeypatch, "cut")
    [copy], [course] = _asides(tmp_path, "copy"), _asides(tmp_path, "course")
    owner = (course / "owner.json").read_text(encoding="utf-8")
    (course / "owner.json").write_text("{", encoding="utf-8")
    held = _tree(copy), _tree(course)
    registry = FileRegistry(tmp_path)
    registry.recover()
    assert (_tree(copy), _tree(course)) == held
    (course / "owner.json").write_text(owner, encoding="utf-8")
    registry.recover()
    assert _tree(registry.copy_path("os", "lab")) == before and _left(tmp_path) == []


def test_a_copy_waits_when_its_course_was_set_aside_under_another_marker(tmp_path, monkeypatch):
    registry = _with_copy(tmp_path)  # no database yet: the marker is the manifest's time
    before = _tree(registry.copy_path("os", "lab"))
    _copy_stopped(registry, monkeypatch, "cut")
    with SubjectDatabase(tmp_path).engine("os").begin() as conn:
        conn.execute(subject_table.update().values(created_at="m1"))
    _replace_stopped(tmp_path, monkeypatch, "cut")
    with monkeypatch.context() as patch:
        _renames(patch, fail=(1,))  # the course's put-back
        registry.recover()
    assert _asides(tmp_path, "copy") and _asides(tmp_path, "course")
    registry.recover()
    assert _tree(registry.copy_path("os", "lab")) == before and _left(tmp_path) == []


def test_a_copy_finds_its_course_after_its_database_appears(tmp_path, monkeypatch):
    registry = _with_copy(tmp_path)
    before = _tree(registry.copy_path("os", "lab"))
    _copy_stopped(registry, monkeypatch, "cut")
    with SubjectDatabase(tmp_path).engine("os").begin() as conn:
        conn.execute(subject_table.update().values(created_at="m1"))
    registry.recover()
    assert _tree(registry.copy_path("os", "lab")) == before and _left(tmp_path) == []


def _earlier_and_replaced(home: Path) -> tuple[dict[str, Path], FileRegistry]:
    """The course "os" records "replaced" as replaced, whose manifest's time is "manifest-time"
    and whose database's marker is "replaced"."""
    scratch = home / "scratch"
    FileRegistry(scratch).write_manifest(Manifest("os", "replaced", "manifest-time"))
    with SubjectDatabase(scratch).engine("os").begin() as conn:
        conn.execute(subject_table.update().values(created_at="replaced"))
    registry = FileRegistry(home)
    registry.write_manifest(Manifest("os", "present", "present", replaced="replaced"))
    _write(home / "subjects/os/materials/lab/present.pdf", "present")
    course = home / "transfers" / "set-aside-replaced"
    course.mkdir(parents=True)
    os.rename(scratch / "subjects/os", course / "course")
    _write(course / "owner.json", _owner("replaced"))
    return {
        "own": _aside_copy(home, "own", "present"),
        "earlier copy": _aside_copy(home, "earlier-copy", "gone"),
        "earlier": _aside(home, "earlier", _owner("t", "2025-01-01T00:00:00.000000+00:00")),
        "replaced": course,
        "database copy": _aside_copy(home, "database-copy", "replaced"),
        "manifest copy": _aside_copy(home, "manifest-copy", "manifest-time", "exam"),
    }, registry


def test_remove_takes_its_own_set_asides_and_no_others(tmp_path):
    asides, registry = _earlier_and_replaced(tmp_path)
    _aside_copy(tmp_path, "earlier-own", "t", "old")
    registry.remove("os")
    kept = sorted(
        [asides["earlier copy"], asides["earlier"], tmp_path / "transfers/set-aside-earlier-own"]
    )
    assert sorted((tmp_path / "transfers").glob("set-aside-*")) == kept
    assert _done(tmp_path) == []
    registry.recover()
    assert registry.manifest("os").title == "earlier"
    assert (registry.copy_path("os", "old") / "a.pdf").read_text() == "earlier-own"


@pytest.mark.parametrize("cut_after", [0, 1, 2, 3, 4, 5])
def test_a_cut_remove_never_brings_the_replaced_course_back(tmp_path, monkeypatch, cut_after):
    """Renames: the own copy, the two copies of the replaced course, that course, the present
    course."""
    asides, registry = _earlier_and_replaced(tmp_path)
    present = _tree(tmp_path / "subjects/os")
    with monkeypatch.context() as patch:
        if cut_after:
            _renames(patch, after={cut_after: _cut})
        else:
            patch.setattr(files.os, "rename", _cut)
        with pytest.raises(_Cut):
            registry.remove("os")
    registry.recover()
    manifest = registry.manifest("os")
    if cut_after < 5:
        assert _tree(tmp_path / "subjects/os") == present
    else:
        assert manifest.title == "earlier"
    for name in ("replaced", "database copy", "manifest copy"):
        assert not asides[name].exists()


def test_remove_keeps_the_course_when_a_set_aside_cannot_be_moved(tmp_path, monkeypatch):
    asides, registry = _earlier_and_replaced(tmp_path)
    _renames(monkeypatch, fail=(1,))
    with pytest.raises(OSError, match="boom"):
        registry.remove("os")
    assert (tmp_path / "subjects/os/manifest.json").is_file()
    assert all(aside.is_dir() for aside in asides.values())


def test_remove_touches_no_owned_set_aside_when_the_manifest_cannot_be_read(tmp_path):
    asides, registry = _earlier_and_replaced(tmp_path)
    (tmp_path / "subjects/os/manifest.json").write_text("{", encoding="utf-8")
    registry.remove("os")
    assert not (tmp_path / "subjects/os").exists()
    assert all(aside.is_dir() for aside in asides.values())


@pytest.mark.parametrize("by", ["recover", "place", "remove"])
def test_a_cut_between_a_copy_and_its_course_leaves_nothing_for_good(tmp_path, monkeypatch, by):
    registry = FileRegistry(tmp_path)
    registry.write_manifest(Manifest("os", "new", "new", imported=NOTE, replaced="replaced"))
    course = _aside(tmp_path, "replaced", _owner("replaced"))
    copy = _aside_copy(tmp_path, "copy", "replaced")
    with monkeypatch.context() as patch:
        _renames(patch, after={1: _cut})
        with pytest.raises(_Cut):
            if by == "recover":
                registry.recover()
            elif by == "place":
                registry.place(_stage(tmp_path), "os", replace=True)
            else:
                registry.remove("os")
    assert course.exists() and not copy.exists()
    registry.recover()
    assert _left(tmp_path) == []


def test_a_course_stays_while_its_copy_cannot_be_moved(tmp_path, monkeypatch):
    registry = FileRegistry(tmp_path)
    registry.write_manifest(Manifest("os", "new", "new", imported=NOTE, replaced="replaced"))
    course = _aside(tmp_path, "replaced", _owner("replaced"))
    copy = _aside_copy(tmp_path, "copy", "replaced")
    with monkeypatch.context() as patch:
        _renames(patch, fail=(1,))
        registry.recover()
    assert course.exists() and copy.exists()
    registry.recover()
    assert _left(tmp_path) == []


def test_a_replace_that_cannot_move_a_copy_keeps_its_course(tmp_path, monkeypatch):
    registry = _with_copy(tmp_path, marker="m1")
    _copy_stopped(registry, monkeypatch, "failed")
    with monkeypatch.context() as patch:
        _renames(patch, fail=(3,))  # the copy's retire, after the two renames of the replace
        registry.place(_stage(tmp_path), "os", replace=True)
    assert _asides(tmp_path, "course") and _asides(tmp_path, "copy")
    registry.recover()
    assert _left(tmp_path) == []


def test_a_replace_takes_the_old_courses_copies(tmp_path, monkeypatch):
    registry = _with_copy(tmp_path, marker="m1")
    with monkeypatch.context() as patch:
        _renames(patch, fail=(3,))  # the old copy's retire
        registry.place_copy("os", "lab", _staged_copy(registry, "second"))
    assert _asides(tmp_path, "copy")
    other = _aside_copy(tmp_path, "other", "another-course")
    registry.place(_stage(tmp_path), "os", replace=True)
    assert sorted((tmp_path / "transfers").glob("set-aside-*")) == [other]
    assert _done(tmp_path) == []


def test_a_newer_owned_copy_comes_back_before_a_legacy_one(tmp_path):
    registry = FileRegistry(tmp_path)
    registry.write_manifest(Manifest("os", None, "t"))
    _write(tmp_path / "transfers/replaced-copies/os/lab/a.pdf", "legacy")
    _aside_copy(tmp_path, "newer", "t")
    registry.recover()
    assert (registry.copy_path("os", "lab") / "a.pdf").read_text() == "newer"
    assert _left(tmp_path) == [] and not list((tmp_path / "transfers").rglob("*.pdf"))


def test_a_copy_whose_course_is_nowhere_is_deleted_once_the_name_is_free(tmp_path):
    copy = _aside_copy(tmp_path, "orphan", "gone")
    FileRegistry(tmp_path).recover()
    assert not copy.exists() and _left(tmp_path) == []


def test_a_copy_waits_for_a_set_aside_course_whose_name_differs_in_case(tmp_path, monkeypatch):
    course = _aside(tmp_path, "course", _owner("m1", subject="OS"), name="OS")
    copy = _aside_copy(tmp_path, "copy", "another-marker")
    with monkeypatch.context() as patch:
        _renames(patch, fail=(1,))  # the course's put-back
        FileRegistry(tmp_path).recover()
    assert course.exists() and copy.exists()


def test_a_replace_leaves_an_earlier_set_aside_course_it_did_not_replace(tmp_path):
    aside = _aside(tmp_path, "earlier", _owner("m0"))
    _old(tmp_path)
    registry = FileRegistry(tmp_path)
    registry.write_manifest(Manifest("os", "old", "t1", replaced="another"))
    held = _tree(aside)
    registry.place(_stage(tmp_path), "os", replace=True)
    assert _tree(aside) == held


def test_a_set_aside_course_comes_back_over_a_folder_without_a_manifest(tmp_path):
    aside = _aside(tmp_path, "cut", _owner("m1"))
    before = _tree(aside / "course")
    _write(tmp_path / "subjects/os/subject.db", "a reader's")
    FileRegistry(tmp_path).recover()
    assert _tree(tmp_path / "subjects/os") == before and _set_aside(tmp_path) == []


class _ExactRegistry(CaseTellingRegistry):
    def present(self, subject: str) -> bool:
        return subject in os.listdir(self.home / "subjects")


@pytest.mark.parametrize("payload", ["course", "copy"])
def test_recover_leaves_a_set_aside_folder_while_its_name_is_taken_in_another_case(
    tmp_path, caplog, payload
):
    more = {"source": "lab"} if payload == "copy" else {}
    aside = _aside(tmp_path, "waits", _owner("m1", **more), payload)
    held = _tree(aside)
    registry = _ExactRegistry(tmp_path)
    registry.write_manifest(Manifest("OS", None, "another"))
    registry.recover()
    assert _tree(aside) == held and not caplog.records  # not even tried


def test_a_copy_waits_for_a_course_an_earlier_groundly_left_set_aside(tmp_path, monkeypatch):
    legacy = tmp_path / "transfers/replaced/os"
    legacy.parent.mkdir(parents=True)
    os.rename(_old(tmp_path), legacy)
    aside = _aside_copy(tmp_path, "waits", "m1")
    held = _tree(aside)
    with monkeypatch.context() as patch:
        _renames(patch, fail=(1,))  # the course's put-back
        FileRegistry(tmp_path).recover()
    assert legacy.exists() and _tree(aside) == held


@pytest.mark.parametrize("swap", ["course", "copy"])
def test_the_owner_file_is_synced_before_the_payload_moves(tmp_path, monkeypatch, swap):
    if swap == "course":
        _old(tmp_path)
        registry, staged = FileRegistry(tmp_path), _stage(tmp_path)
    else:
        registry = _with_copy(tmp_path)
        staged = _staged_copy(registry, "second")
    events: list = []
    real_sync, real_rename = files._sync, os.rename

    def sync(fd):
        events.append(os.fstat(fd).st_ino)
        real_sync(fd)

    def rename(source, target):
        target = Path(target)
        if target.parent.name.startswith("set-aside-"):
            paths = (target.parent / "owner.json", target.parent, target.parent.parent)
            events.append([p.stat().st_ino for p in paths])
        real_rename(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(files, "_sync", sync)
        patch.setattr(os, "rename", rename)
        if swap == "course":
            registry.place(staged, "os", replace=True)
        else:
            registry.place_copy("os", "lab", staged)
    moved = next(i for i, event in enumerate(events) if isinstance(event, list))
    assert events[:moved] == events[moved]


def _sync_refuses(patch, refused) -> list[bool]:
    """Every sync call fails for what `refused` picks; returns what fsync was still given."""
    synced: list[bool] = []
    real = os.fsync

    def fsync(fd):
        folder = stat.S_ISDIR(os.fstat(fd).st_mode)
        if refused(folder):
            raise OSError(errno.EIO, "boom")
        synced.append(folder)
        real(fd)

    def fcntl(*_args):
        raise OSError(errno.ENOTSUP, "boom")

    patch.setattr(os, "fsync", fsync)
    if files.fcntl is not None:
        patch.setattr(files.fcntl, "fcntl", fcntl)
    return synced


@pytest.mark.parametrize("folders_refuse", [False, True], ids=["all sync", "no folder syncs"])
def test_a_replace_falls_back_to_fsync_and_goes_on_without_folder_syncs(
    tmp_path, monkeypatch, folders_refuse
):
    folder, staged = _old(tmp_path), _stage(tmp_path)
    new = _tree(staged / "subjects/os")
    note = _manifest_json(staged / "subjects/os")
    with monkeypatch.context() as patch:
        synced = _sync_refuses(patch, lambda is_folder: is_folder and folders_refuse)
        FileRegistry(tmp_path).place(staged, "os", replace=True)
    assert synced == ([False] if folders_refuse else [False, True, True])
    _replaced_by(folder, new, note)


def test_an_owner_file_that_cannot_be_synced_refuses_the_replace(tmp_path, monkeypatch):
    folder, staged = _old(tmp_path), _stage(tmp_path)
    before = _tree(folder)
    with monkeypatch.context() as patch:
        _sync_refuses(patch, lambda is_folder: not is_folder)
        with pytest.raises(OSError, match="boom"):
            FileRegistry(tmp_path).place(staged, "os", replace=True)
    assert _tree(folder) == before and _set_aside(tmp_path) == []


def test_a_backup_note_is_never_written_to_another_or_a_removed_course(tmp_path):
    registry = FileRegistry(tmp_path)
    registry.write_manifest(Manifest("apd", None, "first"))
    registry.write_backup_note("apd", "first", "kept")

    with pytest.raises(SubjectNotFound):
        registry.write_backup_note("apd", "second", "another's")
    assert registry.backup_note("apd") == "kept"

    registry.remove("apd")
    with pytest.raises(SubjectNotFound):
        registry.write_backup_note("apd", "first", "back")
    assert not (tmp_path / "subjects" / "apd").exists()
    assert registry.backup_note("apd") is None
