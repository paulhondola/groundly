import asyncio
import logging
import os
import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from groundly_contracts.rag import RagIndexedFile
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import IndexNotBuilt, IndexRefused, RagFailed, RagUnavailable
from groundly_server.modules.subjects import (
    UNREADABLE,
    CourseFiles,
    DeleteIndex,
    IndexChanged,
    IndexIsActive,
    IndexNotFound,
    IndexNotSearchable,
    InvalidSubjectName,
    ListSubjects,
    Manifest,
    Material,
    NothingSearchable,
    Outline,
    RemoveSubject,
    SetTitle,
    Source,
    SubjectBeingIndexed,
    SubjectBusy,
    SubjectNotFound,
    SwitchIndex,
    build_outline,
    coverage,
    unread_cause,
)
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from groundly_server.modules.subjects.application import (
    DeleteIndexHandler,
    ListSubjectsHandler,
    OutlineHandler,
    RemoveSubjectHandler,
    SetTitleHandler,
    SubjectCatalog,
    SwitchIndexHandler,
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
    def __init__(self, fail=None, on_drop_index=None, events=None):
        self.events = [] if events is None else events
        self.dropped = []
        self.dropped_indexes = []
        self.fail = fail
        self._on_drop_index = on_drop_index

    async def drop(self, subject):
        if self.fail is not None:
            raise self.fail
        self.events.append("drop")
        self.dropped.append(subject)

    async def drop_index(self, subject, index):
        if self._on_drop_index is not None:
            await self._on_drop_index(subject, index)
        if self.fail is not None:
            raise self.fail
        self.dropped_indexes.append((subject, index))


class FakeJobs:
    def __init__(self, active=None, events=None):
        self.events = [] if events is None else events
        self._active = active
        self._lock = asyncio.Lock()

    def active(self, subject):
        return self._active

    async def refuse_busy(self, subject, kind):
        pass

    def admission(self, subject):
        return self._lock

    async def end_backups(self, subject, cause):
        self.events.append(cause)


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


async def test_remove_ends_a_backup_before_it_drops_the_index(tmp_path):
    registry, events = FileRegistry(tmp_path / "home"), []
    subject(registry, tmp_path)
    handler = RemoveSubjectHandler(registry, FakeRag(events=events), FakeJobs(events=events))
    await handler.handle(RemoveSubject("demo"))
    assert events == [
        "the backup of demo was stopped so that demo could be removed",
        "drop",
    ]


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


class _RecordingLookup:
    def __init__(self, *, fail=None, on_call=None):
        self.calls: list[tuple[str, str, RagIndexedFile]] = []
        self.fail = fail
        self.on_call = on_call

    async def before_switch(self, subject: str, index: str, file: RagIndexedFile) -> None:
        self.calls.append((subject, index, file))
        if self.on_call is not None:
            await self.on_call(subject, index, file)
        if self.fail is not None:
            raise self.fail


async def _two_index_course(tmp_path, name="demo"):
    home = tmp_path / "home"
    registry = FileRegistry(home)
    subject(registry, tmp_path, name)
    database = SubjectDatabase(home)
    store = SqlSubjectStore(database)
    m_a = replace(material("corpus", "a.pdf"), sha256="a" * 64)
    m_b = replace(material("corpus", "b.pdf"), sha256="b" * 64)
    await store.record_scan(
        name, "default", "Standard", [replace(m_a, status=None), replace(m_b, status=None)], set()
    )
    await store.save(name, "default", [m_a, m_b])
    await store.record_scan(
        name, "by-line", "By line", [replace(m_a, status=None), replace(m_b, status=None)], set()
    )
    await store.save(name, "by-line", [m_a])  # b.pdf is waiting in by-line
    return registry, database, store


async def test_a_switch_asks_rag_also_without_citations(tmp_path):
    registry, _db, store = await _two_index_course(tmp_path)
    lookup = _RecordingLookup()
    info = await SwitchIndexHandler(registry, store, FakeJobs(), lookup).handle(
        SwitchIndex("demo", "by-line")
    )
    assert lookup.calls == [
        ("demo", "by-line", RagIndexedFile(source="corpus", relative_path="a.pdf", sha256="a" * 64))
    ]
    assert (info.name, info.title, info.active, info.searchable, info.waiting, info.failed) == (
        "by-line",
        "By line",
        True,
        1,
        1,
        0,
    )
    assert (await store.course_index("demo")).name == "by-line"


async def test_a_switch_works_beside_an_index_job_and_an_agent_run(tmp_path):
    from tests.server.test_run_lane import make as make_lanes
    from tests.server.test_run_lane import write

    registry, _db, store = await _two_index_course(tmp_path)
    runner, _job_store, index_lane, runs = await make_lanes()
    handle = None
    try:
        # Beside a working agent run.
        await write(runner, "demo")
        handle = await runs.next()
        info = await SwitchIndexHandler(registry, store, runner, _RecordingLookup()).handle(
            SwitchIndex("demo", "by-line")
        )
        assert info.name == "by-line" and info.active

        # Finish the run, then switch beside a running index job of the same course.
        handle.finish()
        handle = None
        await runner.enqueue_index("demo", None, "default")
        assert await index_lane.next() == "demo"
        back = await SwitchIndexHandler(registry, store, runner, _RecordingLookup()).handle(
            SwitchIndex("demo", "default")
        )
        assert back.name == "default" and back.active
    finally:
        if handle is not None:
            handle.finish()
        index_lane.done("demo")
        await runner.shutdown()


async def test_a_switch_is_refused_beside_an_import(tmp_path):
    from tests.server.test_job_runner import ScriptedImporter, blocked, make

    registry, _db, store = await _two_index_course(tmp_path)
    gate = asyncio.Event()

    async def hold(_cancel):
        await gate.wait()
        return False

    runner, _job_store, executor = await make(blocked(gate), importer=ScriptedImporter(hold))
    try:
        # Queued before the lookup -> RAG is never asked.
        await runner.enqueue_index("other", None, "default")
        await executor.next_call()
        imp = await runner.enqueue_import("demo", "/b.zip", True)
        lookup = _RecordingLookup()
        with pytest.raises(SubjectBusy, match=f"job {imp.id}"):
            await SwitchIndexHandler(registry, store, runner, lookup).handle(
                SwitchIndex("demo", "by-line")
            )
        assert lookup.calls == []
        await runner.cancel(imp.id)

        # Queued during the lookup -> check under admission refuses and names the job.
        imp2_id: list[int] = []

        async def queue_import(_subject, _index, _file):
            job = await runner.enqueue_import("demo", "/b.zip", True)
            imp2_id.append(job.id)

        with pytest.raises(SubjectBusy) as exc:
            await SwitchIndexHandler(
                registry, store, runner, _RecordingLookup(on_call=queue_import)
            ).handle(SwitchIndex("demo", "by-line"))
        assert f"job {imp2_id[0]}" in str(exc.value)
        assert (await store.course_index("demo")).name == "default"
    finally:
        gate.set()
        await runner.shutdown()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (IndexNotBuilt("demo"), "build it again with `groundly index demo --index by-line`"),
        (
            IndexRefused("written by a newer Groundly"),
            (
                "written by a newer Groundly. To build it again, run "
                "`groundly indexes delete demo by-line` and then "
                "`groundly index demo --index by-line`"
            ),
        ),
    ],
)
async def test_an_index_rag_cannot_search_is_not_switched_to(tmp_path, error, expected):
    registry, _db, store = await _two_index_course(tmp_path)
    with pytest.raises(IndexNotSearchable) as exc:
        await SwitchIndexHandler(registry, store, FakeJobs(), _RecordingLookup(fail=error)).handle(
            SwitchIndex("demo", "by-line")
        )
    assert expected in str(exc.value)
    assert (await store.course_index("demo")).name == "default"


async def test_a_course_replaced_during_the_lookup_is_not_switched(tmp_path):
    from groundly_server.modules.grounding.adapters import SqlCitationStore, SqlMapStore
    from groundly_server.modules.grounding.application import CitationLookup
    from groundly_server.modules.grounding.domain import Passage, PlannedTopic, shape

    registry, database, store = await _two_index_course(tmp_path)

    # Replaced by an import (new created_at) during the lookup -> IndexChanged.
    async def replace_course(_subject, _index, _file):
        registry.write_manifest(Manifest("demo", None, "later"))

    with pytest.raises(IndexChanged, match="index of demo changed meanwhile"):
        await SwitchIndexHandler(
            registry, store, FakeJobs(), _RecordingLookup(on_call=replace_course)
        ).handle(SwitchIndex("demo", "by-line"))
    assert (await store.course_index("demo")).name == "default"

    # Removed during the lookup, before a later file is looked up -> SubjectNotFound, no recreated dir.
    maps = SqlMapStore(database)
    p1 = Passage("0" * 16, "corpus", "a.pdf", "a" * 64, 1, None, "text a", indexed_at=None)
    p2 = Passage("1" * 16, "corpus", "b.pdf", "b" * 64, 1, None, "text b", indexed_at=None)
    await store.save("demo", "by-line", [replace(material("corpus", "b.pdf"), sha256="b" * 64)])
    await maps.replace("demo", "default", [PlannedTopic(None, "T", "s", (p1, p2), ())], shape([]))

    class RemovingRag:
        def __init__(self) -> None:
            self.calls = 0

        async def find_citations(self, request):
            self.calls += 1
            if self.calls == 2:  # first real file after the probe
                registry.remove("demo")
            return [None] * len(request.citations)

    lookup = CitationLookup(SqlCitationStore(database), RemovingRag())
    with pytest.raises(SubjectNotFound):
        await SwitchIndexHandler(registry, store, FakeJobs(), lookup).handle(
            SwitchIndex("demo", "by-line")
        )
    assert not (tmp_path / "home/subjects/demo").exists()


async def test_an_index_deleted_during_the_lookup_is_not_switched_to(tmp_path):
    registry, _db, store = await _two_index_course(tmp_path)

    async def delete_index(_subject, _index, _file):
        await store.begin_delete("demo", "by-line")
        await store.finish_delete("demo", "by-line")

    with pytest.raises(IndexNotFound):
        await SwitchIndexHandler(
            registry, store, FakeJobs(), _RecordingLookup(on_call=delete_index)
        ).handle(SwitchIndex("demo", "by-line"))
    assert (await store.course_index("demo")).name == "default"


async def test_switching_to_the_active_index_is_checked_too(tmp_path):
    registry, _db, store = await _two_index_course(tmp_path)
    lookup = _RecordingLookup()
    info = await SwitchIndexHandler(registry, store, FakeJobs(), lookup).handle(
        SwitchIndex("demo", "default")
    )
    assert info.name == "default" and info.active and len(lookup.calls) == 1

    # Refused when RAG can't search it, without advice to delete it (it is active).
    with pytest.raises(IndexNotSearchable) as exc:
        await SwitchIndexHandler(
            registry, store, FakeJobs(), _RecordingLookup(fail=IndexRefused("newer schema"))
        ).handle(SwitchIndex("demo", "default"))
    assert "newer schema" in str(exc.value) and "delete" not in str(exc.value)

    # Refused when active index has nothing searchable.
    await store.save(
        "demo",
        "default",
        [
            replace(material("corpus", "a.pdf", status="failed"), sha256="a" * 64),
            replace(material("corpus", "b.pdf", status="failed"), sha256="b" * 64),
        ],
    )
    with pytest.raises(NothingSearchable):
        await SwitchIndexHandler(registry, store, FakeJobs(), _RecordingLookup()).handle(
            SwitchIndex("demo", "default")
        )


async def test_a_switch_keeps_to_the_course_it_was_asked_for(tmp_path):
    registry, _db, store = await _two_index_course(tmp_path, "demo")
    await _two_index_course(tmp_path, "other")
    # Manifest edited to name another course -> own_spelling keeps `demo`.
    (tmp_path / "home/subjects/demo/manifest.json").write_text(
        '{"name": "other", "title": null, "created_at": "t"}'
    )
    info = await SwitchIndexHandler(registry, store, FakeJobs(), _RecordingLookup()).handle(
        SwitchIndex("demo", "by-line")
    )
    assert (info.name, info.active, info.waiting) == ("by-line", True, 1)
    assert (await store.course_index("demo")).name == "by-line"
    assert (await store.course_index("other")).name == "default"


async def test_deleting_an_index_goes_through_three_steps(tmp_path):
    registry, _db, store = await _two_index_course(tmp_path)
    seen_during_drop: list[tuple[list[str], bool]] = []

    async def observe(subject: str, index: str):
        listed = {i.name: files for i, files in await store.indexes(subject)}
        seen_during_drop.append((sorted(listed), any(m.searchable for m in listed[index])))

    rag = FakeRag(on_drop_index=observe)
    left = await DeleteIndexHandler(registry, store, rag, FakeJobs()).handle(
        DeleteIndex("demo", "by-line")
    )
    assert seen_during_drop == [(["by-line", "default"], False)]
    assert rag.dropped_indexes == [("demo", "by-line")]
    assert [i.name for i in left.items] == ["default"]
    assert [i.name for i, _ in await store.indexes("demo")] == ["default"]


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param("rag_failed", id="rag-failed"),
        pytest.param("rag_unavailable", id="rag-unavailable"),
        pytest.param("finish_delete", id="row-step-failed"),
    ],
)
async def test_a_failed_deletion_is_finished_by_repeating_it(tmp_path, monkeypatch, failure):
    registry, _db, store = await _two_index_course(tmp_path)
    rag = FakeRag(
        fail=RagFailed("disk full")
        if failure == "rag_failed"
        else RagUnavailable()
        if failure == "rag_unavailable"
        else None
    )
    if failure == "finish_delete":
        real_finish = store.finish_delete

        async def fail_once(subject: str, index: str):
            raise RuntimeError("db locked")

        monkeypatch.setattr(store, "finish_delete", fail_once)
        with pytest.raises(RuntimeError, match="db locked"):
            await DeleteIndexHandler(registry, store, rag, FakeJobs()).handle(
                DeleteIndex("demo", "by-line")
            )
        monkeypatch.setattr(store, "finish_delete", real_finish)
    else:
        with pytest.raises(RagFailed if failure == "rag_failed" else RagUnavailable):
            await DeleteIndexHandler(registry, store, rag, FakeJobs()).handle(
                DeleteIndex("demo", "by-line")
            )
        rag.fail = None

    # After any failure, the index is still listed with nothing searchable and can't be switched to.
    listed = {i.name: files for i, files in await store.indexes("demo")}
    assert "by-line" in listed and not any(m.searchable for m in listed["by-line"])
    with pytest.raises(NothingSearchable):
        await store.switch("demo", "by-line")

    # Repeating the deletion finishes cleanly.
    left = await DeleteIndexHandler(registry, store, rag, FakeJobs()).handle(
        DeleteIndex("demo", "by-line")
    )
    assert [i.name for i in left.items] == ["default"]


@pytest.mark.parametrize("kind", ["index", "import", "run"])
@pytest.mark.parametrize("state", ["queued", "working"])
async def test_an_index_is_not_deleted_beside_a_job(tmp_path, kind, state):
    from tests.server.test_job_runner import ScriptedImporter, blocked, make
    from tests.server.test_run_lane import make as make_lanes
    from tests.server.test_run_lane import write

    registry, _db, store = await _two_index_course(tmp_path)
    rag = FakeRag()
    if kind == "run":
        from groundly_server.modules.jobs.domain import MAX_WORKING_RUNS

        runner, _job_store, _index_lane, runs = await make_lanes()
        handles = []
        try:
            if state == "queued":
                for i in range(MAX_WORKING_RUNS):
                    await write(runner, f"busy{i}")
                    handles.append(await runs.next())
                job = await write(runner, "demo")
            else:
                job = await write(runner, "demo")
                handles.append(await runs.next())
            with pytest.raises(SubjectBusy, match=f"job {job.id}"):
                await DeleteIndexHandler(registry, store, rag, runner).handle(
                    DeleteIndex("demo", "by-line")
                )
        finally:
            for handle in handles:
                handle.finish()
            await runner.shutdown()
    else:
        gate = asyncio.Event()

        async def hold(_cancel):
            await gate.wait()
            return False

        runner, _job_store, executor = await make(
            blocked(gate), blocked(gate), importer=ScriptedImporter(hold)
        )
        try:
            if state == "queued":
                await runner.enqueue_index("other", None, "default")
                await executor.next_call()
            if kind == "index":
                job = await runner.enqueue_index("demo", None, "default")
                if state == "working":
                    await executor.next_call()
            else:
                job = await runner.enqueue_import("demo", "/b.zip", True)
                if state == "working":
                    await asyncio.sleep(0.05)
            with pytest.raises(SubjectBusy, match=f"job {job.id}"):
                await DeleteIndexHandler(registry, store, rag, runner).handle(
                    DeleteIndex("demo", "by-line")
                )
        finally:
            gate.set()
            await runner.shutdown()

    assert rag.dropped_indexes == []
    assert [i.name for i, _ in await store.indexes("demo")] == ["default", "by-line"]


async def test_the_active_index_is_not_deleted(tmp_path):
    registry, _db, store = await _two_index_course(tmp_path)
    rag = FakeRag()
    with pytest.raises(IndexIsActive, match="Standard is active — switch to another index first"):
        await DeleteIndexHandler(registry, store, rag, FakeJobs()).handle(
            DeleteIndex("demo", "default")
        )
    assert rag.dropped_indexes == []
    assert [i.name for i, _ in await store.indexes("demo")] == ["default", "by-line"]


async def test_a_deletion_keeps_to_the_course_it_was_asked_for(tmp_path):
    registry, _db, store = await _two_index_course(tmp_path, "demo")
    await _two_index_course(tmp_path, "other")
    (tmp_path / "home/subjects/demo/manifest.json").write_text(
        '{"name": "other", "title": null, "created_at": "t"}'
    )
    rag = FakeRag()
    left = await DeleteIndexHandler(registry, store, rag, FakeJobs()).handle(
        DeleteIndex("demo", "by-line")
    )
    assert rag.dropped_indexes == [("demo", "by-line")]
    assert [i.name for i in left.items] == ["default"]
    assert [i.name for i, _ in await store.indexes("other")] == ["default", "by-line"]


async def test_no_job_starts_during_a_deletion(tmp_path):
    from groundly_server.modules.jobs import EnqueueIndex
    from groundly_server.modules.jobs.application import EnqueueIndexHandler

    from tests.server.test_job_runner import _AnyFolder, _Presets, done, make

    registry, _db, store = await _two_index_course(tmp_path)
    entered, release = asyncio.Event(), asyncio.Event()
    queued_at_drop: list[int] = []

    async def hold_drop(_subject: str, _index: str):
        entered.set()
        await release.wait()
        queued_at_drop.append(len(job_store.jobs))

    runner, job_store, _executor = await make(done())
    try:
        rag = FakeRag(on_drop_index=hold_drop)
        catalog = SubjectCatalog(registry, store)
        enqueue = EnqueueIndexHandler(runner, catalog, _AnyFolder(), _Presets())

        delete_task = asyncio.create_task(
            DeleteIndexHandler(registry, store, rag, runner).handle(DeleteIndex("demo", "by-line"))
        )
        await asyncio.wait_for(entered.wait(), 2)
        enqueue_task = asyncio.create_task(enqueue.handle(EnqueueIndex("demo")))
        await asyncio.sleep(0.05)
        assert not enqueue_task.done() and len(job_store.jobs) == 0

        release.set()
        await delete_task
        await enqueue_task
        assert queued_at_drop == [0]
        assert len(job_store.jobs) == 1
        assert [i.name for i, _ in await store.indexes("demo")] == ["default"]
    finally:
        release.set()
        await runner.shutdown()


async def test_a_switch_and_a_deletion_of_one_index_race(tmp_path):
    # Case 1: switch held in its lookup; deletion wins and switch is refused.
    registry, _db, store = await _two_index_course(tmp_path)
    jobs = FakeJobs()
    in_lookup, resume_lookup = asyncio.Event(), asyncio.Event()

    async def hold_lookup(_subject, _index, _file):
        in_lookup.set()
        await resume_lookup.wait()

    switch_task = asyncio.create_task(
        SwitchIndexHandler(registry, store, jobs, _RecordingLookup(on_call=hold_lookup)).handle(
            SwitchIndex("demo", "by-line")
        )
    )
    await asyncio.wait_for(in_lookup.wait(), 2)
    await DeleteIndexHandler(registry, store, FakeRag(), jobs).handle(
        DeleteIndex("demo", "by-line")
    )
    resume_lookup.set()
    with pytest.raises(IndexNotFound):
        await switch_task
    assert [i.name for i, _ in await store.indexes("demo")] == ["default"]

    # Case 2: switch finishes first; deletion is refused with IndexIsActive.
    case2 = tmp_path / "case2"
    case2.mkdir()
    registry2, _db2, store2 = await _two_index_course(case2)
    jobs2 = FakeJobs()
    await SwitchIndexHandler(registry2, store2, jobs2, _RecordingLookup()).handle(
        SwitchIndex("demo", "by-line")
    )
    rag2 = FakeRag()
    with pytest.raises(IndexIsActive, match="By line is active"):
        await DeleteIndexHandler(registry2, store2, rag2, jobs2).handle(
            DeleteIndex("demo", "by-line")
        )
    assert rag2.dropped_indexes == []
    assert (await store2.course_index("demo")).name == "by-line"
