"""Restoring: one computer backs up, another restores, through the real folder, writers and job
lane, with a fake RAG that records what it is asked."""

import asyncio
import inspect
import json
import os
import shutil
from types import SimpleNamespace

import pytest
from groundly_contracts.rag import (
    RagBuiltFile,
    RagCitationPlace,
    RagIndexedResponse,
    RagTransferBuild,
)
from groundly_server.container import DispatchingImporter
from groundly_server.infra.workers import RagCrashed, RagFailed, RagTimedOut, RagUnavailable
from groundly_server.modules.grounding.adapters import SqlBankStore, SqlCitationStore
from groundly_server.modules.grounding.application import CitationLookup
from groundly_server.modules.grounding.domain import Passage, PlannedTopic, shape
from groundly_server.modules.jobs import RestoreRetryRefused
from groundly_server.modules.jobs.application import RetryJob, RetryJobHandler
from groundly_server.modules.practice import Review
from groundly_server.modules.sharing import (
    BackupFolderRefused,
    GetRestoreInfo,
    NotABackup,
    Restore,
    adapters,
    application,
    list_digest,
    read_note,
)
from groundly_server.modules.sharing.adapters import FolderBundles, ZipBundles
from groundly_server.modules.sharing.application import RunImportJob, RunImportJobHandler
from groundly_server.modules.sharing.backup import GetRestoreInfoHandler, RestoreHandler
from groundly_server.modules.sharing.domain import SPARE_BYTES, Chosen
from groundly_server.modules.subjects import Manifest
from groundly_server.modules.subjects.adapters import files
from sqlalchemy import text

from tests.ids import present
from tests.server.practice_bank import _checked
from tests.server.present_stores import PresentMaps, PresentQuestions
from tests.server.test_backup import World, _Scope, no_flush, sha
from tests.server.test_run_lane import done

FILES = {"a.pdf": b"%PDF a", "sub/b.pdf": b"%PDF b"}
RENAMES = 3  # the most a placing makes


class BuildingRag:
    def __init__(self) -> None:
        self.asked: list = []  # exports
        self.builds: list = []
        self.titles: list = []
        self.stops = 0
        self.error: Exception | None = None

    async def export_passages(self, request):
        from tests.server.test_backup import Rag

        exporter = Rag()
        exporter.asked = self.asked
        return await exporter.export_passages(request)

    async def build_index(self, request) -> RagTransferBuild:
        self.builds.append(request)
        if self.error is not None:
            raise self.error
        return RagTransferBuild(
            title="Default",
            cancelled=False,
            files=[
                RagBuiltFile(source=f.source, relative_path=f.relative_path, chunks=1)
                for f in request.files
            ],
        )

    async def indexed(self, subject, index) -> RagIndexedResponse:
        self.titles.append((subject, index))
        return RagIndexedResponse(title="Default", files=[])

    async def cancel(self, operation: str) -> None:
        pass

    async def stop_now(self) -> bool:
        self.stops += 1
        return True


class Citations:
    def __init__(self) -> None:
        self.checked: list = []

    async def check_import(self, home, subject, index, check, mark_missing=False) -> None:
        self.checked.append((subject, index))


class Machine(World):
    """A computer of its own: home and sources. `drive` is shared with the others."""

    def __init__(self, tmp_path, drive=None) -> None:
        tmp_path.mkdir(exist_ok=True)
        super().__init__(tmp_path)
        self.drive = drive or self.drive
        self.rag, self.citations = BuildingRag(), Citations()
        self.importer = DispatchingImporter(lambda: _Scope(self.import_job()))

    def import_job(self) -> RunImportJobHandler:
        return RunImportJobHandler(
            self.catalog,
            self.maps,
            self.rag,
            self.runner,
            ZipBundles(),
            self.citations,
            self.history,
            FolderBundles(self.folders),
        )

    async def info(self):
        handler = GetRestoreInfoHandler(self.catalog, self.maps, self.history, self.folders)
        return {
            c.subject: c for c in (await handler.handle(GetRestoreInfo(str(self.drive)))).courses
        }

    async def request(self, *chosen: Chosen, folder=None):
        handler = RestoreHandler(self.catalog, self.runner, self.folders)
        report = await handler.handle(Restore(str(folder or self.drive), chosen))
        return {c.subject: c for c in report.courses}

    async def chosen(self, name: str = "apd", replace: bool = False) -> Chosen:
        return Chosen(name, (await self.info())[name].digest, replace)

    async def ended(self, answer):
        assert answer.job is not None, answer
        await done(self.jobs, answer.job.id)
        return await self.jobs.get(answer.job.id)

    async def restore(self, name: str = "apd", replace: bool = False):
        job = await self.ended((await self.request(await self.chosen(name, replace)))[name])
        assert job.state == "succeeded", job.error
        return job

    async def failure(self, name: str = "apd", replace: bool = False) -> str:
        answer = (await self.request(await self.chosen(name, replace)))[name]
        if answer.job is None:
            return answer.cause
        job = await self.ended(answer)
        assert job.state == "failed", job
        return job.error

    async def rows(self, name: str = "apd"):
        course = await self.catalog.course(name)
        return course.index, sorted(
            (m.source, m.relative_path, m.sha256, m.size, m.status, m.pages, m.available)
            for m in course.materials
        )

    def fetch(self, statement: str, name: str = "apd") -> list[tuple]:
        with self.database.engine(name).connect() as conn:
            return sorted(tuple(row) for row in conn.execute(text(statement)))

    async def dumped(self, name: str = "apd") -> dict:
        folder = self.catalog.transfer("backup")
        counts = await self.maps.dump(name, folder, ("map", "questions"))
        await self.history.dump(name, folder, counts.highest_topic)
        found = {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*.jsonl")}
        shutil.rmtree(folder)
        # A handle names a passage of this computer's index, not of the old one's.
        for path, raw in found.items():
            if path.endswith("evidence.jsonl"):
                rows = [json.loads(line) for line in raw.splitlines()]
                found[path] = [{k: v for k, v in r.items() if k != "handle"} for r in rows]
            elif path.startswith(("map/", "questions/")):
                rows = [json.loads(line) for line in raw.splitlines()]
                found[path] = [
                    r | ({"evidence": len(r["evidence"])} if "evidence" in r else {}) for r in rows
                ]
        return found

    def copy(self, name: str = "apd"):
        return self.home / "subjects" / name / "materials" / "course"

    def data(self, name: str = "apd"):
        return self.drive / name / "files"


@pytest.fixture
async def machines(tmp_path, monkeypatch):
    no_flush(monkeypatch)
    made: list[Machine] = []

    async def make(name: str, drive=None) -> Machine:
        machine = Machine(tmp_path / name, drive)
        made.append(await machine.start())
        return machine

    yield make
    for machine in made:
        await machine.runner.shutdown()
        assert machine.folders.held_during == [], "the folder was touched while a course was held"


@pytest.fixture
async def pair(machines):
    """The old computer, which has backed up nothing yet, and the new one."""
    old = await machines("old")
    return old, await machines("new", old.drive)


TOPIC_TEXT = f"text of {'a' * 16}"
QUESTION_TEXT = f"text of {'b' * 16}"
MARKS = "SELECT sha256, page FROM evidence_confirmations"


class Search:
    """The lookup's RAG: finds each text on its own page, except those it lacks."""

    def __init__(self, lacks) -> None:
        self.lacks, self.page, self.error = set(lacks), None, None
        self.asked: list[str] = []

    async def find_citations(self, request):
        self.asked += [c.text for c in request.citations]
        if self.error is not None:
            raise self.error
        return [
            None
            if c.text in self.lacks
            else RagCitationPlace(page=self.page or c.page, passage=None)
            for c in request.citations
        ]


def _looking(machine: Machine, *lacks: str) -> Search:
    """The real citation lookup over the machine's own store."""
    search = Search(lacks)
    machine.citations = CitationLookup(SqlCitationStore(machine.database), search)
    return search


async def _changed(machine: Machine) -> tuple[bool, bool]:
    """Whether the topic's source and the question's read as changed."""
    _, topics = await SqlBankStore(machine.database).overview("apd")
    (question,) = topics[0].questions
    return topics[0].source_changed, question.source_changed


async def _full(old: Machine, name: str = "apd") -> None:
    await old.course(name, files=FILES)
    topic = await old.add_topic(name)
    await old.add_question(topic, name)
    await old.add_test(name=name)


# What comes back


async def test_a_restored_course_has_the_same_rows(pair):
    old, new = pair
    await _full(old)
    await old.succeeds()

    info = (await new.info())["apd"]
    assert (info.files, info.questions, info.tests, info.missing) == (2, 1, 1, ())
    assert info.size == sum(map(len, FILES.values())) and not info.exists
    await new.restore()

    assert await new.rows() == await old.rows()
    assert await new.dumped() == await old.dumped()
    assert {p: (new.copy() / p).read_bytes() for p in FILES} == FILES
    assert new.registry.manifest("apd").title == "Algorithms"
    assert new.registry.manifest("apd").created_at != old.registry.manifest("apd").created_at
    assert new.citations.checked == [("apd", "default")]


async def test_waiting_and_failed_files_come_back_waiting(pair):
    old, new = pair
    await old.course(files=FILES)
    for path, status in (("w.pdf", None), ("f.pdf", "failed")):
        old.write("apd", path, b"%PDF " + path.encode())
        await old.scanned("apd", old.row(path, b"%PDF " + path.encode(), status))
    await old.succeeds()

    await new.restore()

    rows = {r[1]: (r[4], r[5]) for r in (await new.rows())[1]}
    assert rows["w.pdf"] == rows["f.pdf"] == (None, None)
    assert rows["a.pdf"] == ("indexed", 2)
    assert [f.relative_path for f in new.rag.builds[0].files] == ["a.pdf", "sub/b.pdf"]
    assert (new.copy() / "w.pdf").read_bytes() == b"%PDF w.pdf"


async def test_a_course_with_only_waiting_files_is_restored(pair):
    old, new = pair
    await old.course(files={"a.pdf": b"%PDF a"}, status=None)
    await old.succeeds()

    await new.restore()

    assert new.rag.builds == [] and new.rag.titles == [("apd", "default")]
    index, rows = await new.rows()
    assert index == "default" and [r[4] for r in rows] == [None]


async def test_a_missing_file_keeps_its_passages(pair):
    old, new = pair
    await old.course(files={"a.pdf": b"%PDF a"})
    (old.source() / "a.pdf").unlink()
    await old.succeeds()
    assert (await new.info())["apd"].missing == (("course/a.pdf", "gone"),)

    await new.restore()

    (build,) = new.rag.builds
    assert [f.relative_path for f in build.files] == ["a.pdf"]
    (material,) = (await new.catalog.course("apd")).materials
    assert material.mtime_ns == 0 and material.status == "indexed"
    assert new.copy().is_dir() and list(new.copy().iterdir()) == []


# Refusals


async def test_a_course_already_here_is_skipped(pair):
    old, new = pair
    await _full(old)
    await old.succeeds()
    await new.course(files={"mine.pdf": b"%PDF mine"})
    await new.add_test("m1")
    before = await new.rows()

    info = (await new.info())["apd"]
    assert (info.exists, info.existing_questions, info.existing_tests) == (True, 0, 1)
    cause = await new.failure()

    assert cause == (
        "apd is already here — run `groundly restore <folder> apd --replace`, which asks first"
    )
    assert await new.rows() == before and new.rag.builds == []

    await new.restore(replace=True)
    assert await new.rows() == await old.rows()


async def test_one_failed_restore_stops_no_other(pair):
    old, new = pair
    await old.course("apd", files=FILES)
    await old.course("os", files=FILES)
    await old.back_up()
    (old.drive / "apd" / "bundle.json").write_bytes(b"{")

    info = await new.info()
    assert info["apd"].cause and info["os"].cause is None
    answers = await new.request(Chosen("apd", "0" * 64, False), await new.chosen("os"))

    assert answers["apd"].job is None and answers["apd"].cause
    assert (await new.ended(answers["os"])).state == "succeeded"


@pytest.mark.parametrize("count", [1, 3])
@pytest.mark.parametrize("damage", ["absent", "cut short", "changed"])
async def test_missing_and_damaged_files_are_counted(pair, damage, count):
    old, new = pair
    files = {f"{n}.pdf": f"%PDF {n}".encode() for n in range(3)}
    await old.course(files=files)
    await old.succeeds()
    for content in list(files.values())[:count]:
        stored = old.data() / sha(content)
        if damage == "absent":
            stored.unlink()
        elif damage == "cut short":
            stored.write_bytes(content[:-1])
        else:
            stored.write_bytes(content[::-1])

    cause = await new.failure()

    if damage != "changed":  # a wrong size is seen before anything is read
        damaged = {sha(content) for content in list(files.values())[:count]}
        assert not damaged & {c[3] for c in new.folders.calls if c[0] == "open_file"}
    said = "1 file of this backup is" if count == 1 else "3 files of this backup are"
    assert (
        cause == f"{said} missing or incomplete — wait until the drive has synced, then try again"
    )
    assert new.registry.manifest("apd") is None and new.rag.builds == []
    assert not list((new.home / "transfers").glob("import-*"))


async def test_files_damaged_in_different_ways_are_counted_together(pair):
    old, new = pair
    files = {f"{n}.pdf": f"%PDF {n}".encode() for n in range(3)}
    await old.course(files=files)
    await old.succeeds()
    first, second, third = files.values()
    (old.data() / sha(first)).unlink()
    (old.data() / sha(second)).write_bytes(second[:-1])
    (old.data() / sha(third)).write_bytes(third[::-1])

    assert (await new.failure()).startswith("3 files")


async def test_a_history_of_another_length_is_refused(pair):
    old, new = pair
    await _full(old)
    await old.succeeds()
    old.another_list(tests=2)

    assert await new.failure() == "bundle.json says 2 tests; the bundle holds 1"
    assert new.registry.manifest("apd") is None


async def test_a_backup_that_changed_since_it_was_shown_is_refused(pair):
    old, new = pair
    await old.course(files=FILES)
    await old.succeeds()
    shown = await new.chosen()
    old.another_list()
    said = "the backup of apd changed since it was shown — run `groundly restore` again"

    assert (await new.request(shown))["apd"].cause == said

    shown = await new.chosen()
    raw = old.raw()
    async with new.runner.admission("apd"):
        answer = asyncio.create_task(new.request(shown))
        await asyncio.sleep(0.2)
        assert not answer.done()
        old.plant_list(raw.replace(b"2020-01-01", b"2021-01-01"))
    job = (await answer)["apd"].job
    new.folders.held_during.clear()  # held by this test, not by the request
    assert job is not None
    await done(new.jobs, job.id)
    ended = await new.jobs.get(job.id)
    assert (ended.state, ended.error) == ("failed", said)


async def test_restore_refuses_a_zip(machines, tmp_path):
    new = await machines("new")
    zipped = tmp_path / "backup.zip"
    zipped.write_bytes(b"PK")

    for given in (zipped, tmp_path / "plain"):
        new.drive = given
        if given != zipped:
            given.mkdir()
        with pytest.raises(NotABackup) as refused:
            await new.info()
        if given == zipped:
            assert str(refused.value) == (
                "unzip it first — if the drive gave you several, unzip them all into one folder"
            )
        else:
            assert str(refused.value) == f"{given} is not a Groundly backup"

    new.drive = "relative"
    with pytest.raises(BackupFolderRefused):
        await new.info()


async def test_a_folder_without_a_list(pair):
    old, new = pair
    await old.course(files=FILES)
    await old.succeeds()
    (old.drive / "plain").mkdir()
    (old.drive / "cut" / "files").mkdir(parents=True)
    (old.drive / "cut" / "files" / sha(b"x")).write_bytes(b"x")
    (old.drive / "temp" / "files").mkdir(parents=True)
    (old.drive / "temp" / "files" / f".{sha(b'x')}.{'0' * 32}.part").write_bytes(b"x")
    (old.drive / "linked").symlink_to(old.drive / "apd")
    shutil.copytree(old.drive / "apd", old.drive / "renamed")

    info = await new.info()

    assert set(info) == {"apd", "cut", "linked", "renamed"}
    assert info["cut"].cause == "its backup never finished"
    assert info["linked"].cause.startswith("linked in the backup folder is a link")
    assert "names another course" in info["renamed"].cause


# History, retries, names


async def test_a_retried_restore_never_replaces(pair):
    old, new = pair
    await old.course(files=FILES)
    await old.succeeds()
    new.rag.error = RagFailed("no")
    await new.course(files={"mine.pdf": b"%PDF mine"})
    replacing = await new.ended((await new.request(await new.chosen(replace=True)))["apd"])
    assert replacing.state == "failed"

    retry = RetryJobHandler(new.runner, new.jobs, new.catalog)
    for _ in range(2):  # the course is here, then gone
        with pytest.raises(RestoreRetryRefused) as refused:
            await retry.handle(RetryJob(replacing.id))
        assert str(refused.value) == (
            f"job {replacing.id} would have to replace apd — run `groundly restore <folder> apd "
            "--replace`, which asks first"
        )
        shutil.rmtree(new.home / "subjects" / "apd", ignore_errors=True)

    plain = await new.ended((await new.request(await new.chosen()))["apd"])
    assert plain.state == "failed"
    new.rag.error = None
    retried = await retry.handle(RetryJob(plain.id))
    await done(new.jobs, retried.id)
    assert (await new.jobs.get(retried.id)).state == "succeeded"

    with pytest.raises(RestoreRetryRefused, match="would have to replace apd"):
        await retry.handle(RetryJob(plain.id))


@pytest.mark.parametrize("here", ["apd", "APD"])
async def test_no_cause_of_a_restore_names_as(pair, here):
    old, new = pair
    await old.course(files=FILES)
    await old.succeeds()
    new.rag.error = RagFailed("no")
    plain = await new.ended((await new.request(await new.chosen()))["apd"])
    new.rag.error = None
    said = (
        "apd is already here — run `groundly restore <folder> apd --replace`, which asks first"
        if here == "apd"
        else "APD is already here and differs from apd only in case, so apd can't be restored "
        "beside it"
    )

    # Made once the job has begun, then before the request.
    new.folders.hooks["open_file"] = lambda *_: new.registry.write_manifest(
        Manifest(here, "Mine", "2027-01-01T00:00:00+00:00")
    )
    assert (await new.failure()) == said
    del new.folders.hooks["open_file"]

    # A list shown before the course was here: `restore/info` would now give the cause itself.
    shown = Chosen("apd", list_digest(old.raw()), False)
    assert (await new.request(shown))["apd"].cause == said

    with pytest.raises(Exception) as refused:
        await RetryJobHandler(new.runner, new.jobs, new.catalog).handle(RetryJob(plain.id))
    assert "--as" not in str(refused.value)
    assert str(refused.value) == (
        f"job {plain.id} would have to replace apd — run `groundly restore <folder> apd "
        "--replace`, which asks first"
        if here == "apd"
        else said
    )


@pytest.mark.parametrize("damaged", ['"other"', "7"])
async def test_a_damaged_local_name_still_shows_what_replacing_deletes(pair, damaged):
    old, new = pair
    await old.course(files=FILES)
    await old.succeeds()
    await new.course(files={"mine.pdf": b"%PDF mine"})
    await new.add_test("m1")
    manifest = new.home / "subjects" / "apd" / "manifest.json"
    manifest.write_text(manifest.read_text().replace('"apd"', damaged))

    info = (await new.info())["apd"]

    assert (info.exists, info.existing_tests) == (True, 1)


async def test_free_space_counts_every_path_of_a_file(pair, monkeypatch):
    old, new = pair
    content = b"%PDF " + b"x" * 1000
    await old.course(files={f"{n}.pdf": content for n in range(3)})
    await old.succeeds()
    data = sum(e.size for e in old.listed().entries)
    # Room for the stored files once each, not for the three that are written.
    free = SPARE_BYTES + data + 2 * len(content)
    monkeypatch.setattr(adapters.shutil, "disk_usage", lambda _: SimpleNamespace(free=free))

    assert await new.failure() == "there is not enough free space for what the backup holds"


async def test_a_restored_course_notes_its_list(pair):
    old, new = pair
    await _full(old)
    await old.succeeds()
    digest = list_digest(old.raw())

    await new.restore()

    note = read_note(new.registry.backup_note("apd"))
    assert [(i.digest, i.own, i.kept) for i in note.lists] == [(digest, False, None)]
    course = await new.one()
    assert course.state == "job", course
    assert (await new.jobs.get(course.job.id)).state == "succeeded"


async def test_a_restored_course_is_unchanged_after_one_backup(pair):
    old, new = pair
    await old.course(files=FILES)
    await old.succeeds()
    await new.restore()

    await new.succeeds()
    asked, jobs = len(new.rag.asked), len(new.jobs.jobs)
    assert (await new.one()).state == "unchanged"
    assert (len(new.rag.asked), len(new.jobs.jobs)) == (asked, jobs)


async def test_a_restored_history_goes_on(pair):
    """The highest ids ever given come back, and a waiting answer can be reviewed."""
    old, new = pair
    await _full(old)
    await old.add_test("t2")
    old.sql("UPDATE sqlite_sequence SET seq = seq + 5 WHERE name IN ('topics', 'questions')")
    await old.succeeds()

    await new.restore()

    query = "SELECT name, seq FROM sqlite_sequence WHERE name IN ('topics', 'questions')"
    assert new.fetch(query) == old.fetch(query)
    await new.attempts.record("apd", [Review(present(new.home, 1, "apd"), True, "Right.")])
    await new.add_test("t3")
    header = json.loads((await new.dumped())["progress/tests.jsonl"].splitlines()[0])
    assert header == {"highest_attempt": 3, "highest_answer": 3}


class _Cut(BaseException):
    """The process ends here: nothing after it runs."""


def _steps(new: Machine):
    """Every step of the job, up to and after the renames, as a name and how to wrap it."""
    return {
        "extract": (FolderBundles, "extract"),
        "stage": (type(new.catalog), "stage"),
        "map": (type(new.maps), "load"),
        "history": (type(new.history), "load"),
        "build": (BuildingRag, "build_index"),
        "rows": (type(new.catalog), "stage_materials"),
        "citations": (Citations, "check_import"),
        "place": (files.FileRegistry, "place"),
        "rename": (files.os, "rename"),
    }


@pytest.mark.parametrize("after", [False, True], ids=["before", "after"])
@pytest.mark.parametrize("replacing", [False, True], ids=["new", "replacing"])
@pytest.mark.parametrize(
    "step",
    ["extract", "stage", "map", "history", "build", "rows", "citations", "place"]
    + [f"rename{n}" for n in range(1, RENAMES + 1)],
)
async def test_a_restore_cut_anywhere_leaves_a_whole_course(
    machines, monkeypatch, step, after, replacing
):
    old = await machines("old")
    new = await machines("new", old.drive)
    await _full(old)
    await old.succeeds()
    restored = (await old.rows(), await old.dumped())
    mine = None
    if replacing:
        await new.course(files={"mine.pdf": b"%PDF mine"})
        await new.add_test("m1")
        mine = (await new.rows(), await new.dumped())
    nth = int(step.removeprefix("rename")) if step.startswith("rename") else 1
    if step.startswith("rename") and not replacing and nth > 1:
        pytest.skip("a new course is placed by one rename")
    owner, name = _steps(new)["rename" if step.startswith("rename") else step]
    real = getattr(owner, name)
    calls: list[int] = []
    cut: list[str] = []

    def reached() -> bool:
        calls.append(1)
        return len(calls) == nth

    def end():
        cut.append(step)
        raise _Cut

    if inspect.iscoroutinefunction(real):

        async def wrapped(*args, **kwargs):
            here = reached()
            if here and not after:
                end()
            result = await real(*args, **kwargs)
            if here:
                end()
            return result

    else:

        def wrapped(*args, **kwargs):
            here = reached()
            if here and not after:
                end()
            result = real(*args, **kwargs)
            if here:
                end()
            return result

    digest = (await new.info())["apd"].digest
    with monkeypatch.context() as patch:
        patch.setattr(owner, name, wrapped)
        patch.setattr(application, "_remove", lambda folder: None)  # a cut runs no cleanup
        command = RunImportJob(
            "apd",
            str(new.drive / "apd"),
            replacing,
            None,
            asyncio.Event(),
            lambda *a: None,
            digest,
        )
        with pytest.raises(_Cut):
            await new.import_job().handle(command)
    assert cut == [step]

    # The next start, as a process of its own.
    new = await machines("new", old.drive)
    new.registry.recover()

    if new.registry.manifest("apd") is None:
        assert not replacing, "the course that was here is gone"
        await new.restore()
    found = (await new.rows(), await new.dumped())
    assert found == restored or found == mine
    assert not list((new.home / "transfers").glob("import-*"))


# A citation whose text the backup's index doesn't hold


async def test_a_citation_the_index_lacks_comes_back_changed(pair):
    old, new = pair
    await _full(old)
    await old.succeeds()
    _looking(new, TOPIC_TEXT)

    await new.restore()

    assert await _changed(new) == (True, False)
    assert new.fetch(MARKS) == [("", None)]


async def test_a_real_confirmation_the_index_lacks_comes_back_changed(pair):
    old, new = pair
    await _full(old)
    old.sql(f"UPDATE evidence SET sha256 = '{'0' * 64}' WHERE text = '{TOPIC_TEXT}'")
    old.sql(
        "INSERT INTO evidence_confirmations (evidence_id, sha256, page) "
        f"SELECT id, '{sha(b'%PDF a')}', 1 FROM evidence WHERE text = '{TOPIC_TEXT}'"
    )
    await old.succeeds()
    _looking(new, TOPIC_TEXT)

    await new.restore()

    assert await _changed(new) == (True, False)
    assert new.fetch(MARKS) == [("", None)]


async def test_a_restored_course_with_a_changed_citation_is_backed_up_and_restored(machines):
    old = await machines("old")
    new = await machines("new", old.drive)
    third = await machines("third", old.drive)
    await _full(old)
    await old.succeeds()
    _looking(new, TOPIC_TEXT)
    await new.restore()

    await new.succeeds()
    _looking(third, TOPIC_TEXT)
    await third.restore()

    assert await _changed(third) == (True, False)
    assert third.fetch(MARKS) == [("", None)]


@pytest.mark.parametrize("revision", ["same", "another"])
async def test_a_later_run_that_finds_the_text_makes_it_current(pair, revision):
    old, new = pair
    await _full(old)
    await old.succeeds()
    search = _looking(new, TOPIC_TEXT)
    await new.restore()
    if revision == "another":
        for table in ("materials", "index_outcomes"):
            new.sql(f"UPDATE {table} SET sha256 = '{'1' * 64}'")

    search.lacks.clear()
    await new.citations.revalidate("apd", "default")

    assert (await _changed(new))[0] is False
    assert new.fetch(MARKS) == ([] if revision == "same" else [("1" * 64, 1), ("1" * 64, 1)])


async def test_a_text_found_on_another_page_of_the_same_revision_stays_changed(pair):
    old, new = pair
    await _full(old)
    await old.succeeds()
    search = _looking(new, TOPIC_TEXT)
    await new.restore()

    search.lacks, search.page = set(), 2
    await new.citations.revalidate("apd", "default")

    assert (await _changed(new))[0] is True
    assert new.fetch(MARKS) == [("", None)]


@pytest.mark.parametrize("error", [RagUnavailable, RagFailed, RagTimedOut])
async def test_a_restore_without_rag_fails_and_marks_nothing(pair, monkeypatch, error):
    old, new = pair
    await _full(old)
    await old.succeeds()
    _looking(new).error = error("the RAG service can't be reached")
    stored: list = []

    async def store(self, *answers):
        stored.append(answers)

    monkeypatch.setattr(SqlCitationStore, "store", store)

    assert "can't be reached" in await new.failure()
    assert stored == [] and new.rag.stops == 0
    assert new.registry.manifest("apd") is None


@pytest.mark.parametrize("request_", ["title", "lookup"])
@pytest.mark.parametrize("end", ["frozen", "timed out"])
async def test_a_cancelled_restore_stops_a_rag_that_does_not_answer(
    pair, monkeypatch, request_, end
):
    monkeypatch.setattr(application, "_CANCELLED_SECONDS", 0.2 if end == "frozen" else 30)
    old, new = pair
    if request_ == "title":
        await old.course(files={"a.pdf": b"%PDF a"}, status=None)
    else:
        await _full(old)
    await old.succeeds()
    asked, gone = asyncio.Event(), asyncio.Event()
    staged_at_stop: list[int] = []

    def staging() -> list:
        return list((new.home / "transfers").glob("import*"))

    async def no_answer(*args):
        asked.set()
        await gone.wait()
        raise RagCrashed("SIGKILL") if end == "frozen" else RagTimedOut("no answer within 60 s")

    async def stop_now():
        staged_at_stop.append(len(staging()))
        gone.set()
        return True

    new.rag.stop_now = stop_now
    if request_ == "title":
        new.rag.indexed = no_answer
    else:
        _looking(new).find_citations = no_answer
    answer = (await new.request(await new.chosen()))["apd"]
    await asyncio.wait_for(asked.wait(), 10)
    await new.runner.cancel(answer.job.id)
    if end == "timed out":
        gone.set()

    job = await new.ended(answer)
    assert (job.state, job.error) == ("cancelled", None)
    assert staged_at_stop == [1] and staging() == []  # one stop, and only then the staging goes
    assert new.registry.manifest("apd") is None


async def test_a_restore_cancelled_before_it_asks_for_the_title_asks_nothing(pair, monkeypatch):
    old, new = pair
    await old.course(files={"a.pdf": b"%PDF a"}, status=None)
    await old.succeeds()
    load = new.history.load

    async def cancelled_meanwhile(*args, **limits):
        (job,) = new.jobs.jobs.values()
        await new.runner.cancel(job.id)
        return await load(*args, **limits)

    monkeypatch.setattr(new.history, "load", cancelled_meanwhile)
    job = await new.ended((await new.request(await new.chosen()))["apd"])

    assert job.state == "cancelled" and new.rag.titles == []


# What the list of a backup's courses says


@pytest.mark.parametrize("database", ["progress.db", "subject.db"])
async def test_a_damaged_course_here_can_still_be_replaced(machines, database):
    old = await machines("old")
    await _full(old)
    await old.succeeds()
    new = await machines("new", old.drive)
    new.registry.write_manifest(Manifest("apd", "Mine", "2027-01-01T00:00:00+00:00"))
    (new.home / "subjects" / "apd" / database).write_bytes(b"not a database, not at all" * 100)

    info = (await new.info())["apd"]

    assert (info.cause, info.exists, info.digest) == (None, True, list_digest(old.raw()))
    questions, tests = info.existing_questions, info.existing_tests
    assert (questions, tests) == ((0, None) if database == "progress.db" else (None, 0))
    await new.restore(replace=True)
    assert (await new.info())["apd"].existing_questions == 1


async def test_a_course_here_in_another_spelling_is_the_cause(pair):
    old, new = pair
    await old.course(files=FILES)
    await old.succeeds()
    await new.course("APD", files={"mine.pdf": b"%PDF mine"})

    info = (await new.info())["apd"]

    assert info.cause == (
        "APD is already here and differs from apd only in case, so apd can't be restored beside it"
    )


async def test_a_drives_own_folder_is_not_listed_as_a_course(pair):
    old, new = pair
    await old.course(files=FILES)
    await old.succeeds()
    (old.drive / "@eaDir").mkdir()
    (old.drive / "@eaDir" / "thumbnail").write_bytes(b"x")

    assert list(await new.info()) == ["apd"]


# A gate that accepts a passage a restore marked


def _stored_passage(machine: Machine, content: str) -> Passage:
    """The restored citation of `content`, as the index hands it to a gate."""
    (row,) = machine.fetch(
        "SELECT e.handle, e.source, e.relative_path, e.sha256, e.page, e.heading_path, e.text, "
        "o.indexed_at FROM evidence e JOIN materials m USING (source, relative_path) "
        f"JOIN index_outcomes o ON o.material_id = m.id WHERE e.text = '{content}'"
    )
    return Passage(*row[:7], indexed_at=row[7])


async def _through_a_gate(machine: Machine, gate: str, passage: Passage, stem: str) -> None:
    maps = PresentMaps(machine.database)
    (topic,) = await maps.read("apd")
    if gate == "topic":
        planned = PlannedTopic(topic.id, topic.title, topic.summary, (passage,), ())
        await maps.replace("apd", "default", [planned], shape([topic]))
    else:
        draft = _checked(0, "open", stem, [passage])
        await PresentQuestions(machine.database).add("apd", "default", topic.id, [draft])


@pytest.mark.parametrize("gate", ["topic", "question"])
async def test_a_gate_that_accepts_a_marked_passage_removes_its_mark(pair, gate):
    old, new = pair
    await _full(old)
    await old.succeeds()
    search = _looking(new, TOPIC_TEXT, QUESTION_TEXT)
    await new.restore()
    marked = "SELECT text FROM evidence JOIN evidence_confirmations ON evidence_id = evidence.id"
    assert new.fetch(marked) == [(TOPIC_TEXT,), (QUESTION_TEXT,)]

    await _through_a_gate(new, gate, _stored_passage(new, TOPIC_TEXT), "another")

    assert new.fetch(marked) == [(QUESTION_TEXT,)], "only the accepted passage loses its mark"
    search.lacks = {QUESTION_TEXT}
    await new.citations.revalidate("apd", "default")
    _, (topic,) = await SqlBankStore(new.database).overview("apd")
    if gate == "topic":
        assert topic.source_changed is False
    else:
        assert [q.source_changed for q in topic.questions] == [True, False]


async def test_a_rejected_question_leaves_the_mark(pair):
    old, new = pair
    await _full(old)
    await old.succeeds()
    _looking(new, TOPIC_TEXT)
    await new.restore()

    # The stem the course already has.
    await _through_a_gate(new, "question", _stored_passage(new, TOPIC_TEXT), "q")

    assert new.fetch(MARKS) == [("", None)]


@pytest.mark.parametrize("gate", ["topic", "question"])
async def test_a_gate_keeps_a_real_confirmation(pair, gate):
    old, new = pair
    await _full(old)
    await old.succeeds()
    _looking(new)
    await new.restore()
    # Found again in a later revision, before the file went back to the passage's own.
    new.sql(
        "INSERT INTO evidence_confirmations (evidence_id, sha256, page) "
        f"SELECT id, '{'1' * 64}', 1 FROM evidence WHERE text = '{TOPIC_TEXT}'"
    )

    await _through_a_gate(new, gate, _stored_passage(new, TOPIC_TEXT), "another")

    assert new.fetch(MARKS) == [("1" * 64, 1)]


async def test_a_drives_folder_that_cannot_be_opened_is_no_course(pair):
    old, new = pair
    await old.course(files=FILES)
    await old.succeeds()
    if os.geteuid() == 0:
        pytest.skip("root reads everything")
    (old.drive / "#recycle").mkdir()
    (old.drive / "#recycle").chmod(0)
    try:
        assert list(await new.info()) == ["apd"]
        assert (await old.back_up()).left == ()
    finally:
        (old.drive / "#recycle").chmod(0o700)


async def test_a_course_folder_that_cannot_be_opened_is_named(pair):
    old, new = pair
    await old.course(files=FILES)
    await old.succeeds()
    if os.geteuid() == 0:
        pytest.skip("root reads everything")
    shutil.rmtree(old.home / "subjects" / "apd")
    (old.drive / "apd").chmod(0)
    try:
        assert (await new.info())["apd"].cause
        assert (await old.back_up()).left == ("apd",)
    finally:
        (old.drive / "apd").chmod(0o700)


@pytest.mark.parametrize("found", [True, False])
async def test_a_course_with_a_stored_mark_is_backed_up_and_looked_up_again(pair, found):
    old, new = pair
    await _full(old)
    old.sql(
        f"INSERT INTO evidence_marks SELECT id, '{sha(b'%PDF a')}' FROM evidence "
        f"WHERE text = '{TOPIC_TEXT}'"
    )
    await old.succeeds()
    written = [p.read_bytes() for p in old.drive.rglob("*") if p.is_file()]
    assert any(TOPIC_TEXT.encode() in raw for raw in written)
    assert not any(b"not_found_at" in raw for raw in written)
    search = _looking(new, *(() if found else (TOPIC_TEXT,)))

    await new.restore()

    assert TOPIC_TEXT in search.asked
    assert await _changed(new) == (not found, False)
    assert new.fetch(MARKS) == ([] if found else [("", None)])
    assert new.fetch("SELECT * FROM evidence_marks") == []
