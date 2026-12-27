import asyncio
import logging
import os
import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import RagUnavailable
from groundly_server.modules.subjects import (
    UNREADABLE,
    CourseFiles,
    InvalidSubjectName,
    ListSubjects,
    Manifest,
    Material,
    Outline,
    RemoveSubject,
    SetTitle,
    Source,
    SubjectBeingIndexed,
    SubjectBusy,
    SubjectNotFound,
    build_outline,
    coverage,
    unread_cause,
)
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from groundly_server.modules.subjects.application import (
    ListSubjectsHandler,
    OutlineHandler,
    RemoveSubjectHandler,
    SetTitleHandler,
    SubjectCatalog,
)

from tests.server.fakes import InMemorySubjectStore


def material(source, path, pages=None, available=True, status="indexed"):
    return Material(
        source=source,
        relative_path=path,
        sha256="x",
        size=1,
        mtime_ns=1,
        status=status,
        available=available,
        pages=pages,
        chunks=1,
        error=None,
        indexed_at="t",
    )


class FakeRag:
    def __init__(self, fail=None):
        self.dropped = []
        self.fail = fail

    async def drop(self, subject):
        if self.fail is not None:
            raise self.fail
        self.dropped.append(subject)


class FakeJobs:
    def __init__(self, active=None):
        self._active = active

    def active(self, subject):
        return self._active

    def admission(self, subject):
        return asyncio.Lock()


def subject(registry, tmp_path, name="demo", folder="corpus"):
    (tmp_path / folder).mkdir(exist_ok=True)
    registry.write_manifest(Manifest(name, None, "t"))
    registry.write_sources(name, [Source("corpus", tmp_path / folder)])


def test_the_outline_lists_folders_before_files_each_by_name():
    tree = build_outline(
        [("corpus", True)],
        [
            material("corpus", "z.md"),
            material("corpus", "Lectures/02.pdf", pages=4),
            material("corpus", "Labs/b.png", pages=1),
            material("corpus", "Labs/a.md", status="failed"),
            material("other", "x.md"),
        ],
    )
    (root,) = tree
    assert (root.name, root.kind, root.available) == ("corpus", "source", True)
    assert [(c.name, c.kind) for c in root.children] == [
        ("Labs", "folder"),
        ("Lectures", "folder"),
        ("z.md", "file"),
    ]
    labs = root.children[0]
    assert [(c.name, c.available, c.pages, c.status) for c in labs.children] == [
        ("a.md", True, None, "failed"),
        ("b.png", True, 1, "indexed"),
    ]


def test_the_outline_shows_waiting_files_and_drops_deleted_ones():
    (root,) = build_outline(
        [("corpus", True)],
        [
            material("corpus", "new.md", status=None),
            material("corpus", "gone.md", available=False),
            material("corpus", "Old/gone.md", available=False),
        ],
    )
    assert [(c.name, c.status) for c in root.children] == [("new.md", "waiting")]


async def test_every_recorded_index_is_read_with_its_own_files(tmp_path):
    database = SubjectDatabase(tmp_path)
    store = SqlSubjectStore(database)
    assert await store.indexes("demo") == [] and not database.exists("demo")
    FileRegistry(tmp_path).write_manifest(Manifest("demo", None, "t"))
    seen = replace(material("corpus", "a.md"), status=None)
    await store.record_scan("demo", "default", "Standard", [seen], set())
    await store.save("demo", "default", [material("corpus", "a.md")])
    with database.engine("demo").begin() as conn:  # a second one, which no request makes yet
        conn.exec_driver_sql("INSERT INTO indexes VALUES ('fixed', 'Fixed-size', 'u', 0)")
    found = await store.indexes("demo")
    assert [(i.name, i.title, i.active) for i, _ in found] == [
        ("default", "Standard", True),
        ("fixed", "Fixed-size", False),
    ]
    assert [[m.status for m in files] for _, files in found] == [["indexed"], [None]]


async def _course(tmp_path, materials):
    registry, store = FileRegistry(tmp_path / "home"), InMemorySubjectStore()
    subject(registry, tmp_path)
    await store.save("demo", "default", materials)
    (found,) = (
        await ListSubjectsHandler(registry, store, _NoMaps()).handle(ListSubjects())
    ).subjects
    return found


async def test_the_course_list_counts_waiting_and_failed_files(tmp_path):
    found = await _course(
        tmp_path,
        [
            material("corpus", "read.md"),
            material("corpus", "new.md", status=None),
            material("corpus", "broken.md", status="failed"),
            material("corpus", "big.md", status="skipped"),
            material("corpus", "gone.md", status=None, available=False),
        ],
    )
    assert (found.materials, found.indexed, found.waiting, found.failed) == (4, True, 1, 1)


async def test_a_course_whose_files_all_wait_is_not_indexed(tmp_path):
    found = await _course(
        tmp_path,
        [
            material("corpus", "a.md", status=None),
            material("corpus", "b.md", status=None),
            material("corpus", "gone.md", available=False),
        ],
    )
    assert (found.materials, found.indexed, found.waiting, found.failed) == (2, False, 2, 0)


def test_an_unavailable_source_marks_every_file_unavailable():
    (root,) = build_outline([("corpus", False)], [material("corpus", "Labs/a.md")])
    assert not root.available and not root.children[0].children[0].available


class _NoMaps:
    async def mapped(self, subject: str) -> bool:
        return False


async def test_a_broken_subject_is_named_and_the_others_are_listed(tmp_path):
    registry, store = FileRegistry(tmp_path / "home"), InMemorySubjectStore()
    subject(registry, tmp_path, "demo")
    subject(registry, tmp_path, "zbroken")
    (tmp_path / "home/subjects/zbroken/sources.toml").write_text("[[sources]\n")
    await store.save("demo", "default", [material("corpus", "a.md")])
    result = await ListSubjectsHandler(registry, store, _NoMaps()).handle(ListSubjects())
    assert [(s.name, s.materials) for s in result.subjects] == [("demo", 1)]
    assert [(s.name, s.available) for s in result.subjects[0].sources] == [("corpus", True)]
    assert [b.name for b in result.broken] == ["zbroken"]
    assert "sources.toml" in result.broken[0].error


async def test_a_title_is_stored_as_a_label_and_the_name_stays(tmp_path):
    registry, store = FileRegistry(tmp_path / "home"), InMemorySubjectStore()
    subject(registry, tmp_path)
    info = await SetTitleHandler(registry, store, _NoMaps()).handle(
        SetTitle("demo", "Operating Systems")
    )
    assert (info.name, info.title) == ("demo", "Operating Systems")
    assert registry.manifest("demo") == Manifest("demo", "Operating Systems", "t")
    with pytest.raises(SubjectNotFound):
        await SetTitleHandler(registry, store, _NoMaps()).handle(SetTitle("nope", "x"))


async def test_remove_drops_the_index_then_the_subject(tmp_path):
    registry, rag = FileRegistry(tmp_path / "home"), FakeRag()
    subject(registry, tmp_path)
    removed = await RemoveSubjectHandler(registry, rag, FakeJobs()).handle(RemoveSubject("demo"))
    assert removed.subject == "demo" and rag.dropped == ["demo"]
    assert registry.manifest("demo") is None and (tmp_path / "corpus").is_dir()


@pytest.mark.parametrize("fail", [SubjectBeingIndexed("demo"), RagUnavailable()])
async def test_a_failed_drop_keeps_the_subject(tmp_path, fail):
    registry = FileRegistry(tmp_path / "home")
    subject(registry, tmp_path)
    with pytest.raises(type(fail)):
        await RemoveSubjectHandler(registry, FakeRag(fail), FakeJobs()).handle(
            RemoveSubject("demo")
        )
    assert registry.manifest("demo") is not None


@pytest.mark.parametrize("state", ["queued", "running", "cancelling"])
async def test_remove_is_refused_while_the_subject_has_a_job(tmp_path, state):
    registry, rag = FileRegistry(tmp_path / "home"), FakeRag()
    subject(registry, tmp_path)
    with pytest.raises(SubjectBusy) as info:
        await RemoveSubjectHandler(registry, rag, FakeJobs(("demo", 7, state))).handle(
            RemoveSubject("demo")
        )
    assert str(info.value) == (
        f"demo has job 7 {state} — wait for it or run `groundly jobs cancel 7`"
    )
    assert rag.dropped == [] and registry.manifest("demo") is not None


async def test_remove_refuses_bad_and_unknown_names_before_the_rag(tmp_path):
    registry, rag = FileRegistry(tmp_path / "home"), FakeRag()
    with pytest.raises(InvalidSubjectName):
        await RemoveSubjectHandler(registry, rag, FakeJobs()).handle(RemoveSubject(".."))
    with pytest.raises(SubjectNotFound):
        await RemoveSubjectHandler(registry, rag, FakeJobs()).handle(RemoveSubject("demo"))
    assert rag.dropped == []


async def test_a_subject_with_an_unreadable_manifest_can_still_be_removed(tmp_path):
    registry, rag = FileRegistry(tmp_path / "home"), FakeRag()
    subject(registry, tmp_path)
    (tmp_path / "home/subjects/demo/manifest.json").write_text("{not json")
    await RemoveSubjectHandler(registry, rag, FakeJobs()).handle(RemoveSubject("demo"))
    assert not (tmp_path / "home/subjects/demo").exists()


async def test_a_subject_whose_manifest_is_refused_can_still_be_removed(tmp_path, monkeypatch):
    registry, rag = FileRegistry(tmp_path / "home"), FakeRag()
    subject(registry, tmp_path)
    read_text = Path.read_text

    def refused(self, *args, **kwargs):
        if self.name == "manifest.json":
            raise PermissionError(13, "Permission denied", str(self))
        return read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", refused)
    await RemoveSubjectHandler(registry, rag, FakeJobs()).handle(RemoveSubject("demo"))
    assert rag.dropped == ["demo"] and not (tmp_path / "home/subjects/demo").exists()


async def test_the_outline_names_the_subject_and_its_title(tmp_path):
    registry, store = FileRegistry(tmp_path / "home"), InMemorySubjectStore()
    subject(registry, tmp_path)
    await store.save("demo", "default", [material("corpus", "Labs/a.md")])
    outline = await OutlineHandler(registry, store).handle(Outline("demo"))
    assert (outline.subject, outline.title) == ("demo", None)
    assert outline.sources[0].children[0].children[0].name == "a.md"


@pytest.mark.parametrize(
    "before, now, counts",
    [
        (None, [("s", True, "indexed")], (0, 0)),
        (None, [("s", True, None)], (1, 0)),
        (None, [("s", True, "failed")], (0, 1)),
        (None, [("s", True, "skipped")], (0, 0)),
        (None, [("s", False, None)], (0, 0)),
        ([("s", True, None)], [("s", True, "indexed")], (1, 0)),  # became indexed meanwhile
        ([("r", True, "indexed")], [("s", True, "indexed")], (1, 0)),  # changed meanwhile
        ([("s", True, "indexed")], [("s", True, "failed")], (0, 1)),  # failed meanwhile
        ([("s", True, "skipped")], [("s", True, "skipped")], (0, 0)),
        ([("s", True, "indexed")], [("s", False, "indexed")], (0, 0)),  # deleted meanwhile
        ([], [("s", True, "indexed")], (1, 0)),  # new meanwhile
        ([("s", True, "indexed")], [("s", True, "indexed")], (0, 0)),
    ],
)
def test_coverage_counts_each_state_once(before, now, counts):
    def rows(states):
        return [
            Material("c", "a.pdf", sha, 1, 1, status, available, None, 0, None, None)
            for sha, available, status in states
        ]

    result = coverage(rows(now), None if before is None else rows(before))
    assert (result.waiting, result.failed) == counts


def test_the_cause_of_each_state():
    then = "connect its source if it is unplugged, then run `groundly index apd`"
    assert unread_cause("apd", None, True, None) == f"changed since it was indexed — {then}"
    assert unread_cause("apd", None, False, None) == f"isn't indexed yet — {then}"
    assert unread_cause("apd", "failed", False, "locked") == "couldn't be read: locked"
    assert unread_cause("apd", "skipped", False, "a video") == "isn't read: a video"


async def _listed(registry, store):
    return await ListSubjectsHandler(registry, store, _NoMaps()).handle(ListSubjects())


def _two(tmp_path):
    registry = FileRegistry(tmp_path / "home")
    subject(registry, tmp_path, "demo")
    subject(registry, tmp_path, "other")
    return registry


def _only_other_is_broken(result, error=UNREADABLE):
    assert [s.name for s in result.subjects] == ["demo"]
    assert [(b.name, b.error) for b in result.broken] == [("other", error)]


@pytest.mark.parametrize("part", ["header", "body"])
async def test_a_damaged_database_costs_only_its_own_course(tmp_path, caplog, part):
    registry = _two(tmp_path)
    database = SubjectDatabase(tmp_path / "home")
    await SqlSubjectStore(database).save("other", "default", [material("corpus", "secret-name.md")])
    database.engine("other").dispose()
    path = tmp_path / "home/subjects/other/subject.db"
    with sqlite3.connect(path) as conn:
        conn.execute("pragma wal_checkpoint(truncate)")
        page = conn.execute("pragma page_size").fetchone()[0]
    conn.close()
    data = path.read_bytes()
    keep = 0 if part == "header" else page
    path.write_bytes(data[:keep] + b"\xab" * (len(data) - keep))
    caplog.set_level(logging.DEBUG)

    result = await _listed(registry, SqlSubjectStore(SubjectDatabase(tmp_path / "home")))

    _only_other_is_broken(result)
    reply = result.model_dump_json()
    assert "SELECT" not in reply and "sqlite" not in reply
    assert "DatabaseError" in caplog.text
    for secret in ("SELECT", "secret-name", str(tmp_path), "malformed", "not a database"):
        assert secret not in caplog.text


async def test_a_course_removed_during_the_list_is_left_out(tmp_path):
    registry = _two(tmp_path)

    class Removing(InMemorySubjectStore):
        def __init__(self, fail):
            super().__init__()
            self.fail = fail

        async def course(self, name):
            if name == "other":
                shutil.rmtree(tmp_path / "home/subjects/other")
                if self.fail:
                    raise OSError("gone")
            return CourseFiles("default", [])

    for fail in (False, True):
        subject(registry, tmp_path, "other")
        result = await _listed(registry, Removing(fail))
        assert [s.name for s in result.subjects] == ["demo"] and result.broken == []


async def test_an_unreadable_sources_file_costs_only_its_own_course(tmp_path, caplog, monkeypatch):
    registry = _two(tmp_path)
    folder = tmp_path / "home/subjects/other"
    caplog.set_level(logging.DEBUG)
    read_text = Path.read_text

    def refused_read(self, *args, **kwargs):
        if self == folder / "sources.toml":
            raise PermissionError(13, "Permission denied", str(self))
        return read_text(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", refused_read)
        _only_other_is_broken(await _listed(registry, InMemorySubjectStore()))

    stat = os.stat
    for name in ("manifest.json", "sources.toml"):

        def refused_stat(path, *args, name=name, **kwargs):
            if str(path) == str(folder / name):
                raise PermissionError(13, "Permission denied", str(path))
            return stat(path, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(os, "stat", refused_stat)
            _only_other_is_broken(await _listed(registry, InMemorySubjectStore()))
            assert SubjectCatalog(registry, InMemorySubjectStore()).names() == ["demo", "other"]

    assert "PermissionError" in caplog.text
    assert str(tmp_path) not in caplog.text and "Permission denied" not in caplog.text


@pytest.mark.parametrize("folder", ["apd-copy", "apd copy"])
async def test_a_manifest_with_another_name_costs_only_its_own_course(tmp_path, folder):
    registry = FileRegistry(tmp_path / "home")
    subject(registry, tmp_path, "apd")
    shutil.copytree(tmp_path / "home/subjects/apd", tmp_path / "home/subjects" / folder)
    result = await _listed(registry, InMemorySubjectStore())
    assert [s.name for s in result.subjects] == ["apd"]
    (broken,) = result.broken
    cause = "invalid source name" if " " in folder else "is not the name of this folder"
    assert broken.name == folder and cause in broken.error


async def test_a_manifest_name_that_is_not_text_costs_only_its_own_course(tmp_path):
    registry = _two(tmp_path)
    (tmp_path / "home/subjects/other/manifest.json").write_text(
        '{"name": 5, "title": null, "created_at": "t"}'
    )
    result = await _listed(registry, InMemorySubjectStore())
    assert [s.name for s in result.subjects] == ["demo"]
    assert [b.name for b in result.broken] == ["other"]
    assert "is not the name of this folder" in result.broken[0].error


async def test_a_value_error_without_a_name_keeps_its_text_out_of_the_reply(tmp_path):
    registry = _two(tmp_path)

    class Failing(InMemorySubjectStore):
        async def course(self, name):
            if name == "other":
                raise ValueError("SELECT secret FROM materials")
            return CourseFiles("default", [])

    _only_other_is_broken(await _listed(registry, Failing()))


async def test_the_outline_names_failed_files_with_their_cause(tmp_path):
    registry, store = FileRegistry(tmp_path / "home"), InMemorySubjectStore()
    subject(registry, tmp_path)
    (tmp_path / "labs").mkdir()
    registry.write_sources(
        "demo", [Source("corpus", tmp_path / "corpus"), Source("alabs", tmp_path / "labs")]
    )
    await store.save(
        "demo",
        "default",
        [
            replace(material("alabs", "x.pdf", status="failed"), error="no text"),
            replace(material("corpus", "b.pdf", status="failed"), error="broken"),
            replace(material("corpus", "a.pdf", status="failed"), error="timed out"),
            material("corpus", "ok.md"),
            material("corpus", "skip.md", status="skipped"),
            material("unlisted", "y.pdf", status="failed"),
        ],
    )
    outline = await OutlineHandler(registry, store).handle(Outline("demo"))
    assert [(f.source, f.path, f.error) for f in outline.failed] == [
        ("corpus", "a.pdf", "timed out"),
        ("corpus", "b.pdf", "broken"),
        ("alabs", "x.pdf", "no text"),
    ]


async def test_a_deleted_failed_file_leaves_the_outline_and_one_on_an_unplugged_source_stays(
    tmp_path,
):
    registry, store = FileRegistry(tmp_path / "home"), InMemorySubjectStore()
    subject(registry, tmp_path)
    shutil.rmtree(tmp_path / "corpus")  # the source is unplugged: its files stay as scanned
    await store.save(
        "demo",
        "default",
        [
            material("corpus", "gone.pdf", status="failed", available=False),
            material("corpus", "there.pdf", status="failed"),
        ],
    )
    outline = await OutlineHandler(registry, store).handle(Outline("demo"))
    assert [f.path for f in outline.failed] == ["there.pdf"]


async def test_sources_say_whether_they_are_linked_or_copied(tmp_path):
    registry, store = FileRegistry(tmp_path / "home"), InMemorySubjectStore()
    subject(registry, tmp_path)
    registry.write_sources(
        "demo",
        [
            Source("corpus", tmp_path / "corpus"),
            Source("slides", registry.copy_path("demo", "slides"), "copied"),
        ],
    )
    (info,) = (await _listed(registry, store)).subjects
    assert [(s.name, s.mode) for s in info.sources] == [("corpus", "linked"), ("slides", "copied")]


async def test_the_list_says_when_a_course_was_created(tmp_path):
    registry, store = FileRegistry(tmp_path / "home"), InMemorySubjectStore()
    subject(registry, tmp_path)
    info = await SetTitleHandler(registry, store, _NoMaps()).handle(SetTitle("demo", "New"))
    assert info.created_at == "t"
    await RemoveSubjectHandler(registry, FakeRag(), FakeJobs()).handle(RemoveSubject("demo"))
    registry.write_manifest(Manifest("demo", None, "later"))
    assert (await _listed(registry, store)).subjects[0].created_at == "later"
