"""Backing up: real course files, map, history and backup folder, the real job lane, and a fake
RAG that records what it is asked."""

import asyncio
import contextlib
import errno
import hashlib
import io
import json
import os
import shutil
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from groundly_contracts.rag import RagTransferExport
from groundly_rag.pins import EMBEDDING_DIM, EMBEDDING_MODEL, HF_REVISION
from groundly_server.container import CoreSubjectFacts, DispatchingBackups
from groundly_server.infra.progress_db import ProgressDatabase
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import RagCrashed, RagFailed, RagUnavailable
from groundly_server.modules.grounding.adapters import SqlBankStore, SqlTransferStore
from groundly_server.modules.grounding.application import BankTransfer
from groundly_server.modules.grounding.domain import PlannedTopic
from groundly_server.modules.jobs.application import JobRunner
from groundly_server.modules.practice import Review, transfer
from groundly_server.modules.practice.adapters import SqlAttemptStore, SqlHistoryStore
from groundly_server.modules.practice.domain import NewAnswer
from groundly_server.modules.practice.transfer import HistoryTransfer
from groundly_server.modules.sharing import (
    MARKER,
    BackUp,
    SourceUnreadable,
    application,
    backup,
    list_digest,
    manifest_bytes,
    read_list,
    read_note,
)
from groundly_server.modules.sharing import adapters as sharing_adapters
from groundly_server.modules.sharing.adapters import FolderBackups
from groundly_server.modules.sharing.backup import BackUpHandler, RunBackupJobHandler
from groundly_server.modules.subjects import Manifest, Material, Source, SourcesFileInvalid
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore, files
from groundly_server.modules.subjects.application import SubjectCatalog
from sqlalchemy import text

from tests.ids import present
from tests.server.fakes import InMemoryJobStore
from tests.server.practice_bank import _checked, passage
from tests.server.present_stores import PresentMaps, PresentQuestions
from tests.server.test_run_lane import FakeIndex, FakeRuns, done, reaches

CREATED = "2027-01-01T00:00:00+00:00"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Rag:
    """Writes passages that follow the files asked for. `during` runs inside an export."""

    def __init__(self) -> None:
        self.asked: list = []
        self.cancelled_operations: list[str] = []
        self.stops = 0
        self.during = None
        self.reply: dict = {}
        self.error: Exception | None = None

    async def export_passages(self, request) -> RagTransferExport:
        self.asked.append(request)
        if self.during is not None:
            await self.during(request)
        if self.error is not None:
            raise self.error
        stale = request.files[:1] if self.reply.get("stale") else []
        cancelled = self.reply.get("cancelled", False)
        if not stale and not cancelled:
            index = Path(request.folder) / "index"
            index.mkdir()
            names = "".join(f"{f.relative_path} {f.sha256}\n" for f in request.files)
            (index / "passages.jsonl").write_bytes(names.encode())
            (index / "vectors.f32").write_bytes(b"\0" * 8)
        return RagTransferExport(
            passages=0 if stale or cancelled else len(request.files),
            cancelled=cancelled,
            stale=stale,
            model=EMBEDDING_MODEL,
            revision=HF_REVISION,
            dimensions=EMBEDDING_DIM,
            representation=request.representation,
            kind="classic-rag",
        )

    async def cancel(self, operation: str) -> None:
        self.cancelled_operations.append(operation)

    async def stop_now(self) -> bool:
        self.stops += 1
        return True


_OF_A_COURSE = ("held", "store", "replace_list", "delete", "open_file")


class Watched:
    """The real backup folder. It records each call, and any made while a course is held. A
    hook of a call's name runs before it."""

    def __init__(self, world: "World") -> None:
        self._real, self._world = FolderBackups(), world
        self.calls: list[tuple] = []
        self.held_during: list[str] = []
        self.hooks: dict = {}

    def __getattr__(self, name: str):
        real = getattr(self._real, name)

        def call(*args):
            self.calls.append((name, *args))
            if self._world.held(args[1] if name in _OF_A_COURSE else None):
                self.held_during.append(name)
            if hook := self.hooks.get(name):
                hook(*args)
            result = real(*args)
            if name == "open_source" and (wrap := self.hooks.get("opened")):
                return wrap(result, *args)
            return result

        return call

    def opened_sources(self) -> list[str]:
        return [c[2] for c in self.calls if c[0] == "open_source"]


class _Scope:
    def __init__(self, handler) -> None:
        self._handler = handler

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args) -> None:
        return None

    async def get(self, _type):
        return self

    async def send(self, command):
        return await self._handler.handle(command)


class Importer:
    def __init__(self) -> None:
        self.release = asyncio.Event()

    async def run(self, *args) -> bool:
        await self.release.wait()
        return False


class World:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp = tmp_path
        self.home = tmp_path / "home"
        self.drive = tmp_path / "backup"
        self.registry = FileRegistry(self.home)
        self.database = SubjectDatabase(self.home)
        self.store = SqlSubjectStore(self.database)
        self.catalog = SubjectCatalog(self.registry, self.store)
        self.progress = ProgressDatabase(self.home)
        self.attempts = SqlAttemptStore(self.progress)
        self.maps = BankTransfer(SqlTransferStore(self.database), SqlBankStore(self.database))
        self.history = HistoryTransfer(SqlHistoryStore(self.progress))
        self.rag = Rag()
        self.folders = Watched(self)
        self.jobs = InMemoryJobStore()
        self.index, self.importer = FakeIndex(), Importer()
        self.runner: JobRunner

    async def start(self) -> "World":
        job = RunBackupJobHandler
        executor = DispatchingBackups(
            lambda: _Scope(
                job(
                    self.catalog,
                    self.maps,
                    self.history,
                    self.rag,
                    self.runner,
                    self.folders,
                )
            )
        )
        self.runner = JobRunner(
            self.jobs,
            self.index,
            self.importer,
            now=lambda: "t",
            runs=FakeRuns(),
            backups=executor,
        )
        await self.runner.start()
        return self

    def held(self, subject: str | None) -> bool:
        """Whether `subject` is held. A call that names no course is checked only where there is
        one course, so no other course's job can be the holder."""
        locks = self.runner._admissions
        if subject is not None:
            return subject in locks and locks[subject].locked()
        return len(locks) == 1 and any(lock.locked() for lock in locks.values())

    async def back_up(self, confirmed: dict | None = None, wait: bool = True):
        handler = BackUpHandler(self.catalog, self.maps, self.history, self.runner, self.folders)
        report = await handler.handle(BackUp(str(self.drive), confirmed or {}))
        if wait:
            for course in report.courses:
                if course.job is not None:
                    await done(self.jobs, course.job.id)
        return report

    async def one(self, confirmed: dict | None = None, wait: bool = True):
        """The only course's answer."""
        (course,) = (await self.back_up(confirmed, wait)).courses
        return course

    async def succeeds(self, confirmed: dict | None = None):
        course = await self.one(confirmed)
        assert course.state == "job", course
        job = await self.jobs.get(course.job.id)
        assert job.state == "succeeded", job.error
        return job

    async def unchanged(self):
        before = self.files()
        asked = len(self.rag.asked)
        course = await self.one()
        assert course.state == "unchanged", course
        assert self.files() == before
        assert len(self.rag.asked) == asked
        return course

    async def failed(self, confirmed: dict | None = None) -> str:
        """The cause of the only course's job or answer."""
        course = await self.one(confirmed)
        if course.state == "failed":
            return course.cause
        assert course.state == "job", course
        job = await self.jobs.get(course.job.id)
        assert job.state == "failed", job
        return job.error

    # Courses

    def source(self, name: str = "apd") -> Path:
        return self.tmp / "sources" / name

    async def course(
        self,
        name: str = "apd",
        files: dict[str, bytes] | None = None,
        status: str | None = "indexed",
        read: bool = True,
    ) -> None:
        files = {"a.pdf": b"%PDF a", "b.pdf": b"%PDF b"} if files is None else files
        self.registry.write_manifest(Manifest(name, "Algorithms", CREATED))
        self.source(name).mkdir(parents=True, exist_ok=True)
        self.registry.write_sources(name, [Source("course", self.source(name))])
        rows = []
        for path, content in files.items():
            self.write(name, path, content)
            rows.append(self.row(path, content, status))
        if read and rows:
            held = [(m.source, m.relative_path, m.sha256) for m in rows]
            await self.store.record_scan(name, "default", "Default", rows, held)
            await self.store.save(name, "default", rows)

    def write(self, name: str, path: str, content: bytes) -> None:
        target = self.source(name) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    def row(self, path: str, content: bytes, status: str | None = "indexed", **over) -> Material:
        fields = {
            "source": "course",
            "relative_path": path,
            "sha256": sha(content),
            "size": len(content),
            "mtime_ns": 1,
            "status": status,
            "available": True,
            "pages": 2 if status == "indexed" else None,
            "chunks": 1 if status == "indexed" else 0,
            "error": None,
            "indexed_at": "t" if status else None,
        }
        return Material(**fields | over)

    async def scanned(self, name: str, *rows: Material) -> None:
        await self.store.save(name, "default", list(rows))

    def sql(self, statement: str, name: str = "apd") -> None:
        with self.database.engine(name).begin() as conn:
            conn.execute(text(statement))

    def reread(self, name: str = "apd") -> None:
        self.sql("UPDATE index_outcomes SET indexed_at = indexed_at || 'x'", name)

    async def add_topic(self, name: str = "apd") -> int:
        maps = PresentMaps(self.database)
        topic = PlannedTopic(
            None, "Big", "Big", (replace(passage("a" * 16, "a.pdf"), sha256=sha(b"%PDF a")),), ()
        )
        await maps.replace(name, "default", [topic], ())
        return (await maps.read(name))[0].id

    async def add_question(self, topic: int, name: str = "apd", stem: str = "q") -> int:
        draft = _checked(
            0, "open", stem, [replace(passage("b" * 16, "a.pdf"), sha256=sha(b"%PDF a"))]
        )
        accepted, _ = await PresentQuestions(self.database).add(name, "default", topic, [draft])
        return accepted[0][1]

    async def add_test(self, token: str = "t1", name: str = "apd") -> None:
        answer = NewAnswer(1, 1, "open", "An answer.", None)
        await self.attempts.add(name, token, None, 1, [answer])

    # The folder

    def files(self) -> dict[str, tuple[bytes, int]]:
        return {
            str(p.relative_to(self.drive)): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in sorted(self.drive.rglob("*"))
            if p.is_file()
        }

    def raw(self, name: str = "apd") -> bytes:
        return (self.drive / name / "bundle.json").read_bytes()

    def listed(self, name: str = "apd"):
        return read_list(self.raw(name))

    def missing(self, name: str = "apd") -> dict[str, str]:
        return {f.relative_path: f.missing for f in self.listed(name).files if f.missing}

    def stored(self, name: str = "apd") -> set[str]:
        folder = self.drive / name / "files"
        return {p.name for p in folder.iterdir()} if folder.is_dir() else set()

    def plant_list(self, raw: bytes, name: str = "apd") -> None:
        (self.drive / name / "bundle.json").write_bytes(raw)

    def another_list(self, name: str = "apd", **over) -> bytes:
        """The list of another copy of the course: other bytes in the folder."""
        over.setdefault("written_at", "2020-01-01T00:00:00+00:00")
        raw = manifest_bytes(replace(self.listed(name), **over))
        self.plant_list(raw, name)
        return raw

    def plant_note(self, digest: str, name: str = "apd") -> None:
        """The note a restore leaves."""
        note = {"lists": [{"digest": digest, "own": False, "kept": None}], "index": None}
        (self.home / "subjects" / name / "backups.json").write_text(json.dumps(note))

    def forget_note(self, name: str = "apd") -> None:
        (self.home / "subjects" / name / "backups.json").unlink()


def no_flush(monkeypatch) -> None:
    """A slow disk made a backup outlast `reaches`' wait. The flushing itself is tested in
    test_backup_folder.py and test_subject_registry.py."""
    for module in (sharing_adapters, files):
        monkeypatch.setattr(module, "_sync", lambda fd: None)


@pytest.fixture
async def world(tmp_path, monkeypatch):
    no_flush(monkeypatch)
    made = await World(tmp_path).start()
    yield made
    await made.runner.shutdown()
    assert made.folders.held_during == [], "the folder was touched while a course was held"


def _yes(world: World, name: str = "apd") -> dict[str, str]:
    return {name: list_digest(world.raw(name))}


# Item 21


async def test_the_folder_holds_only_what_the_format_names(world):
    await world.course(files={"a.pdf": b"%PDF a", "sub/b.pdf": b"%PDF b"})
    await world.add_question(await world.add_topic())
    await world.add_test()
    await world.succeeds()

    names = set(world.files())
    assert MARKER in names
    for name in names - {MARKER, "apd/bundle.json"}:
        folder, kind, digest = name.split("/")
        assert (folder, kind) == ("apd", "files")
        assert sha((world.drive / name).read_bytes()) == digest
    listed = world.listed()
    assert listed.parts == ("materials", "index", "map", "questions", "progress")
    assert (listed.topics, listed.questions, listed.tests) == (1, 1, 1)
    for content, _ in world.files().values():
        assert str(world.home).encode() not in content
        assert str(world.source()).encode() not in content
        assert b'"lists"' not in content and b'"own"' not in content


# Item 22


async def test_a_second_backup_makes_no_job_and_asks_rag_nothing(world):
    await world.course()
    await world.succeeds()
    await world.unchanged()
    assert len(world.jobs.jobs) == 1


async def test_one_test_changes_only_the_list_and_the_history(world):
    await world.course()
    await world.add_test()
    await world.succeeds()
    before = world.files()

    await world.add_test("t2")
    await world.succeeds()

    after = world.files()
    changed = {n for n in before.keys() | after.keys() if before.get(n) != after.get(n)}
    new = changed - {"apd/bundle.json"}
    assert "apd/bundle.json" in changed and len(new) == 1
    assert (world.drive / new.pop()).read_bytes().startswith(b'{"highest_answer"')
    assert len(world.rag.asked) == 1


@pytest.mark.parametrize("change", ["title", "map", "question", "review", "file"])
async def test_each_change_is_in_the_next_backup(world, change):
    await world.course()
    topic = await world.add_topic()
    await world.add_question(topic)
    await world.add_test()
    await world.succeeds()
    old = world.listed()

    if change == "title":
        world.registry.write_manifest(Manifest("apd", "Other", CREATED))
    elif change == "map":
        world.sql("UPDATE topics SET summary = 'another'")
    elif change == "question":
        await world.add_question(topic, stem="more")
    elif change == "review":
        await world.attempts.record("apd", [Review(present(world.home, 1, "apd"), True, "Right.")])
    else:
        world.write("apd", "c.pdf", b"%PDF c")
        await world.scanned("apd", world.row("c.pdf", b"%PDF c"))
    await world.succeeds()

    new = world.listed()
    assert replace(new, written_at=old.written_at) != old
    if change == "title":
        assert new.title == "Other"
    elif change == "file":
        assert sha(b"%PDF c") in world.stored()
    await world.unchanged()


async def test_an_equal_list_is_noted(world):
    await world.course()
    await world.succeeds()
    # A note that knows the list but no index, as after a restore.
    world.forget_note()
    world.plant_note(list_digest(world.raw()))
    before = world.files()

    await world.succeeds()
    assert world.files() == before
    await world.unchanged()


async def test_an_equal_list_of_another_copy_is_noted_after_a_yes(world):
    await world.course()
    await world.succeeds()
    world.another_list()
    world.forget_note()

    assert (await world.one()).state == "other"
    await world.succeeds(_yes(world))
    await world.unchanged()


async def test_an_equal_list_of_another_copy_is_unchanged(world):
    await world.course()
    await world.succeeds()
    world.another_list()

    await world.unchanged()

    (world.drive / "apd" / f".bundle.json.{'0' * 32}.part").write_bytes(b"x")
    assert (await world.one()).state == "other"


class _Fails(io.BytesIO):
    """Gives its first bytes and then fails, after `before`."""

    def __init__(self, before=lambda: None) -> None:
        super().__init__(b"%P")
        self._before, self._given = before, False

    def read(self, size: int = -1) -> bytes:
        if not self._given:
            self._given = True
            return super().read(size)
        self._before()
        raise OSError(5, "I/O error")


def _failing(world: World, path: str, before=lambda: None):
    def opened(stream, root, relative_path):
        if relative_path != path:
            return stream
        stream.close()
        return _Fails(before)

    world.folders.hooks["opened"] = opened


async def test_an_unreadable_file_makes_one_job_until_it_can_be_read(world):
    await world.course()
    _failing(world, "a.pdf")

    job = await world.succeeds()

    assert world.missing() == {"a.pdf": "unreadable"}
    assert world.stored() >= {sha(b"%PDF b")} and sha(b"%PDF a") not in world.stored()
    assert [(i.relative_path, i.status, i.error) for i in world.jobs.outcomes[job.id]] == [
        ("a.pdf", "failed", "unreadable")
    ]
    for _ in range(2):
        course = await world.unchanged()
        assert course.missing == (("course/a.pdf", "unreadable"),)

    del world.folders.hooks["opened"]
    await world.succeeds()
    assert world.missing() == {} and sha(b"%PDF a") in world.stored()
    await world.unchanged()


# Item 24


def _unplug(world: World) -> None:
    world.source().rename(world.source().with_name("away"))


def _remove_file(world: World) -> None:
    (world.source() / "a.pdf").unlink()


def _edit(world: World) -> None:
    (world.source() / "a.pdf").write_bytes(b"%PDF A")


def _pipe(world: World) -> None:
    (world.source() / "a.pdf").unlink()
    os.mkfifo(world.source() / "a.pdf")


def _locked(world: World) -> None:
    def refuse(root, relative_path):
        if relative_path == "a.pdf":
            raise SourceUnreadable("EACCES")

    world.folders.hooks["open_source"] = refuse


def _goes(world: World) -> None:
    _failing(world, "a.pdf", lambda: _unplug(world))


@pytest.mark.parametrize(
    ("break_it", "reason"),
    [
        (_unplug, "unplugged"),
        (_remove_file, "gone"),
        pytest.param(
            _pipe, "gone", marks=pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no pipes")
        ),
        (_edit, "changed"),
        (_locked, "unreadable"),
        (_goes, "unplugged"),
    ],
)
async def test_a_file_that_cannot_be_copied_is_named_with_its_reason(world, break_it, reason):
    await world.course(files={"a.pdf": b"%PDF a"})
    break_it(world)

    job = await world.succeeds()

    assert world.missing() == {"a.pdf": reason}
    assert [(i.relative_path, i.error) for i in world.jobs.outcomes[job.id]] == [("a.pdf", reason)]


async def test_an_earlier_copy_counts(world):
    await world.course()
    await world.succeeds()
    _unplug(world)

    await world.unchanged()
    await world.add_test()
    await world.succeeds()
    assert world.missing() == {}


@pytest.mark.parametrize(("break_it", "reason"), [(_edit, "changed"), (_unplug, "unplugged")])
async def test_a_cut_short_copy_does_not_count(world, break_it, reason):
    await world.course(files={"a.pdf": b"%PDF a"})
    await world.succeeds()
    (world.drive / "apd" / "files" / sha(b"%PDF a")).write_bytes(b"%P")
    break_it(world)

    await world.succeeds()

    assert world.missing() == {"a.pdf": reason}
    await world.unchanged()


@pytest.mark.parametrize("edited", ["a.pdf", "b.pdf"])
async def test_one_of_two_equal_files_is_enough(world, edited):
    await world.course(files={"a.pdf": b"%PDF same", "b.pdf": b"%PDF same"})
    (world.source() / edited).write_bytes(b"%PDF edit")

    job = await world.succeeds()

    assert world.missing() == {} and sha(b"%PDF same") in world.stored()
    assert world.jobs.outcomes.get(job.id) is None
    await world.unchanged()


@pytest.mark.parametrize("cut", [False, True])
async def test_another_copys_marks_are_not_taken(world, cut):
    await world.course()
    await world.succeeds()
    files = world.listed().files
    marked = (replace(files[0], missing="changed"), *files[1:])
    (world.drive / "apd" / "files" / files[0].sha256).unlink()
    world.another_list(files=marked)

    assert (await world.one()).state == "other"
    yes = _yes(world)
    if cut:

        def end(*args):
            raise RuntimeError("cut")

        world.folders.hooks["replace_list"] = end
        assert await world.failed(yes) == "the backup failed (RuntimeError)"
        del world.folders.hooks["replace_list"]
        await world.succeeds()
    else:
        await world.succeeds(yes)

    assert world.missing() == {} and files[0].sha256 in world.stored()


async def test_a_restored_lists_marks_are_not_taken(world):
    await world.course()
    await world.succeeds()
    files = world.listed().files
    marked = (replace(files[0], missing="changed"), *files[1:])
    (world.drive / "apd" / "files" / files[0].sha256).unlink()
    raw = world.another_list(files=marked)
    world.forget_note()
    world.plant_note(list_digest(raw))

    await world.succeeds()

    assert world.missing() == {} and files[0].sha256 in world.stored()


async def test_a_source_that_is_back_is_copied(world):
    await world.course()
    _unplug(world)
    await world.succeeds()
    await world.unchanged()

    world.source().with_name("away").rename(world.source())
    await world.succeeds()

    assert world.missing() == {} and len(world.stored() & {sha(b"%PDF a"), sha(b"%PDF b")}) == 2


async def test_an_edited_file_makes_one_job(world):
    await world.course()
    _edit(world)
    await world.succeeds()
    world.folders.calls.clear()

    await world.unchanged()

    assert "a.pdf" not in [str(p) for p in world.folders.opened_sources()]
    assert not [c for c in world.folders.calls if c[0] == "open_source"]


async def test_a_changed_file_is_not_read_again_by_another_change(world):
    await world.course()
    _edit(world)
    await world.succeeds()
    world.folders.calls.clear()
    await world.add_test()

    await world.succeeds()

    assert world.missing() == {"a.pdf": "changed"}
    assert not [c for c in world.folders.calls if c[0] == "open_source" and c[2] == "a.pdf"]


# Item 25


def _everything_of(world: World) -> set[str]:
    return {sha(content) for content, _ in world.files().values()}


async def test_a_key_file_never_reaches_the_folder(world):
    await world.course(files={"a.pdf": b"%PDF a", "id_rsa": b"indexed key"})
    for path, content, status in (
        ("server.pem", b"waiting key", None),
        ("deploy.key", b"skipped key", "skipped"),
    ):
        world.write("apd", path, content)
        await world.scanned("apd", world.row(path, content, status))

    course = await world.one()

    named = ("course/deploy.key", "course/id_rsa", "course/server.pem")
    assert course.key_files == named and course.skipped == ()
    assert [f.relative_path for f in world.listed().files] == ["a.pdf"]
    assert [f.relative_path for f in world.rag.asked[0].files] == ["a.pdf"]
    secret = {sha(b"indexed key"), sha(b"waiting key"), sha(b"skipped key")}
    assert not _everything_of(world) & secret
    assert (await world.unchanged()).key_files == named

    (world.source() / "id_rsa").unlink()
    await world.scanned("apd", world.row("id_rsa", b"indexed key", available=False))
    assert (await world.unchanged()).key_files == ("course/deploy.key", "course/server.pem")


@pytest.mark.parametrize("reason", ["binary content", None])
async def test_a_skipped_file_is_left_out_and_named(world, reason):
    await world.course()
    world.write("apd", "big.bin", b"binary")
    await world.scanned("apd", world.row("big.bin", b"binary", None))
    await world.succeeds()
    assert sha(b"binary") in world.stored()

    await world.scanned("apd", world.row("big.bin", b"binary", "skipped", error=reason))
    await world.succeeds()

    assert "big.bin" not in [f.relative_path for f in world.listed().files]
    named = (("course/big.bin", reason),)
    for _ in range(2):
        assert (await world.unchanged()).skipped == named

    _unplug(world)
    await world.scanned("apd", world.row("big.bin", b"binary", "skipped", error=reason))
    assert (await world.unchanged()).skipped == named

    await world.scanned("apd", world.row("big.bin", b"binary", "skipped", available=False))
    assert (await world.unchanged()).skipped == ()


# Item 26


@pytest.mark.parametrize("kind", ["index", "import"])
@pytest.mark.parametrize("state", ["queued", "running"])
async def test_a_course_being_read_is_skipped(world, kind, state):
    await world.course()
    if state == "queued":
        await world.runner.enqueue_index("other", None, "default")
        await world.index.next()
    if kind == "index":
        read = await world.runner.enqueue_index("apd", None, "default")
    else:
        read = await world.runner.enqueue_import("apd", "/x.groundly", True)
    if state == "running":
        await reaches(world.jobs, read.id, "running")

    course = await world.one()

    assert course.state == "busy" and course.job is None
    world.index.done("other")
    world.index.done("apd")
    world.importer.release.set()


async def _good_then_change(world: World) -> dict:
    await world.course()
    await world.succeeds()
    world.write("apd", "c.pdf", b"%PDF c")
    await world.scanned("apd", world.row("c.pdf", b"%PDF c"))
    return world.files()


def _in_phase(world: World, phase: str, act) -> None:
    """Runs `act` once, while RAG exports, while files are copied or after the copying."""
    if phase == "export":

        async def during(request):
            act()

        world.rag.during = during
    elif phase == "copying":
        _once(world, "store", act)
    else:
        seen = []

        def after(*args):
            seen.append(1)
            if len(seen) == 3:  # the request's, the job's first and the job's after copying
                act()

        world.folders.hooks["held"] = after


def _once(world: World, call: str, act) -> None:
    def hook(*args):
        del world.folders.hooks[call]
        act()

    world.folders.hooks[call] = hook


def _list_kept(world: World, before: dict) -> None:
    assert world.files()["apd/bundle.json"] == before["apd/bundle.json"]


@pytest.mark.parametrize("phase", ["export", "copying", "after"])
async def test_a_reread_in_each_phase_keeps_the_earlier_backup(world, phase):
    before = await _good_then_change(world)
    _in_phase(world, phase, world.reread)

    cause = await world.failed()

    assert cause == "apd was read again during its backup — its earlier backup stays"
    _list_kept(world, before)


@pytest.mark.parametrize("phase", ["before", "export", "gave way", "copying", "after"])
async def test_an_import_met_in_each_phase_is_named_as_one(world, phase):
    """An import never reads the course again, and it may still fail: the cause says only
    that it is under way."""
    before = await _good_then_change(world)
    loop = asyncio.get_running_loop()

    def enqueue():
        return world.runner.enqueue_import("apd", "/x.groundly", True)

    def from_a_thread():
        asyncio.run_coroutine_threadsafe(enqueue(), loop).result(5)

    if phase in ("export", "gave way"):

        async def during(request):
            await enqueue()

        world.rag.during = during
        world.rag.reply = {"cancelled": phase == "gave way"}
    elif phase == "copying":
        _once(world, "store", from_a_thread)
    else:
        # The folder is read by the request, as the job begins and after its copying.
        seen = []

        def met(*args):
            seen.append(1)
            if len(seen) == (2 if phase == "before" else 3):
                from_a_thread()

        world.folders.hooks["held"] = met

    cause = await world.failed()

    assert cause == "apd is being replaced by an import — its earlier backup stays"
    _list_kept(world, before)
    world.importer.release.set()


@pytest.mark.parametrize(
    ("break_it", "cause"),
    [
        ({"reply": {"stale": True}}, "run `groundly index apd`"),
        (
            {"reply": {"cancelled": True}},
            "the backup of apd gave way to other work on its index — run `groundly backup` again",
        ),
        ({"error": RagFailed("a passage is too long")}, "a passage is too long"),
        ({"error": RagUnavailable("RAG could not start")}, "RAG could not start"),
    ],
    ids=["stale", "cancelled", "failed", "unavailable"],
)
async def test_a_failed_export_names_its_own_cause(world, break_it, cause):
    before = await _good_then_change(world)
    for name, value in break_it.items():
        setattr(world.rag, name, value)

    assert cause in await world.failed()
    _list_kept(world, before)


@pytest.mark.parametrize("reply", [{"stale": True}, {"cancelled": True}])
async def test_what_ends_the_job_names_a_failed_export_better(world, reply):
    await _good_then_change(world)
    world.rag.reply = reply
    _in_phase(world, "export", world.reread)

    assert "was read again during its backup" in await world.failed()


async def test_a_backup_waiting_for_its_course_can_be_ended(world):
    await world.course()
    exporting, release = asyncio.Event(), asyncio.Event()

    async def during(request):
        exporting.set()
        await release.wait()

    world.rag.during = during
    course = await world.one(wait=False)
    await exporting.wait()
    async with world.runner.admission("apd"):
        release.set()
        await asyncio.sleep(0.05)  # the job now waits for the course
        started = time.monotonic()
        await world.runner.end_backups("apd", "ended so that apd could be removed")
        assert time.monotonic() - started < 0.4

    ended = await done(world.jobs, course.job.id)
    assert (ended.state, ended.error) == ("failed", "ended so that apd could be removed")


async def test_a_backup_cancelled_while_it_copies_keeps_the_earlier_one(world):
    before = await _good_then_change(world)
    copying, carry_on = threading.Event(), threading.Event()

    def block(*args):
        copying.set()
        carry_on.wait(5)

    _once(world, "store", block)
    course = await world.one(wait=False)
    assert await asyncio.to_thread(copying.wait, 5)
    await world.runner.cancel(course.job.id)
    carry_on.set()

    assert (await done(world.jobs, course.job.id)).state == "cancelled"
    assert world.files() == before  # the copy that had begun stopped: no file was added


async def test_an_export_cancelled_by_the_student_ends_as_cancelled(world):
    await world.course()
    entered, leave = asyncio.Event(), asyncio.Event()

    async def during(request):
        entered.set()
        await leave.wait()

    world.rag.during = during
    world.rag.reply = {"cancelled": True}
    course = await world.one(wait=False)
    await entered.wait()
    await world.runner.cancel(course.job.id)
    for _ in range(100):
        if world.rag.cancelled_operations:
            break
        await asyncio.sleep(0.02)
    leave.set()

    assert (await done(world.jobs, course.job.id)).state == "cancelled"
    assert world.rag.cancelled_operations[0] == world.rag.asked[0].operation
    assert world.rag.stops == 0


@pytest.mark.parametrize("ended", [False, True])
async def test_a_cancelled_backup_stops_a_frozen_rag(world, monkeypatch, ended):
    monkeypatch.setattr(application, "_CANCELLED_SECONDS", 0.2)
    monkeypatch.setattr(application, "_CANCEL_AGAIN_SECONDS", 0.05)
    await world.course()
    await world.succeeds()
    before = world.files()
    world.reread()
    entered, gone = asyncio.Event(), asyncio.Event()
    staged_at_stop: list[bool] = []

    async def frozen(request):
        entered.set()
        await gone.wait()
        raise RagCrashed("SIGKILL")

    async def stop_now():
        staged_at_stop.append(Path(world.rag.asked[-1].folder).is_dir())
        gone.set()
        return True

    world.rag.during, world.rag.stop_now = frozen, stop_now
    course = await world.one(wait=False)
    await asyncio.wait_for(entered.wait(), 10)
    if ended:
        await world.runner.end_backups("apd", "it was removed")
    else:
        await world.runner.cancel(course.job.id)

    job = await done(world.jobs, course.job.id)
    assert (job.state, job.error) == (
        ("failed", "it was removed") if ended else ("cancelled", None)
    )
    assert staged_at_stop == [True]  # one stop, and the staging goes only after it
    assert not Path(world.rag.asked[-1].folder).exists()
    assert world.files() == before


def _switch(world: World) -> None:
    world.sql("UPDATE indexes SET active = 0")
    world.sql(
        "INSERT INTO indexes (name, title, created_at, active) VALUES ('other', 'Other', 't', 1)"
    )


async def test_a_switch_of_the_index_ends_the_backup(world):
    before = await _good_then_change(world)
    _in_phase(world, "copying", lambda: _switch(world))

    cause = await world.failed()

    assert cause == "the index of apd was switched during its backup — its earlier backup stays"
    _list_kept(world, before)


@pytest.mark.parametrize("phase", ["export", "copying", "after"])
@pytest.mark.parametrize("fate", ["removed", "replaced"])
async def test_a_course_removed_or_replaced_in_each_phase_keeps_the_earlier_backup(
    world, phase, fate
):
    before = await _good_then_change(world)

    def act():
        if fate == "removed":
            shutil.rmtree(world.home / "subjects" / "apd")
        else:
            world.registry.write_manifest(Manifest("apd", "Algorithms", "2027-02-02"))

    _in_phase(world, phase, act)

    cause = await world.failed()

    assert cause == f"apd was {fate} during its backup"
    _list_kept(world, before)
    assert (world.home / "subjects" / "apd").exists() == (fate == "replaced")


async def test_a_question_stored_meanwhile_is_whole_or_absent(world):
    await world.course()
    topic = await world.add_topic()
    await world.add_question(topic)
    await world.succeeds()
    await world.add_test()

    async def adding():
        await world.add_question(topic, stem="late")

    loop = asyncio.get_running_loop()
    _once(world, "store", lambda: asyncio.run_coroutine_threadsafe(adding(), loop).result(5))
    await world.succeeds()

    listed = world.listed()
    entry = next(e for e in listed.entries if e.path == "questions/questions.jsonl")
    lines = (world.drive / "apd" / "files" / entry.sha256).read_bytes().splitlines()
    assert len(lines) - 1 == listed.questions
    await world.succeeds()
    assert world.listed().questions == 2


# Item 28: the table


async def test_a_new_course_of_the_name_asks(world):
    await world.course()
    await world.add_test()
    await world.succeeds()
    old = world.raw()
    shutil.rmtree(world.home / "subjects" / "apd")
    await world.course(files={"new.pdf": b"%PDF new"})

    course = await world.one()

    assert course.state == "other" and course.job is None
    assert (course.other.digest, course.other.tests) == (list_digest(old), 1)
    assert course.other.written_at == world.listed().written_at
    assert world.raw() == old


async def test_a_course_replaced_by_an_import_asks_once(world):
    await world.course()
    await world.succeeds()
    world.forget_note()
    world.registry.write_manifest(Manifest("apd", "Algorithms", "2027-02-02"))
    await world.add_test()

    assert (await world.one()).state == "other"
    await world.succeeds(_yes(world))
    await world.add_test("t2")
    await world.succeeds()


async def test_the_first_backup_after_a_restore_goes_through(world):
    await world.course()
    await world.succeeds()
    world.another_list()
    world.forget_note()
    world.plant_note(list_digest(world.raw()))
    await world.add_test()

    await world.succeeds()


async def test_a_restored_course_asks_after_the_old_computer_wrote(world):
    await world.course()
    await world.succeeds()
    world.forget_note()
    world.plant_note(list_digest(world.raw()))
    world.another_list()
    await world.add_test()

    assert (await world.one()).state == "other"


async def test_the_second_of_two_computers_asks(world):
    await world.course()
    await world.succeeds()
    shutil.copytree(world.home, world.tmp / "second")
    await world.add_test("first")
    await world.succeeds()

    second = await World(world.tmp).start()
    shutil.rmtree(world.home)
    (world.tmp / "second").rename(second.home)
    await second.add_test("second")
    try:
        assert (await second.one()).state == "other"
    finally:
        await second.runner.shutdown()


# Item 28: the rest


async def test_a_removed_or_broken_course_stays_in_the_backup(world):
    await world.course("apd")
    await world.course("os", files={"c.pdf": b"%PDF c"})
    await world.back_up()
    before = world.files()
    shutil.rmtree(world.home / "subjects" / "apd")
    (world.home / "subjects" / "os" / "manifest.json").write_text("{")

    report = await world.back_up()

    assert report.left == ("apd",)
    assert [(c.subject, c.state) for c in report.courses] == [("os", "failed")]
    assert world.files() == before


@pytest.mark.parametrize("equal", [False, True])
@pytest.mark.parametrize("phase", ["before", "waiting", "copying"])
async def test_a_list_that_arrives_after_the_yes_is_kept(world, phase, equal):
    await world.course()
    await world.succeeds()
    world.another_list()
    world.forget_note()
    await world.add_test()
    yes = _yes(world)
    # The list another computer writes: of the same rows when `equal`.
    if equal:
        twin = world.drive
        world.drive = world.tmp / "twin"
        await world.succeeds()
        arrives = manifest_bytes(replace(world.listed(), written_at="2019-01-01T00:00:00+00:00"))
        world.drive = twin
        world.forget_note()
    else:
        arrives = manifest_bytes(replace(world.listed(), written_at="2019-01-01T00:00:00+00:00"))

    def arrive():
        world.plant_list(arrives)

    release = asyncio.Event()
    if phase == "copying":
        _once(world, "store", arrive)
    elif phase == "waiting":
        await _blocked_lane(world, release)
    else:
        real = world.runner.enqueue_backup

        async def then_arrives(*args):
            arrive()
            return await real(*args)

        world.runner.enqueue_backup = then_arrives

    report = await world.back_up(yes, wait=False)
    course = next(c for c in report.courses if c.subject == "apd")
    if phase == "waiting":
        arrive()
        world.rag.during = None
        release.set()

    job = await done(world.jobs, course.job.id)
    assert job.state == "failed"
    assert job.error == (
        "another copy of apd appeared in the folder meanwhile — run `groundly backup` again"
    )
    assert world.raw() == arrives


async def _blocked_lane(world: World, release: asyncio.Event) -> None:
    """A backup of another course holds the lane until `release`."""
    await world.course("aaa", files={"z.pdf": b"%PDF z"})

    async def during(request):
        if request.subject == "aaa":
            await release.wait()

    world.rag.during = during


@pytest.mark.parametrize("yes", [False, True])
async def test_a_cut_after_the_note_asks_nothing(world, yes):
    await world.course()
    await world.succeeds()
    if yes:
        world.another_list()
        world.forget_note()
    await world.add_test()
    confirmed = _yes(world) if yes else {}

    def end(*args):
        raise RuntimeError("cut")

    world.folders.hooks["replace_list"] = end
    await world.failed(confirmed)
    del world.folders.hooks["replace_list"]

    await world.succeeds()
    assert world.listed().tests == 1


async def test_an_unreadable_list_asks_without_counts(world):
    await world.course()
    await world.succeeds()
    world.plant_list(b"not a list")

    course = await world.one()

    assert course.state == "other"
    assert course.other.digest == list_digest(b"not a list")
    assert (course.other.written_at, course.other.questions, course.other.tests) == (
        None,
        None,
        None,
    )


@pytest.mark.parametrize("working", [False, True])
async def test_asking_again_after_a_yes_returns_the_job(world, working):
    await world.course(files={"a.pdf": b"%PDF a", "id_rsa": b"key"})
    await world.succeeds()
    world.registry.write_sources(
        "apd", [Source("course", world.source()), Source("new", world.tmp / "new")]
    )
    await world.scanned("apd", world.row("x.bin", b"x", "skipped", error="binary content"))
    world.another_list()
    world.forget_note()
    await world.add_test()
    yes = _yes(world)
    release, copying, carry_on = asyncio.Event(), threading.Event(), threading.Event()
    if working:

        def block(*args):
            copying.set()
            carry_on.wait(5)

        _once(world, "store", block)
    else:
        await _blocked_lane(world, release)

    first = await world.back_up(yes, wait=False)
    job = next(c for c in first.courses if c.subject == "apd").job
    if working:
        assert await asyncio.to_thread(copying.wait, 5)
    (world.drive / "apd" / "bundle.json").unlink()
    (world.drive / "apd" / "bundle.json").mkdir()  # the list can't be read now
    again = await world.back_up(wait=False)

    course = next(c for c in again.courses if c.subject == "apd")
    assert (course.state, course.job.id) == ("job", job.id)
    assert course.key_files == ("course/id_rsa",)
    assert course.skipped == (("course/x.bin", "binary content"),)
    assert course.unread == ("new",)
    release.set()
    carry_on.set()
    await done(world.jobs, job.id)


async def test_only_a_folder_with_a_list_is_named_as_left(world):
    await world.course("apd")
    await world.course("os", files={"c.pdf": b"%PDF c"})
    await world.back_up()
    shutil.rmtree(world.home / "subjects" / "apd")
    shutil.rmtree(world.home / "subjects" / "os")
    (world.drive / "os" / "bundle.json").write_bytes(b"not a list")
    (world.drive / "photos").mkdir()

    report = await world.back_up()

    assert report.left == ("apd", "os") and report.courses == ()


# Item 29


async def test_a_folder_swapped_for_an_empty_one_is_not_written(world):
    await world.course()
    release = asyncio.Event()
    await _blocked_lane(world, release)
    report = await world.back_up(wait=False)
    job = next(c for c in report.courses if c.subject == "apd").job
    world.drive.rename(world.tmp / "unplugged")
    world.drive.mkdir()
    release.set()

    ended = await done(world.jobs, job.id)

    assert (ended.state, ended.error) == ("failed", "the backup folder can't be reached")
    assert list(world.drive.iterdir()) == []


# The rest


async def test_one_bad_course_stops_no_other(world, monkeypatch):
    await world.course("apd")
    await world.course("broken")
    (world.home / "subjects" / "broken" / "manifest.json").write_text("{")
    await world.course("named", files={"build/x.pdf": b"%PDF x"})
    await world.course("tested")
    await world.add_test(name="tested")
    monkeypatch.setattr(transfer, "MAX_TESTS", 0)

    report = await world.back_up()

    answers = {c.subject: c for c in report.courses}
    assert answers["broken"].state == "failed"
    assert answers["named"].state == "failed" and "build" in answers["named"].cause
    assert answers["named"].cause.startswith("named cannot be backed up")
    assert answers["tested"].state == "failed"
    assert "more than 0 tests" in answers["tested"].cause
    assert (await world.jobs.get(answers["apd"].job.id)).state == "succeeded"


async def test_a_course_never_read_says_so(world):
    await world.course("apd", read=False)
    world.registry.write_manifest(Manifest("empty", None, CREATED))

    report = await world.back_up()

    assert {c.subject: c.cause for c in report.courses} == {
        "apd": "no file of apd has been read yet — run `groundly index apd`, then back up again",
        "empty": "empty holds nothing to back up",
    }


async def test_a_source_never_read_is_named(world):
    await world.course()
    world.registry.write_sources(
        "apd", [Source("course", world.source()), Source("new", world.tmp / "new")]
    )

    assert (await world.one()).unread == ("new",)
    assert (await world.unchanged()).unread == ("new",)


async def test_a_broken_course_leaves_the_sandboxs_folders_strict(world):
    await world.course("apd")
    await world.course("os", files={"c.pdf": b"%PDF c"})
    (world.home / "subjects" / "os" / "sources.toml").write_text("sources = 1")

    report = await world.back_up()

    assert {c.subject: c.state for c in report.courses} == {"apd": "job", "os": "failed"}
    facts = CoreSubjectFacts(type("S", (), {"home": world.home})(), world.catalog, None, None, None)
    with pytest.raises(SourcesFileInvalid):
        facts.closed_paths()


async def test_a_course_with_only_waiting_files_is_backed_up(world):
    await world.course(status=None)

    await world.succeeds()

    listed = world.listed()
    assert "index" not in listed.parts and listed.representation == "default"
    assert {f.sha256 for f in listed.files} <= world.stored()
    assert world.rag.asked == []
    await world.unchanged()


async def test_a_cut_cleanup_is_finished_by_the_next_backup(world):
    await world.course()
    await world.add_test()
    await world.succeeds()
    first = world.stored()
    await world.add_test("t2")
    await world.succeeds()
    second = world.stored()
    orphan = world.drive / "apd" / "files" / ("f" * 64)
    orphan.write_bytes(b"orphan")
    (world.drive / "apd" / "files" / f".{'e' * 64}.{'0' * 32}.part").write_bytes(b"half")
    (world.drive / "apd" / f".bundle.json.{'0' * 32}.part").write_bytes(b"half")

    await world.succeeds()

    assert world.stored() == second and second >= first
    assert not list((world.drive / "apd").glob(".*.part"))
    await world.unchanged()


async def test_a_list_that_arrives_before_the_cleanup_deletes_nothing(world):
    await world.course()
    await world.succeeds()
    (world.drive / "apd" / "files" / ("f" * 64)).write_bytes(b"orphan")
    _once(world, "delete", lambda: world.another_list())

    cause = await world.failed()

    assert cause == (
        "another copy of apd appeared in the folder meanwhile — run `groundly backup` again"
    )
    assert "f" * 64 in world.stored()


async def test_a_backup_cut_before_its_first_list_leaves_nothing_behind(world):
    await world.course()

    def end(*args):
        raise RuntimeError("cut")

    world.folders.hooks["replace_list"] = end
    await world.failed()
    del world.folders.hooks["replace_list"]
    (world.source() / "a.pdf").write_bytes(b"%PDF a2")
    await world.scanned("apd", world.row("a.pdf", b"%PDF a2"))

    await world.succeeds()

    listed = world.listed()
    named = {e.sha256 for e in listed.entries} | {f.sha256 for f in listed.files}
    assert world.stored() == named


async def test_a_name_in_other_case_is_refused(world):
    await world.course()
    with contextlib.suppress(FileExistsError):
        world.drive.mkdir()
    (world.drive / MARKER).write_text('{"format": 1}')
    (world.drive / "APD").mkdir()

    cause = (await world.one()).cause

    assert "'APD'" in cause and "only in case" in cause
    assert list((world.drive / "APD").iterdir()) == []


async def test_a_stored_test_on_a_topic_the_map_never_gave_fails_its_course(world):
    await world.course()
    await world.course("os")
    await world.add_topic()
    await world.add_test()
    await world.back_up()
    # A test that an older Submit stored.
    await world.attempts.add("apd", "t2", 999, 1, [NewAnswer(1, 1, "open", "An answer.", None)])
    before = {k: v for k, v in world.files().items() if k.startswith("apd/")}
    await world.add_test("t1", "os")
    courses = {c.subject: c for c in (await world.back_up()).courses}
    assert courses["apd"].state == "failed"
    assert "test 2 is on a topic the map never had" in courses["apd"].cause
    assert str(world.tmp) not in courses["apd"].cause
    assert courses["os"].state == "job"
    assert (await world.jobs.get(courses["os"].job.id)).state == "succeeded"
    assert {k: v for k, v in world.files().items() if k.startswith("apd/")} == before
    assert await world.history.count("apd") == 2


def test_the_note_keeps_a_hundred_lists():
    note = read_note("not json")
    for n in range(120):
        note = note.noted(f"{n:064}", (f"{n:064}",), True)
    read = read_note(note.text())

    assert not read.owns(f"{19:064}") and read.owns(f"{20:064}") and read.wrote(f"{119:064}")
    assert read.kept(f"{109:064}") is None and read.kept(f"{110:064}") == (f"{110:064}",)
    again = read.noted(f"{50:064}", None, False)
    assert again.wrote(f"{50:064}") and again.lists[-1].digest == f"{50:064}"
    assert not read_note('{"lists": [{"digest": 1}]}').lists


async def test_nothing_outside_is_touched_while_a_course_is_held(world):
    await world.course()
    await world.succeeds()
    _remove_file(world)
    await world.add_test()
    await world.succeeds()
    await world.back_up()

    called = {c[0] for c in world.folders.calls}
    assert called >= {"check", "prepare", "courses", "held", "store", "replace_list", "delete"}
    assert world.folders.held_during == []


async def test_the_backup_folder_may_not_overlap_a_linked_folder(world):
    await world.course()
    world.drive = world.source() / "inside"

    with pytest.raises(ValueError, match="choose a folder outside"):
        await world.back_up()


async def test_the_job_words_a_refusal_as_a_backups(world):
    await world.course()
    release = asyncio.Event()
    await _blocked_lane(world, release)
    report = await world.back_up(wait=False)
    job = next(c for c in report.courses if c.subject == "apd").job
    world.write("apd", "build/x.pdf", b"%PDF x")
    await world.scanned("apd", world.row("build/x.pdf", b"%PDF x"))
    release.set()

    ended = await done(world.jobs, job.id)

    assert ended.error.startswith("apd cannot be backed up: ")
    assert not (world.drive / "apd" / "files").exists()  # refused before anything is copied


async def test_a_title_changed_during_the_export_is_the_one_written(world):
    await _good_then_change(world)
    _in_phase(
        world,
        "export",
        lambda: world.registry.write_manifest(Manifest("apd", "Other", CREATED)),
    )

    await world.succeeds()

    assert world.listed().title == "Other"


async def test_a_yes_to_a_list_that_gives_one_file_two_sizes_goes_through(world):
    await world.course()
    await world.succeeds()
    first, second = world.listed().files
    twice = replace(second, sha256=first.sha256, size=first.size + 1)
    world.another_list(files=(first, twice))
    world.forget_note()

    assert (await world.one()).state == "other"
    await world.succeeds(_yes(world))

    assert [f.size for f in world.listed().files] == [first.size, second.size]


async def test_the_backup_folder_may_not_be_inside_groundlys_home(world):
    await world.course()
    world.drive = world.home / "backup"

    with pytest.raises(ValueError, match="choose a folder outside"):
        await world.back_up()


async def test_no_hash_or_note_is_worked_on_the_event_loop(world, monkeypatch):
    await world.course()
    on_loop: list[str] = []
    loop_thread = threading.get_ident()

    def watch(owner, name):
        real = getattr(owner, name)

        def call(*args, **kwargs):
            if threading.get_ident() == loop_thread:
                on_loop.append(name)
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, call)

    for name in ("list_digest", "manifest_bytes", "read_list", "refuse_unimportable"):
        watch(backup, name)
    watch(backup.hashlib, "sha256")
    watch(world.catalog, "write_backup_note")

    await world.succeeds()
    await world.unchanged()

    assert on_loop == []


# What a cut left, and what goes missing while a job runs


def _leftover(world: World) -> Path:
    """The partial copy a cut leaves of a file."""
    files = world.drive / "apd" / "files"
    left = files / f".{sha(b'%PDF c')}.{'0' * 32}.part"
    left.write_bytes(b"half")
    return left


async def _with_a_new_file(world: World) -> None:
    await world.course()
    await world.succeeds()
    world.write("apd", "c.pdf", b"%PDF c")
    await world.scanned("apd", world.row("c.pdf", b"%PDF c"))


async def test_what_a_cut_left_is_deleted_before_anything_is_copied(world):
    await _with_a_new_file(world)
    left = _leftover(world)

    def full(*args):
        raise OSError(errno.ENOSPC, "no room")

    world.folders.hooks["store"] = full

    assert await world.failed() == "the disk is full"
    assert not left.exists()


async def test_a_list_of_another_copy_keeps_the_temporary_files(world):
    await _with_a_new_file(world)
    left = _leftover(world)
    reads: list[int] = []

    def arrive(*args):
        reads.append(1)
        if len(reads) == 2:  # the job's first look, after the request's
            world.another_list()

    world.folders.hooks["held"] = arrive

    assert "another copy of apd appeared" in await world.failed()
    assert left.exists()


async def test_a_file_gone_before_the_list_is_written_fails_and_keeps_the_earlier_list(world):
    await world.course()
    await world.succeeds()
    before = world.raw()
    await world.add_test()
    reads: list[int] = []

    def gone(*args):
        reads.append(1)
        if len(reads) == 3:  # the job's last look before the list
            (world.drive / "apd" / "files" / sha(b"%PDF a")).unlink()

    world.folders.hooks["held"] = gone

    assert "went missing from the folder" in await world.failed()
    assert world.raw() == before


# What a job keeps, writes again and leaves behind


async def test_an_unreadable_list_deletes_no_stored_file(world):
    await world.course()
    await world.succeeds()
    other = world.drive / "apd" / "files" / ("f" * 64)
    other.write_bytes(b"another copy's")
    world.plant_list(b"not a list")

    await world.succeeds(_yes(world))

    assert other.exists()


async def test_passages_lost_from_the_folder_are_exported_again(world):
    await world.course()
    await world.succeeds()
    passages = next(e.sha256 for e in world.listed().entries if e.path == "index/passages.jsonl")
    (world.drive / "apd" / "files" / passages).unlink()

    await world.succeeds()

    assert len(world.rag.asked) == 2 and passages in world.stored()


async def test_no_backup_leaves_anything_in_staging(world):
    await world.course()
    await world.add_test()
    await world.succeeds()
    await world.unchanged()
    world.rag.error = RagFailed("no")
    world.reread()
    await world.failed()

    assert list((world.home / "transfers").iterdir()) == []
