"""Import over fake ports and real bundles: what the request refuses, the order of the job's
steps, what a cancel or a fault leaves behind, and what a placed subject records."""

import asyncio
import contextlib
import dataclasses
import errno
import logging
import os
import shutil
import sqlite3
import threading
import time
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path, PureWindowsPath

import pytest
import sqlalchemy
from groundly_contracts.rag import (
    RagBuiltFile,
    RagCitationPlace,
    RagTransferBuild,
)
from groundly_server import container
from groundly_server.container import DispatchingImporter
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagUnavailable
from groundly_server.modules.grounding import InvalidMapData, MapCounts
from groundly_server.modules.grounding.adapters import SqlBankStore, SqlTransferStore
from groundly_server.modules.grounding.application import BankTransfer, CitationLookup
from groundly_server.modules.grounding.domain import LookupFile, Wanted
from groundly_server.modules.jobs import JobFailed
from groundly_server.modules.jobs.adapters import SqlJobStore
from groundly_server.modules.jobs.application import JobRunner
from groundly_server.modules.practice import InvalidHistory
from groundly_server.modules.sharing import (
    BackupChanged,
    BackupFolderFailed,
    BundleFile,
    BundleNotFound,
    EnqueueImport,
    GetImportInfo,
    InvalidBundle,
    adapters,
    application,
)
from groundly_server.modules.sharing.adapters import ZipBundles
from groundly_server.modules.sharing.application import (
    EnqueueImportHandler,
    GetImportInfoHandler,
    RunImportJob,
    RunImportJobHandler,
)
from groundly_server.modules.subjects import (
    AlreadyHere,
    Imported,
    InvalidSubjectName,
    LeftoverSubjectData,
    Manifest,
    ReplacedSubjectSetAside,
    Source,
    SourcesFileInvalid,
    SubjectBusy,
    SubjectExists,
    SubjectNotFound,
)
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from groundly_server.modules.subjects.application import SubjectCatalog

from tests.server.bundles import (
    FILE,
    PATH,
    SHA,
    SOURCE,
    TEXTS,
    CaseTellingRegistry,
    sound_bundle,
    write_bundle,
)


class _Rig:
    """The five ports: real subject files and bundles, a recording map and index."""

    def __init__(self, tmp_path: Path) -> None:
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.registry = FileRegistry(self.home)
        self.store = SqlSubjectStore(SubjectDatabase(self.home))
        self.catalog = SubjectCatalog(self.registry, self.store)
        self.zip = ZipBundles()
        self.log: list[str] = []
        self.hooks: dict[str, object] = {}
        self.lock = asyncio.Lock()
        self.job: tuple[str, int, str] | None = None
        self.enqueued: list[tuple] = []
        self.ended: list[tuple[str, str]] = []
        self.held = MapCounts(2, 1)
        self.existing_questions = 0
        # what the lookup asks about, and whether the built index holds a text there
        self.cited_files = [LookupFile(SOURCE, PATH, SHA, "t")]
        self.holds = True
        self.chunks = len(TEXTS)
        self.builds: list = []
        self.cancelled_operations: list[str] = []
        self.stops = 0
        self.loaded: tuple | None = None

    def _step(self, name: str) -> None:
        self.log.append(name)
        if hook := self.hooks.get(name):
            hook()

    def staging(self) -> list[Path]:
        folder = self.home / "transfers"
        return sorted(p for p in folder.glob("import-*")) if folder.exists() else []

    def make_subject(self, name: str = "apd") -> None:
        self.registry.write_manifest(Manifest(name, "Mine", "2026-01-01T00:00:00+00:00"))

    # SubjectFiles
    def manifest(self, subject):
        return self.catalog.manifest(subject)

    def leftover(self, subject):
        return self.catalog.leftover(subject)

    def other_case(self, subject):
        return self.catalog.other_case(subject)

    def transfer(self, prefix):
        return self.catalog.transfer(prefix)

    def stage(self, staged_home, manifest, sources, backup_note=None):
        self._step("stage")
        return self.catalog.stage(staged_home, manifest, sources, backup_note)

    async def stage_materials(self, staged_home, subject, index, title, materials, *, mapped):
        self._step("rows")
        await self.catalog.stage_materials(
            staged_home, subject, index, title, materials, mapped=mapped
        )

    async def place(self, staged_home, subject, replace):
        self._step("place")
        await self.catalog.place(staged_home, subject, replace)

    # MapData
    async def load(self, staged_home, subject, folder, parts, index):
        self._step("load")
        self.loaded = (subject, tuple(parts))
        return self.held

    # CitationCheck: the real lookup over a store that wants one current citation of each file
    async def check_import(self, staged_home, subject, index, check, mark_missing=False):
        lookup = CitationLookup(_Citations(self), self)
        await lookup.check_import(staged_home, subject, index, check, mark_missing)

    async def find_citations(self, request):
        self._step("citations")
        return [
            RagCitationPlace(page=c.page, passage=None) if self.holds else None
            for c in request.citations
        ]

    async def counts(self, subject):
        return MapCounts(0, self.existing_questions)

    # Passages
    async def build_index(self, request):
        self._step("build")
        self.builds.append(request)
        return RagTransferBuild(
            title="Rig's own",
            cancelled=False,
            files=[
                RagBuiltFile(source=f.source, relative_path=f.relative_path, chunks=self.chunks)
                for f in request.files
            ],
        )

    async def cancel(self, operation):
        self.cancelled_operations.append(operation)

    async def stop_now(self):
        self.stops += 1
        return True

    # Admissions
    @asynccontextmanager
    async def admission(self, subject):
        async with self.lock:
            self.log.append("lock")
            try:
                yield
            finally:
                self.log.append("unlock")

    def active(self, subject):
        return self.job

    async def end_backups(self, subject, cause):
        self._step("end_backups")
        self.ended.append((subject, cause))

    async def enqueue_import(self, subject, path, replace):
        self.enqueued.append((subject, path, replace))
        return "job"

    # Bundles
    def extract(self, path, manifest, data, materials, stop, progress):
        self._step("extract")
        self.zip.extract(path, manifest, data, materials, stop, progress)


class _Citations:
    def __init__(self, rig: _Rig) -> None:
        self.rig = rig

    def at(self, home):
        return self

    async def files(self, subject, index):
        return self.rig.cited_files

    async def wanted(self, subject, index, file, after, limit):
        return [] if after else [Wanted(1, "key", 1, TEXTS[0], True, True, False)]

    async def store(self, subject, index, file, answers):
        pass


class _Bundles:
    """The bundle port over the rig, whose own `manifest` is the subjects'."""

    def __init__(self, rig: _Rig) -> None:
        self.manifest = rig.zip.manifest
        self.extract = rig.extract


def _job(rig: _Rig) -> RunImportJobHandler:
    return RunImportJobHandler(rig, rig, rig, rig, _Bundles(rig), rig, rig, rig)


async def _run(rig: _Rig, path: Path, subject="apd", replace=False, cancel=None, outcomes=None):
    async def record(batch):
        outcomes.extend(batch)

    return await _job(rig).handle(
        RunImportJob(
            subject,
            str(path),
            replace,
            None if outcomes is None else record,
            cancel or asyncio.Event(),
            lambda _done, _total: None,
        )
    )


async def _enqueue(rig: _Rig, path, name=None, replace=False):
    handler = EnqueueImportHandler(rig, rig, _Bundles(rig))
    return await handler.handle(EnqueueImport(str(path), name, replace))


async def _info(rig: _Rig, path, name=None):
    handler = GetImportInfoHandler(rig, rig, _Bundles(rig))
    return await handler.handle(GetImportInfo(str(path), name))


def _placed(rig: _Rig, subject="apd") -> bool:
    return rig.registry.manifest(subject) is not None


async def test_info_reads_only_the_manifest(tmp_path):
    rig = _Rig(tmp_path)
    path = sound_bundle(tmp_path)
    raw = bytearray(path.read_bytes())
    at = raw.find(b"index/passages.jsonl") + len("index/passages.jsonl")
    raw[at : at + 40] = b"\xff" * 40  # the data entry no longer inflates
    path.write_bytes(bytes(raw))

    info = await _info(rig, path)
    assert (info.subject, info.target, info.title) == ("apd", "apd", "Parallel algorithms")
    assert info.parts == ("materials", "index", "map", "questions")
    assert (info.files, info.passages, info.topics, info.questions) == (1, 3, 2, 1)
    assert (info.written_at, info.groundly_version) == ("2026-12-01T10:00:00+00:00", "2.0.0")
    assert (info.exists, info.existing_questions) == (False, 0)

    rig.make_subject("other")
    rig.existing_questions = 42
    info = await _info(rig, path, "other")
    assert (info.subject, info.target, info.exists, info.existing_questions) == (
        "apd",
        "other",
        True,
        42,
    )
    assert rig.log == []


async def test_the_request_refuses_what_the_job_would(tmp_path):
    rig = _Rig(tmp_path)
    path = sound_bundle(tmp_path)
    with pytest.raises(BundleNotFound):
        await _enqueue(rig, tmp_path / "gone.groundly")
    with pytest.raises(InvalidBundle, match="absolute"):
        await _enqueue(rig, "apd.groundly")
    (tmp_path / "faulty").mkdir()
    with pytest.raises(InvalidBundle, match="written_at"):
        await _enqueue(rig, sound_bundle(tmp_path / "faulty", written_at="yesterday"))
    with pytest.raises(InvalidSubjectName):
        await _enqueue(rig, path, "../x")
    rig.make_subject()
    with pytest.raises(SubjectExists):
        await _enqueue(rig, path)
    (rig.home / "subjects/left").mkdir(parents=True)
    with pytest.raises(LeftoverSubjectData):
        await _enqueue(rig, path, "left", replace=True)
    rig.job = ("apd", 7, "queued")
    with pytest.raises(SubjectBusy, match="7"):
        await _enqueue(rig, path, replace=True)
    assert rig.enqueued == []

    rig.job = None
    assert await _enqueue(rig, path, replace=True) == "job"
    assert await _enqueue(rig, path, "fresh") == "job"
    assert rig.enqueued == [("apd", str(path), True), ("fresh", str(path), False)]


def _other_case(rig: _Rig) -> Path:
    """apd as a disk that ignores case shows it at APD: its folder, its own name inside."""
    folder = rig.home / "subjects/APD"
    folder.mkdir(parents=True)
    path = folder / "manifest.json"
    path.write_text('{"name": "apd", "title": "Mine", "created_at": "t"}', encoding="utf-8")
    return path


async def test_a_replacing_import_ends_a_backup_before_it_places(tmp_path):
    rig = _Rig(tmp_path)
    rig.make_subject()
    assert await _run(rig, sound_bundle(tmp_path), replace=True) is False
    assert rig.ended == [("apd", "the backup of apd was stopped so that apd could be replaced")]
    held = rig.log[len(rig.log) - rig.log[::-1].index("lock") :]  # under the second admission
    assert held.index("end_backups") < held.index("place")


async def test_an_import_into_a_new_name_ends_no_backup(tmp_path):
    rig = _Rig(tmp_path)
    assert await _run(rig, sound_bundle(tmp_path), "fresh") is False
    assert rig.ended == []


@pytest.mark.parametrize("replace", [False, True])
async def test_a_name_differing_only_in_case_is_refused_at_the_request_and_in_the_job(
    tmp_path, replace
):
    rig = _Rig(tmp_path)
    path = sound_bundle(tmp_path)
    manifest = _other_case(rig)
    before = manifest.read_bytes()
    for attempt in (_enqueue(rig, path, "APD", replace), _run(rig, path, "APD", replace)):
        with pytest.raises(SubjectExists, match="^apd already exists, and APD differs") as refused:
            await attempt
        assert "`--as apd --replace`" in str(refused.value)
    assert rig.enqueued == [] and "extract" not in rig.log
    assert manifest.read_bytes() == before


@pytest.mark.parametrize("damaged", ['"other"', "7"])
async def test_a_damaged_manifest_name_is_refused_and_replaced_under_the_subjects_own(
    tmp_path, damaged
):
    rig = _Rig(tmp_path)
    rig.make_subject()
    manifest = rig.home / "subjects/apd/manifest.json"
    manifest.write_text(manifest.read_text().replace('"apd"', damaged), encoding="utf-8")
    path = sound_bundle(tmp_path)
    for attempt in (_enqueue(rig, path), _run(rig, path)):
        with pytest.raises(SubjectExists, match="^apd already exists — "):
            await attempt
    assert (await _info(rig, path)).exists  # so the CLI asks before it replaces
    assert await _enqueue(rig, path, replace=True) == "job"
    assert await _run(rig, path, replace=True) is False
    assert rig.registry.manifest("apd").name == "apd"


LONG_NAME = "a" * 255  # the longest a bundle's subject can have


@pytest.mark.parametrize("existing", [LONG_NAME, LONG_NAME.upper()], ids=["same", "other case"])
async def test_a_long_name_that_is_taken_is_cut_in_the_refusal(tmp_path, existing):
    rig = _Rig(tmp_path)
    rig.registry = CaseTellingRegistry(rig.home)
    rig.catalog = SubjectCatalog(rig.registry, rig.store)
    rig.make_subject(existing)
    path = sound_bundle(tmp_path, subject=LONG_NAME)
    for attempt in (_enqueue(rig, path), _run(rig, path, LONG_NAME)):
        with pytest.raises(SubjectExists, match="already exists") as refused:
            await attempt
        assert existing not in str(refused.value) and len(str(refused.value)) < 500


@pytest.mark.parametrize(
    ("refusal", "short"),
    [
        (
            lambda name: SubjectExists(name),
            (
                "apd already exists — import it under another name with `--as`, or replace it with "
                "`--replace`"
            ),
        ),
        (
            lambda name: SubjectExists(name, name.upper()),
            (
                "apd already exists, and APD differs from it only in case — pass `--as apd "
                "--replace` to replace it, or another name with `--as`"
            ),
        ),
        (
            lambda name: SubjectBusy(name, 7, "running"),
            "apd has job 7 running — wait for it or run `groundly jobs cancel 7`",
        ),
        (
            lambda name: SubjectNotFound(name),
            "no subject named apd — index it first: groundly index apd <folder>",
        ),
        (
            lambda name: LeftoverSubjectData(Path("subjects") / name),
            (
                f"{Path('subjects/apd')} holds data from an earlier development build of Groundly — "
                "remove that folder first"
            ),
        ),
        (
            lambda name: SourcesFileInvalid(Path("subjects") / name / "m.json", "manifest", "bad"),
            f"{Path('subjects/apd/m.json')}: manifest: bad",
        ),
        (
            lambda name: ReplacedSubjectSetAside(name, OSError(errno.EACCES, "denied")),
            (
                "apd is set aside: it could not be put back (EACCES) — run `groundly stop`, then "
                "`groundly start` to bring it back, before you import or index apd again"
            ),
        ),
    ],
    ids=[
        "exists",
        "other case",
        "busy",
        "not found",
        "leftover",
        "unreadable",
        "set aside",
    ],
)
def test_a_refusal_cuts_a_long_name_and_leaves_a_short_one(refusal, short):
    assert str(refusal("apd")) == short
    for name in ("a" * 80, "a-Z_9" * 16):
        assert name in str(refusal(name))
    message = str(refusal(LONG_NAME))
    assert "a" * 80 + "..." in message and "a" * 81 not in message and len(message) < 500


async def test_the_job_checks_the_name_again(tmp_path):
    rig = _Rig(tmp_path)
    path = sound_bundle(tmp_path)
    await _enqueue(rig, path)
    rig.make_subject()
    before = (rig.home / "subjects/apd/manifest.json").read_bytes()
    with pytest.raises(SubjectExists):
        await _run(rig, path)
    assert (rig.home / "subjects/apd/manifest.json").read_bytes() == before
    assert rig.staging() == [] and "extract" not in rig.log


@pytest.mark.parametrize("taken", ["leftover", "other case", "same name"])
async def test_the_request_the_job_and_the_placing_refuse_a_name_alike(tmp_path, taken):
    rig = _Rig(tmp_path)
    rig.registry = CaseTellingRegistry(rig.home)
    rig.catalog = SubjectCatalog(rig.registry, rig.store)
    path = sound_bundle(tmp_path)
    folder = rig.home / "subjects/apd"
    name = "APD" if taken == "other case" else "apd"

    def take() -> None:
        if taken == "leftover":
            folder.mkdir(parents=True)
        else:
            rig.make_subject()

    def free() -> None:
        shutil.rmtree(folder)

    async def refusal(attempt) -> tuple[type, str]:
        with pytest.raises((LeftoverSubjectData, SubjectExists)) as refused:
            await attempt
        return type(refused.value), str(refused.value)

    take()
    asked = await refusal(_enqueue(rig, path, name))
    free()
    await _enqueue(rig, path, name)
    take()
    assert await refusal(_run(rig, path, name)) == asked
    assert "extract" not in rig.log
    free()
    rig.hooks["place"] = take
    assert await refusal(_run(rig, path, name)) == asked
    assert "place" in rig.log and rig.staging() == []


async def test_the_job_does_not_refuse_itself_as_busy(tmp_path):
    rig = _Rig(tmp_path)
    rig.job = ("apd", 1, "running")
    assert await _run(rig, sound_bundle(tmp_path)) is False
    assert _placed(rig)


async def test_a_materials_only_import_starts_no_rag_and_writes_no_map(tmp_path):
    rig = _Rig(tmp_path)
    outcomes: list = []
    await _run(rig, sound_bundle(tmp_path, parts=("materials",)), outcomes=outcomes)
    assert [s for s in rig.log if s in ("load", "build", "rows", "citations")] == []
    assert rig.builds == [] and rig.loaded is None
    assert _placed(rig) and not (rig.home / "subjects/apd/subject.db").exists()
    assert [(o.status, o.relative_path, o.chunks) for o in outcomes] == [("skipped", PATH, 0)]


@pytest.mark.parametrize("change", ["deleted", "replaced"])
async def test_the_job_reads_the_bundle_again(tmp_path, change):
    rig = _Rig(tmp_path)
    path = sound_bundle(tmp_path)
    await _enqueue(rig, path)
    if change == "deleted":
        path.unlink()
        with pytest.raises(BundleNotFound, match="apd.groundly"):
            await _run(rig, path)
        assert not _placed(rig) and rig.staging() == []
    else:
        sound_bundle(tmp_path, title="The newer one")
        await _run(rig, path)
        assert rig.registry.manifest("apd").title == "The newer one"


async def test_a_name_leaving_its_folder_stops_the_job_before_any_file_is_looked_at(
    tmp_path, monkeypatch
):
    """Joined as Windows would, the listed file is on another drive: no later step may see it."""
    stays = adapters._stays
    monkeypatch.setattr(adapters, "_stays", lambda _, name: stays(PureWindowsPath("C:/s"), name))
    rig = _Rig(tmp_path)
    sound = ZipBundles().manifest(sound_bundle(tmp_path))
    with zipfile.ZipFile(tmp_path / "apd.groundly") as bundle:
        content = {e.path: bundle.read(e.path) for e in sound.entries}
    listed = (BundleFile(SOURCE, "D:evil.pdf", SHA, len(FILE), 3),)
    path = write_bundle(
        tmp_path / "drive.groundly",
        dataclasses.replace(sound, files=listed),
        content | {f"materials/{SOURCE}/D:evil.pdf": FILE},
    )
    with pytest.raises(InvalidBundle, match="outside its folder"):
        await _run(rig, path)
    assert rig.log == ["lock", "unlock", "extract"]
    assert not _placed(rig) and rig.staging() == []


async def test_the_steps_run_in_order_and_place_last(tmp_path):
    rig = _Rig(tmp_path)
    await _run(rig, sound_bundle(tmp_path))
    steps = [s for s in rig.log if s not in ("lock", "unlock")]
    assert steps == ["extract", "stage", "load", "build", "rows", "citations", "place"]


async def test_the_admission_is_held_for_the_recheck_and_for_placing_only(tmp_path):
    rig = _Rig(tmp_path)
    await _run(rig, sound_bundle(tmp_path))
    steps = ["extract", "stage", "load", "build", "rows", "citations"]
    assert rig.log == ["lock", "unlock", *steps, "lock", "place", "unlock"]


@pytest.mark.parametrize("count", ["topics", "questions", "passages"])
async def test_counts_that_differ_from_the_manifest_refuse_the_import(tmp_path, count):
    rig = _Rig(tmp_path)
    if count == "topics":
        rig.held = MapCounts(1, 1)
    elif count == "questions":
        rig.held = MapCounts(2, 0)
    else:
        rig.chunks = 2
    with pytest.raises(InvalidBundle, match=count):
        await _run(rig, sound_bundle(tmp_path))
    assert not _placed(rig) and rig.staging() == []


async def test_a_text_not_on_its_page_is_refused_and_a_long_path_is_cut(tmp_path):
    rig = _Rig(tmp_path)
    path = "a" * 1000 + ".pdf"
    rig.cited_files = [LookupFile(SOURCE, path, SHA, "t")]
    rig.holds = False
    with pytest.raises(InvalidBundle) as refused:
        await _run(rig, sound_bundle(tmp_path))
    message = str(refused.value)
    assert message.startswith(f"a citation of '{SOURCE}/aaa")
    assert message.endswith("... holds a text the bundle's index doesn't have on the page it names")
    assert len(message) < 400
    assert not _placed(rig) and rig.staging() == []


async def test_a_refused_answer_places_nothing(tmp_path):
    rig = _Rig(tmp_path)

    def fail():
        raise RagFailed("the RAG service moved a current citation")

    rig.hooks["citations"] = fail
    with pytest.raises(RagFailed, match="moved a current citation"):
        await _run(rig, sound_bundle(tmp_path))
    assert not _placed(rig) and rig.staging() == []


async def test_a_cancel_between_two_files_places_nothing(tmp_path):
    rig = _Rig(tmp_path)
    rig.cited_files = [LookupFile(SOURCE, name, SHA, "t") for name in ("a.pdf", "b.pdf")]
    cancel = asyncio.Event()
    rig.hooks["citations"] = cancel.set  # during the first file's request
    assert await _run(rig, sound_bundle(tmp_path), cancel=cancel) is True
    assert rig.log.count("citations") == 1
    assert not _placed(rig) and rig.staging() == []


@pytest.mark.parametrize(
    "failure",
    [RagFailed("no answer within 60 s"), RagUnavailable(), IndexNotBuilt("apd")],
    ids=lambda failure: type(failure).__name__,
)
async def test_a_lookup_that_breaks_after_a_cancel_reads_cancelled(tmp_path, failure):
    rig = _Rig(tmp_path)
    cancel = asyncio.Event()

    def fail():
        cancel.set()
        raise failure

    rig.hooks["citations"] = fail
    assert await _run(rig, sound_bundle(tmp_path), cancel=cancel) is True
    assert not _placed(rig) and rig.staging() == []


STEPS = ["extract", "stage", "load", "build", "rows", "citations", "place"]


@pytest.mark.parametrize("step", STEPS)
async def test_a_cancel_before_each_step_places_nothing(tmp_path, step):
    rig = _Rig(tmp_path)
    cancel = asyncio.Event()
    at = STEPS.index(step)
    if at == 0:
        cancel.set()
    else:
        rig.hooks[STEPS[at - 1]] = cancel.set
    assert await _run(rig, sound_bundle(tmp_path), cancel=cancel) is True
    assert step not in rig.log
    assert not _placed(rig) and rig.staging() == []


async def test_a_cancel_after_the_last_step_leaves_the_replaced_subject(tmp_path):
    """Without a map no citation check follows the rows: only the check before placing is left."""
    rig = _Rig(tmp_path)
    rig.make_subject()
    cancel = asyncio.Event()
    rig.hooks["rows"] = cancel.set
    path = sound_bundle(tmp_path, parts=("materials", "index"))
    assert await _run(rig, path, replace=True, cancel=cancel) is True
    assert "rows" in rig.log and "place" not in rig.log
    assert rig.registry.manifest("apd").title == "Mine" and rig.staging() == []


@pytest.mark.parametrize("step", ["stage", "load", "rows", "citations"])
async def test_a_failure_at_any_step_removes_the_staging_folder(tmp_path, step):
    rig = _Rig(tmp_path)

    def fail():
        raise RagFailed("broke")

    rig.hooks[step] = fail
    with pytest.raises(RagFailed):
        await _run(rig, sound_bundle(tmp_path))
    assert not _placed(rig) and rig.staging() == []


class _SlowBuild(_Rig):
    """A build that ends only once a cancel has reached it, as many times as `deaf` says."""

    def __init__(self, tmp_path: Path, deaf: int = 0) -> None:
        super().__init__(tmp_path)
        self.deaf = deaf
        self.building = asyncio.Event()
        self.stopped = asyncio.Event()
        self.staged_at_return: list[Path] = []

    async def build_index(self, request):
        self.builds.append(request)
        self.building.set()
        await self.stopped.wait()
        self.staged_at_return = self.staging()
        return RagTransferBuild(title="Standard", cancelled=True, files=[])

    async def cancel(self, operation):
        await super().cancel(operation)
        if len(self.cancelled_operations) > self.deaf:
            self.stopped.set()


@pytest.mark.parametrize("deaf", [0, 2], ids=["heard", "not yet registered"])
async def test_an_in_flight_build_is_cancelled_and_waited_for(tmp_path, deaf):
    rig = _SlowBuild(tmp_path, deaf)
    cancel = asyncio.Event()
    run = asyncio.create_task(_run(rig, sound_bundle(tmp_path), cancel=cancel))
    await rig.building.wait()
    cancel.set()
    assert await asyncio.wait_for(run, 10) is True
    assert set(rig.cancelled_operations) == {rig.builds[0].operation}
    assert len(rig.cancelled_operations) == deaf + 1
    assert rig.staged_at_return and rig.staging() == []
    assert not _placed(rig)


async def test_a_build_whose_reply_hides_the_cancel_still_places_nothing(tmp_path):
    rig = _Rig(tmp_path)
    cancel = asyncio.Event()
    rig.hooks["build"] = cancel.set  # the reply says cancelled=false
    assert await _run(rig, sound_bundle(tmp_path), cancel=cancel) is True
    assert not _placed(rig)


async def test_a_stopping_core_cancels_the_build_and_leaves_the_staging(tmp_path):
    rig = _SlowBuild(tmp_path, deaf=10**6)
    run = asyncio.create_task(_run(rig, sound_bundle(tmp_path)))
    await rig.building.wait()
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(run, 10)
    assert rig.cancelled_operations == [rig.builds[0].operation]
    assert rig.staging(), "a build still unwinding in RAG must not write into a deleted folder"
    assert not _placed(rig)
    rig.registry.recover()
    assert rig.staging() == []


async def test_core_answers_while_staging_is_deleted(tmp_path, monkeypatch):
    rig = _Rig(tmp_path)
    deleting, release = threading.Event(), threading.Event()
    real = shutil.rmtree

    def slow(path, **options):
        deleting.set()
        assert release.wait(5), "the event loop was blocked"
        real(path, **options)

    monkeypatch.setattr(application.shutil, "rmtree", slow)
    run = asyncio.create_task(_run(rig, sound_bundle(tmp_path)))
    assert await asyncio.to_thread(deleting.wait, 5)
    assert not run.done()
    release.set()
    assert await run is False
    assert _placed(rig) and rig.staging() == []


async def test_the_items_are_the_file_list(tmp_path):
    rig = _Rig(tmp_path)
    outcomes: list = []
    await _run(rig, sound_bundle(tmp_path), outcomes=outcomes)
    assert [(o.status, o.source, o.relative_path, o.pages, o.chunks) for o in outcomes] == [
        ("indexed", SOURCE, PATH, 3, 3)
    ]


@pytest.mark.parametrize("materials", [True, False])
async def test_the_material_rows_are_the_file_list(tmp_path, materials):
    rig = _Rig(tmp_path)
    parts = ("materials", "index") if materials else ("index",)
    rig.held = MapCounts(0, 0)
    await _run(rig, sound_bundle(tmp_path, parts=parts))
    (row,) = await rig.store.materials("apd", "default")
    assert (row.source, row.relative_path, row.sha256, row.size) == (SOURCE, PATH, SHA, len(FILE))
    assert (row.status, row.available, row.pages, row.chunks) == ("indexed", True, 3, 3)
    assert row.indexed_at > "2026"
    folder = rig.home / "subjects/apd/materials"
    if materials:
        assert row.mtime_ns == (folder / SOURCE / PATH).stat().st_mtime_ns
    else:
        assert row.mtime_ns == 0 and not folder.exists()


async def test_a_bundle_without_index_places_no_material_rows(tmp_path):
    rig = _Rig(tmp_path)
    await _run(rig, sound_bundle(tmp_path, parts=("materials",)))
    assert await rig.store.materials("apd", "default") == []
    assert (rig.home / "subjects/apd/materials" / SOURCE / PATH).read_bytes() == FILE


async def test_an_imported_subject_is_marked_and_owns_copies(tmp_path):
    rig = _Rig(tmp_path)
    await _run(rig, sound_bundle(tmp_path), subject="apd2")
    manifest = rig.registry.manifest("apd2")
    assert (manifest.name, manifest.title) == ("apd2", "Parallel algorithms")
    assert manifest.imported == Imported("2026-12-01T10:00:00+00:00", "2.0.0")
    assert manifest.created_at > "2026-12-01"
    assert rig.registry.sources("apd2") == [
        Source(SOURCE, rig.registry.copy_path("apd2", SOURCE), "copied")
    ]
    (build,) = rig.builds
    assert (build.subject, build.representation, build.kind) == ("apd2", "default", "classic-rag")
    assert rig.loaded[0] == "apd2"


class _Container:
    """Enough of a container for the executor: the one handler, dispatched."""

    def __init__(self, rig: _Rig) -> None:
        self.rig = rig

    @asynccontextmanager
    async def __call__(self):
        yield self

    async def get(self, _type):
        return self

    async def send(self, message):
        return await _job(self.rig).handle(message)


async def _ended(store: SqlJobStore, job_id: int):
    for _ in range(1000):
        found = await store.get(job_id)
        if found.state not in ("queued", "running", "cancelling"):
            break
        await asyncio.sleep(0.01)
    return found


async def _as_job(rig: _Rig, path: Path, caplog, replace: bool = False) -> str:
    """The error jobs.db keeps for an import of `path` run by the real executor and runner."""
    store = SqlJobStore(rig.home / "jobs.db")
    runner = JobRunner(store, None, DispatchingImporter(_Container(rig)))
    await runner.start()
    with caplog.at_level(logging.DEBUG):
        job = await runner.enqueue_import("apd", str(path), replace)
        found = await _ended(store, job.id)
        await runner.shutdown()
    assert found.state == "failed", found
    return found.error


@pytest.mark.parametrize("silent", ["fails", "hangs"])
async def test_a_cancel_rag_never_answers_still_ends_the_job_as_cancelled(tmp_path, silent):
    rig = _Rig(tmp_path)
    building, broken = asyncio.Event(), asyncio.Event()
    asked: list[str] = []

    async def build(request):
        building.set()
        await broken.wait()
        raise RagUnavailable("the RAG service stopped answering")

    async def cancel(operation):
        asked.append(operation)
        if len(asked) == 2:
            broken.set()
        if silent == "hangs":
            await asyncio.sleep(3600)
        raise RagFailed("no answer")

    rig.build_index, rig.cancel = build, cancel  # pyrefly: ignore
    store = SqlJobStore(rig.home / "jobs.db")
    runner = JobRunner(store, None, DispatchingImporter(_Container(rig)))
    await runner.start()
    job = await runner.enqueue_import("apd", str(sound_bundle(tmp_path)), False)
    await asyncio.wait_for(building.wait(), 10)
    await runner.cancel(job.id)
    found = await _ended(store, job.id)
    await runner.shutdown()
    assert (found.state, found.error) == ("cancelled", None)
    assert not _placed(rig) and rig.staging() == []


async def test_a_cancel_while_the_items_are_recorded_places_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(application, "_RECORDED_AT_ONCE", 2)
    rig = _Rig(tmp_path)

    class CancelledAtTheSecondBatch(SqlJobStore):
        batches = 0

        async def add_items(self, job_id, outcomes, at):
            await super().add_items(job_id, outcomes, at)
            self.batches += 1
            if self.batches == 2:
                await runner.cancel(job_id)

    store = CancelledAtTheSecondBatch(rig.home / "jobs.db")
    runner = JobRunner(store, None, DispatchingImporter(_Container(rig)))
    await runner.start()
    files = tuple(BundleFile(SOURCE, f"n{n}.md", SHA, len(FILE), None) for n in range(7))
    path = sound_bundle(tmp_path, parts=("index",), files=files, passages=7 * len(TEXTS))
    job = await runner.enqueue_import("apd", str(path), False)
    found = await _ended(store, job.id)
    await runner.shutdown()
    assert found.state == "cancelled"
    assert [o.relative_path for o in await store.items(job.id)] == [f"n{n}.md" for n in range(4)]
    assert not _placed(rig) and rig.staging() == []


async def test_a_full_disk_fails_the_job_and_places_nothing(tmp_path, caplog):
    rig = _Rig(tmp_path)

    def full():
        raise OSError(errno.ENOSPC, "No space left", "/x/MARKER.pdf")

    rig.hooks["extract"] = full
    assert await _as_job(rig, sound_bundle(tmp_path), caplog) == "the disk is full"
    assert not _placed(rig) and rig.staging() == []
    assert "MARKER" not in caplog.text


async def test_another_os_error_fails_the_job_without_naming_a_file(tmp_path, caplog):
    rig = _Rig(tmp_path)

    def denied():
        raise PermissionError(errno.EACCES, "Permission denied", f"/x/{PATH}")

    rig.hooks["extract"] = denied
    error = await _as_job(rig, sound_bundle(tmp_path), caplog)
    assert "EACCES" in error and "processes" not in error
    assert "processes.pdf" not in caplog.text


def _database_error(tmp_path: Path, *, full: bool) -> sqlalchemy.exc.OperationalError:
    """A real error from an insert whose parameters hold a marker."""
    engine = sqlalchemy.create_engine(f"sqlite:///{tmp_path / 'probe.db'}")
    try:
        with engine.begin() as conn:
            if full:
                conn.exec_driver_sql("CREATE TABLE t (x TEXT)")
                conn.exec_driver_sql("PRAGMA max_page_count = 2")
            conn.execute(sqlalchemy.text("INSERT INTO t VALUES (:x)"), {"x": "MARKER" * 9000})
    except sqlalchemy.exc.OperationalError as error:
        assert "MARKER" in str(error)
        return error
    raise AssertionError("the insert did not fail")


@pytest.mark.parametrize(
    ("full", "said"), [(True, "the disk is full"), (False, "the import failed (OperationalError)")]
)
async def test_a_database_error_fails_the_job_without_quoting_the_bundle(
    tmp_path, caplog, full, said
):
    rig = _Rig(tmp_path)
    error = _database_error(tmp_path, full=full)

    def fail():
        raise error

    rig.hooks["load"] = fail
    assert await _as_job(rig, sound_bundle(tmp_path), caplog) == said
    assert "MARKER" not in caplog.text
    assert not _placed(rig) and rig.staging() == []


async def test_a_subject_that_could_not_be_put_back_is_said_to_be_set_aside(
    tmp_path, monkeypatch, caplog
):
    rig = _Rig(tmp_path)
    rig.make_subject()
    real, calls = os.rename, []

    def rename(source, target):
        calls.append(source)
        if len(calls) in (2, 3):  # placing the new subject, then putting the old one back
            raise OSError(13, "denied", str(source))
        real(source, target)

    def arm():
        monkeypatch.setattr(os, "rename", rename)

    rig.hooks["place"] = arm
    error = await _as_job(rig, sound_bundle(tmp_path), caplog, replace=True)
    assert error == (
        "apd is set aside: it could not be put back (EACCES) — run `groundly stop`, then "
        "`groundly start` to bring it back, before you import or index apd again"
    )
    assert not _placed(rig) and str(tmp_path) not in caplog.text
    monkeypatch.undo()
    rig.registry.recover()
    assert rig.registry.manifest("apd").title == "Mine"


@pytest.mark.parametrize(
    "refusal",
    [
        InvalidBundle("bundle.json says 3 topics; the bundle holds 2"),
        InvalidMapData("map/topics.jsonl", 2, "position: Field required"),
        BundleNotFound(Path("/b/apd.groundly")),
        SubjectExists("apd", "APD"),
        LeftoverSubjectData(Path("subjects/apd")),
        ReplacedSubjectSetAside("apd", OSError(13, "denied")),
        SourcesFileInvalid(Path("manifest.json"), "manifest", "not JSON"),
        SubjectBusy("apd", 7, "running"),
        AlreadyHere("APD", "apd"),
        BackupChanged("apd"),
        BackupFolderFailed("the backup folder can't be reached"),
        InvalidHistory("progress/tests.jsonl", 2, "a token twice"),
        RagFailed("built with bge-m3 at revision X; this Groundly uses revision Y"),
        RagUnavailable("the RAG service did not start"),
        JobFailed("the index build was stopped before it finished"),
    ],
    ids=lambda refusal: type(refusal).__name__,
)
async def test_a_failed_import_keeps_the_named_sentence(tmp_path, caplog, refusal):
    rig = _Rig(tmp_path)

    def refuse():
        raise refusal

    rig.hooks["build"] = refuse
    assert await _as_job(rig, sound_bundle(tmp_path), caplog) == str(refusal)


def test_every_named_import_failure_is_tested():
    [mark] = test_a_failed_import_keeps_the_named_sentence.pytestmark
    assert {type(r) for r in mark.args[1]} == set(container._IMPORT_CAUSES)


async def test_another_case_of_a_subject_is_refused_on_a_disk_that_tells_case_apart(tmp_path):
    rig = _Rig(tmp_path)
    rig.registry = CaseTellingRegistry(rig.home)
    rig.catalog = SubjectCatalog(rig.registry, rig.store)
    path = sound_bundle(tmp_path)
    rig.make_subject()
    for attempt in (_enqueue(rig, path, "APD", True), _run(rig, path, "APD", True)):
        with pytest.raises(SubjectExists, match="^apd already exists, and APD differs"):
            await attempt
    assert rig.enqueued == [] and rig.staging() == []
    assert await _enqueue(rig, path, replace=True) == "job"  # its exact name still replaces


async def test_an_unreadable_subject_file_is_the_jobs_cause_with_its_text(tmp_path, caplog):
    rig = _Rig(tmp_path)
    broken = SourcesFileInvalid(tmp_path / "manifest.json", "manifest", "not JSON")

    def unreadable():
        raise broken

    rig.hooks["extract"] = unreadable
    assert await _as_job(rig, sound_bundle(tmp_path), caplog) == str(broken)


async def test_the_request_checks_and_queues_under_the_admission(tmp_path):
    rig = _Rig(tmp_path)
    async with rig.lock:
        asked = asyncio.create_task(_enqueue(rig, sound_bundle(tmp_path)))
        await asyncio.sleep(0.2)
        rig.make_subject()  # made by whoever holds the admission
    with pytest.raises(SubjectExists):
        await asked
    assert rig.enqueued == []


async def test_a_cancel_stops_a_running_extraction_between_entries(tmp_path):
    rig = _Rig(tmp_path)
    cancel = asyncio.Event()
    written: list[Path] = []

    def extract(path, manifest, data, materials, stop, progress):
        cancel.set()  # arrives while the thread is at work
        rig.zip.extract(path, manifest, data, materials, stop, progress)
        written.extend(p for p in (*data.rglob("*"), *materials.rglob("*")) if p.is_file())

    rig.extract = extract  # pyrefly: ignore
    assert await _run(rig, sound_bundle(tmp_path), cancel=cancel) is True
    assert written == [] and not _placed(rig)


async def test_a_stopping_core_stops_a_running_extraction(tmp_path):
    rig = _Rig(tmp_path)
    started, stopped = threading.Event(), []

    def extract(path, manifest, data, materials, stop, progress):
        started.set()
        deadline = time.monotonic() + 3
        while not stop() and time.monotonic() < deadline:
            time.sleep(0.01)
        stopped.append(stop())

    rig.extract = extract  # pyrefly: ignore
    run = asyncio.create_task(_run(rig, sound_bundle(tmp_path)))
    assert await asyncio.to_thread(started.wait, 5)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(run, 10)
    assert stopped == [True] and not _placed(rig)


def _indexes(rig: _Rig, subject="apd") -> list[tuple] | None:
    path = rig.home / "subjects" / subject / "subject.db"
    if not path.exists():
        return None
    with contextlib.closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT name, title, active FROM indexes").fetchall()


async def test_a_map_whose_index_lists_no_file_is_active(tmp_path):
    rig = _Rig(tmp_path)
    database = SubjectDatabase(rig.home)
    real_map = BankTransfer(SqlTransferStore(database), SqlBankStore(database))
    parts = ("index", "map", "questions")
    path = sound_bundle(tmp_path, parts=parts, files=(), passages=0, representation="by-line")
    job = RunImportJobHandler(rig, real_map, rig, rig, _Bundles(rig), rig, rig, rig)
    await job.handle(
        RunImportJob("apd", str(path), False, None, asyncio.Event(), lambda _done, _total: None)
    )
    assert _indexes(rig) == [("by-line", "Rig's own", 1)]


async def test_materials_without_an_index_record_none(tmp_path):
    rig = _Rig(tmp_path)
    await _run(rig, sound_bundle(tmp_path, parts=("materials",)))
    assert _placed(rig) and _indexes(rig) is None


async def test_an_empty_map_and_no_file_record_none(tmp_path):
    rig = _Rig(tmp_path)
    rig.held, rig.cited_files = MapCounts(0, 0), []
    path = sound_bundle(
        tmp_path, parts=("index", "map"), files=(), passages=0, topics=0, questions=0
    )
    await _run(rig, path)
    assert _placed(rig) and _indexes(rig) is None


async def test_the_title_is_rags_not_the_bundles(tmp_path):
    rig = _Rig(tmp_path)
    await _run(rig, sound_bundle(tmp_path, representation="by-line"))
    assert [r.representation for r in rig.builds] == ["by-line"]
    assert _indexes(rig) == [("by-line", "Rig's own", 1)]
