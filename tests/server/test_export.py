"""Export over fake ports and real files: what a bundle lists, what refuses it, and that a
refusal leaves nothing in staging."""

import asyncio
import errno
import hashlib
import json
import threading
import zipfile
from pathlib import Path

import pytest
from groundly_contracts.rag import RagIndexedFile, RagTransferBuildRequest, RagTransferExport
from groundly_rag import transfer
from groundly_rag.pins import EMBEDDING_DIM, EMBEDDING_MODEL, HF_REVISION
from groundly_rag.presets import PRESETS
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagUnavailable
from groundly_server.modules.grounding import MapCounts, UnexportableEvidence
from groundly_server.modules.grounding.adapters import (
    SqlBankStore,
    SqlCitationStore,
    SqlTransferStore,
)
from groundly_server.modules.grounding.application import BankTransfer, CitationLookup
from groundly_server.modules.grounding.domain import Passage, PlannedTopic
from groundly_server.modules.sharing import (
    DATA_ENTRIES,
    ExportBundle,
    Exported,
    ExportGone,
    GetExportInfo,
    InvalidParts,
    MaterialsUnavailable,
    NotExportable,
    SubjectStale,
    application,
    read_manifest,
)
from groundly_server.modules.sharing.adapters import ZipBundles
from groundly_server.modules.sharing.application import (
    ExportBundleHandler,
    GetExportInfoHandler,
    PreparedExports,
)
from groundly_server.modules.subjects import (
    CourseFiles,
    Manifest,
    Material,
    Source,
    SubjectBusy,
    SubjectNotFound,
)
from groundly_server.modules.subjects.adapters import FileRegistry

from tests.server.bundles import FILE, PATH, SHA, SOURCE, named_pipe, needs_pipes, sound_bundle
from tests.server.material_rows import insert_material
from tests.server.present_stores import PresentMaps


def _material(path: str, content: bytes, **over) -> Material:
    fields = {
        "source": "course",
        "relative_path": path,
        "sha256": hashlib.sha256(content).hexdigest(),
        "size": len(content),
        "mtime_ns": 1,
        "status": "indexed",
        "available": True,
        "pages": 2,
        "chunks": 1,
        "error": None,
        "indexed_at": "t",
    }
    return Material(**fields | over)


class _Course:
    """The four ports over one folder of course files, recording what was asked."""

    def __init__(self, tmp_path: Path, *names: str) -> None:
        self.home = tmp_path / "home"
        self.folder = tmp_path / "course"
        self.folder.mkdir()
        self.rows: list[Material] = []
        for name in names or ("a.pdf", "b.pdf", "c.pdf"):
            self.add(name)
        self.stale: list[str] = []
        self.job: tuple[int, str] | None = None
        self.unexportable: list[str] = []
        self.asked: list[list[str]] = []
        self.dumped: list[tuple[str, ...]] = []
        self.locks: dict[str, asyncio.Lock] = {}
        self.locked_while_copying: list[bool] = []
        self.looked_up: list[str] = []
        self.locked_while_looking: list[bool] = []
        self._made = 0

    def add(self, name: str, **over) -> None:
        content = f"content of {name}".encode()
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        self.rows.append(_material(name, content, **over))

    def staging(self) -> list[Path]:
        folder = self.home / "transfers"
        return sorted(folder.iterdir()) if folder.exists() else []

    # SubjectFiles
    def manifest(self, subject: str) -> Manifest | None:
        return Manifest(subject, "Algorithms", "t") if subject == "apd" else None

    def sources(self, subject: str) -> list[Source]:
        return [Source("course", self.folder)]

    async def course(self, subject: str) -> CourseFiles:
        return CourseFiles("default", list(self.rows))

    def transfer(self, prefix: str) -> Path:
        self._made += 1
        folder = self.home / "transfers" / f"{prefix}-{self._made}"
        folder.mkdir(parents=True)
        return folder

    # MapData
    async def counts(self, subject: str) -> MapCounts:
        return MapCounts(2, 1)

    async def dump(self, subject: str, folder: Path, parts, marks=None) -> MapCounts:
        self.dumped.append(tuple(parts))
        if self.unexportable:
            raise UnexportableEvidence(self.unexportable)
        for part in parts:
            for name in DATA_ENTRIES.get(part, ()) if part != "index" else ():
                (folder / name).parent.mkdir(exist_ok=True)
                (folder / name).write_bytes(f"{name}\n".encode())
        return MapCounts(2, 1)

    # Passages
    async def export_passages(self, request) -> RagTransferExport:
        self.asked.append([f.relative_path for f in request.files])
        stale = [
            RagIndexedFile(source=f.source, relative_path=f.relative_path, sha256=f.sha256)
            for f in request.files
            if f.relative_path in self.stale
        ]
        if not stale:
            index = Path(request.folder) / "index"
            index.mkdir()
            (index / "passages.jsonl").write_bytes(b"{}\n")
            (index / "vectors.f32").write_bytes(b"\0" * 8)
        return RagTransferExport(
            passages=0 if stale else len(request.files),
            stale=stale,
            model=EMBEDDING_MODEL,
            revision=HF_REVISION,
            dimensions=EMBEDDING_DIM,
            representation=request.representation,
            kind="classic-rag",
        )

    # CitationMarks
    async def missing(self, subject: str, index: str) -> dict[str, str]:
        self.looked_up.append(index)
        self.locked_while_looking.append(any(lock.locked() for lock in self.locks.values()))
        return {}

    # Admissions
    def admission(self, subject: str) -> asyncio.Lock:
        return self.locks.setdefault(subject, asyncio.Lock())

    def active(self, subject: str) -> tuple[str, int, str] | None:
        return self.job

    # Bundles
    def write(self, target, manifest, staging, roots) -> list[tuple[str, str]]:
        self.locked_while_copying.append(any(lock.locked() for lock in self.locks.values()))
        return ZipBundles().write(target, manifest, staging, roots)


async def _export(course: _Course, parts: str | None = None, subject: str = "apd"):
    handler = ExportBundleHandler(course, course, course, course, course, course)
    return await handler.handle(ExportBundle(subject, parts))


class _IgnoringCase(_Course):
    def manifest(self, subject: str) -> Manifest | None:
        return Manifest("apd", "Algorithms", "t") if subject.casefold() == "apd" else None


async def test_a_bundle_carries_the_subjects_own_spelling(tmp_path):
    exported = await _export(_IgnoringCase(tmp_path), subject="APD")
    assert exported.file_name == "apd.groundly" == exported.path.name
    assert read_manifest(_entries(exported.path)["bundle.json"]).subject == "apd"


@pytest.mark.parametrize("damaged", ["../../other", "other", "", 7])
async def test_a_damaged_manifest_name_reaches_no_path_of_the_export(tmp_path, damaged):
    class Damaged(_Course):
        def manifest(self, subject: str) -> Manifest | None:
            return Manifest(damaged, "Algorithms", "t")

        async def course(self, subject: str) -> CourseFiles:
            assert subject == "apd"
            return await super().course(subject)

    exported = await _export(Damaged(tmp_path))
    assert exported.file_name == "apd.groundly"
    assert read_manifest(_entries(exported.path)["bundle.json"]).subject == "apd"


async def _info(course: _Course, parts: str | None = None):
    handler = GetExportInfoHandler(course, course, course)
    return await handler.handle(GetExportInfo("apd", parts))


def _entries(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as bundle:
        return {name: bundle.read(name) for name in bundle.namelist()}


async def test_a_bundle_lists_only_searchable_files(tmp_path):
    course = _Course(tmp_path, "a.pdf")
    course.add("failed.pdf", status="failed")
    course.add("skipped.pdf", status="skipped")
    course.add("gone.pdf", available=False)
    course.add("waiting.pdf", status=None)
    course.add("replaced.pdf", status=None, changed=True)
    summary = await _info(course)
    assert (summary.waiting, summary.failed) == (2, 1)
    assert [p.count for p in summary.parts[:2]] == [1, 1]
    exported = await _export(course)
    entries = _entries(exported.path)
    manifest = read_manifest(entries["bundle.json"])
    assert [f.relative_path for f in manifest.files] == ["a.pdf"]
    assert course.asked == [["a.pdf"]]
    assert [n for n in entries if n.startswith("materials/")] == ["materials/course/a.pdf"]


@pytest.mark.parametrize(
    ("names", "named"),
    [
        (("a\\b.pdf",), ["a\\\\b.pdf"]),
        (("Notes.pdf", "notes.pdf"), ["Notes.pdf", "notes.pdf"]),
    ],
)
async def test_a_subject_whose_file_names_import_would_refuse_is_not_exported(
    tmp_path, names, named
):
    course = _Course(tmp_path, "x.pdf")
    course.rows = [_material(name, b"x") for name in names]  # one disk may hold only one of two
    with pytest.raises(NotExportable) as refused:
        await _export(course)
    assert all(name in str(refused.value) for name in named)
    assert course.staging() == []


async def test_a_file_too_deep_for_import_is_refused_by_name_and_one_at_the_limit_is_not(
    tmp_path,
):
    course = _Course(tmp_path, "x.pdf")
    deepest = "/".join(["a"] * 63 + ["x.pdf"])  # 64 segments
    course.rows = [_material(deepest, b"x")]
    await _export(course, "index,map,questions")
    course.rows = [_material(f"a/{deepest}", b"x")]
    with pytest.raises(NotExportable, match=f"course/a/{deepest}"):
        await _export(course, "index,map,questions")


@pytest.mark.parametrize(
    ("rows", "named"),
    [
        pytest.param(
            [("course", n) for n in ("X.pdf", "x.pdf", "Y.pdf", "y.pdf")],
            ["course/X.pdf", "course/x.pdf", "course/Y.pdf", "course/y.pdf"],
            id="two clashing pairs",
        ),
        pytest.param(
            [("course", "a\\b.pdf"), ("course", ".c.pdf"), ("course", "dist/d.pdf")],
            ["a\\\\b.pdf", "course/.c.pdf", "course/dist/d.pdf"],
            id="several bad names",
        ),
        pytest.param(
            [("course", "unit"), ("Course", "unit/a.pdf"), ("Course", "unit/b.pdf")],
            ["course/unit'", "Course/unit/a.pdf", "Course/unit/b.pdf"],
            id="a file that is a folder of two",
        ),
        pytest.param(
            [("Notes", "a.pdf"), ("notes", "b.pdf"), ("Lab", "c.pdf"), ("lab", "d.pdf")],
            ["Notes/a.pdf", "notes/b.pdf", "Lab/c.pdf", "lab/d.pdf"],
            id="sources differing in case",
        ),
    ],
)
async def test_an_export_refused_for_names_names_every_offender(tmp_path, rows, named):
    course = _Course(tmp_path, "x.pdf")
    course.rows = [_material(name, b"x", source=source) for source, name in rows]
    with pytest.raises(NotExportable) as refused:
        await _export(course)
    assert all(name in str(refused.value) for name in named), refused.value


async def test_an_export_refused_for_names_names_up_to_ten(tmp_path):
    course = _Course(tmp_path, "x.pdf")
    course.rows = [_material(f"{n:02}\\x.pdf", b"x") for n in range(12)]
    with pytest.raises(NotExportable) as refused:
        await _export(course)
    cause = str(refused.value)
    assert "12 files" in cause and cause.count("course/") == 10
    assert course.staging() == []


async def test_evidence_import_would_refuse_is_not_exported(tmp_path):
    course = _Course(tmp_path)
    course.unexportable = ["course/a\\b.pdf"]
    with pytest.raises(NotExportable, match=r"a\\b\.pdf.*leave map out"):
        await _export(course)
    assert course.staging() == []


async def test_export_refuses_the_history_part(tmp_path):
    course = _Course(tmp_path)
    with pytest.raises(InvalidParts, match="unknown part 'progress'"):
        await _export(course, "materials,progress")
    assert course.staging() == [] and course.asked == []


async def test_an_export_without_index_never_calls_rag(tmp_path):
    course = _Course(tmp_path)
    exported = await _export(course, "materials")
    assert course.asked == [] and course.dumped == []
    assert read_manifest(_entries(exported.path)["bundle.json"]).pin is None


@pytest.mark.parametrize(("count", "start"), [(1, "1 file"), (3, "3 files"), (12, "12 files")])
async def test_an_index_that_lost_files_is_named(tmp_path, count, start):
    names = [f"f{n:02}.pdf" for n in range(count)]
    course = _Course(tmp_path, *names)
    course.stale = names
    with pytest.raises(SubjectStale) as refused:
        await _export(course)
    message = str(refused.value)
    assert message.startswith(
        f"the index no longer holds {start} of apd — run `groundly index apd`: "
    )
    assert [n for n in names if f"course/{n}" in message] == names[:10]
    assert course.staging() == []


@pytest.mark.parametrize("state", ["queued", "running"])
async def test_a_busy_subject_is_refused(tmp_path, state):
    course = _Course(tmp_path)
    course.job = ("apd", 7, state)
    with pytest.raises(SubjectBusy, match="7"):
        await _export(course)
    assert course.staging() == [] and course.asked == []


async def test_an_unknown_subject_is_not_found(tmp_path):
    course = _Course(tmp_path)
    with pytest.raises(SubjectNotFound):
        await _export(course, subject="nope")
    assert course.staging() == []


def _missing(course: _Course) -> None:
    (course.folder / "b.pdf").unlink()


def _unplugged(course: _Course) -> None:
    course.folder.rename(course.folder.with_name("away"))


def _changed(course: _Course) -> None:
    (course.folder / "b.pdf").write_bytes(b"content of b.pdf, edited")


def _same_size(course: _Course) -> None:
    (course.folder / "b.pdf").write_bytes(b"CONTENT OF B.PDF")


@pytest.mark.parametrize(
    ("break_it", "named", "cause"),
    [
        (_missing, ["b.pdf"], "missing: "),
        (_unplugged, ["a.pdf", "b.pdf", "c.pdf"], "its source is not available: "),
        (_changed, ["b.pdf"], "changed since it was indexed: "),
        (_same_size, ["b.pdf"], "changed since it was indexed: "),
    ],
)
async def test_a_missing_file_an_unplugged_source_and_a_changed_file_refuse_materials(
    tmp_path, break_it, named, cause
):
    course = _Course(tmp_path)
    break_it(course)
    with pytest.raises(MaterialsUnavailable) as refused:
        await _export(course)
    message = str(refused.value)
    assert "`groundly index apd`" in message and "`--parts`" in message
    assert f"{cause}course/{named[0]}" in message
    assert [n for n in ("a.pdf", "b.pdf", "c.pdf") if f"course/{n}" in message] == named
    assert course.staging() == []


@needs_pipes
async def test_a_named_pipe_in_place_of_a_course_file_refuses_materials(tmp_path):
    course = _Course(tmp_path)
    path = course.folder / "b.pdf"
    path.unlink()
    with (
        named_pipe(path) as waited,
        pytest.raises(MaterialsUnavailable, match=r"missing: course/b\.pdf"),
    ):
        await _export(course)
    assert not waited.is_set() and course.staging() == []


async def test_course_files_are_stored_and_data_files_compressed(tmp_path):
    course = _Course(tmp_path, "a.pdf", "scan.png", "notes.md")
    exported = await _export(course)
    with zipfile.ZipFile(exported.path) as bundle:
        kinds = {i.filename: i.compress_type for i in bundle.infolist()}
    stored = {name for name, kind in kinds.items() if kind == zipfile.ZIP_STORED}
    assert stored == {f"materials/course/{name}" for name in ("a.pdf", "scan.png", "notes.md")}
    assert {kinds[name] for name in kinds.keys() - stored} == {zipfile.ZIP_DEFLATED}


async def test_each_file_that_cannot_be_copied_is_listed_under_its_own_cause(tmp_path):
    course = _Course(tmp_path)
    _missing(course)
    (course.folder / "c.pdf").write_bytes(b"edited")
    with pytest.raises(MaterialsUnavailable) as refused:
        await _export(course)
    assert "missing: course/b.pdf; changed since it was indexed: course/c.pdf" in str(refused.value)


@pytest.mark.parametrize("break_it", [_missing, _unplugged, _changed])
async def test_the_same_three_are_exported_without_materials(tmp_path, break_it):
    course = _Course(tmp_path)
    break_it(course)
    exported = await _export(course, "index,map,questions")
    assert not any(n.startswith("materials/") for n in _entries(exported.path))


async def test_the_admission_is_released_before_materials_are_copied(tmp_path):
    course = _Course(tmp_path)
    await _export(course)
    assert course.locked_while_copying == [False]


async def test_a_full_disk_is_a_named_refusal_and_leaves_nothing(tmp_path):
    course = _Course(tmp_path)

    def full(*_args):
        raise OSError(28, "No space left on device", str(tmp_path))

    course.write = full  # pyrefly: ignore
    with pytest.raises(NotExportable, match="the disk is full") as refused:
        await _export(course)
    assert str(tmp_path) not in str(refused.value)
    assert course.staging() == []


async def test_a_cancelled_export_waits_for_the_copy_and_leaves_no_staging(tmp_path):
    course = _Course(tmp_path)
    started, release = threading.Event(), threading.Event()

    def slow(*args):
        started.set()
        release.wait(5)
        return ZipBundles().write(*args)

    course.write = slow  # pyrefly: ignore
    task = asyncio.create_task(_export(course))
    await asyncio.to_thread(started.wait, 5)
    task.cancel()
    await asyncio.sleep(0.05)
    assert course.staging() != []  # nothing is removed under the writing thread
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert course.staging() == []


async def test_the_manifest_matches_the_entries(tmp_path):
    course = _Course(tmp_path)
    exported = await _export(course)
    with zipfile.ZipFile(exported.path) as bundle:
        names = bundle.namelist()
        raw = json.loads(bundle.read("bundle.json"))
        assert names[0] == "bundle.json"
        listed = {e["path"]: (e["sha256"], e["size"]) for e in raw["entries"]} | {
            f"materials/{f['source']}/{f['relative_path']}": (f["sha256"], f["size"])
            for f in raw["files"]
        }
        assert listed == {
            name: (hashlib.sha256(bundle.read(name)).hexdigest(), bundle.getinfo(name).file_size)
            for name in names[1:]
        }
    assert (raw["passages"], raw["topics"], raw["questions"]) == (3, 2, 1)
    assert raw["title"] == "Algorithms"
    assert exported.file_name == "apd.groundly" and exported.size == exported.path.stat().st_size
    exported.close()
    assert course.staging() == []


async def test_info_answers_from_the_rows_alone(tmp_path):
    course = _Course(tmp_path)
    course.stale = ["b.pdf"]  # only preparing the bundle finds it
    summary = await _info(course)
    assert (summary.file_name, summary.subject) == ("apd.groundly", "apd")
    assert summary.sentence.startswith("this bundle contains everything indexed in apd")
    assert [(p.name, p.count) for p in summary.parts] == [
        ("materials", 3),
        ("index", 3),
        ("map", 2),
        ("questions", 1),
    ]
    assert [p.size for p in summary.parts] == [sum(m.size for m in course.rows), None, None, None]
    assert course.asked == [] and course.dumped == []
    assert not (course.home / "transfers").exists()


async def test_info_counts_no_map_it_was_not_asked_for(tmp_path):
    course = _Course(tmp_path)

    async def unread(_subject):
        raise AssertionError("the map was read")

    course.counts = unread  # pyrefly: ignore
    assert [p.name for p in (await _info(course, "materials,index")).parts] == [
        "materials",
        "index",
    ]


async def test_info_and_an_export_prepare_the_bundle_once(tmp_path):
    course = _Course(tmp_path)
    await _info(course)
    await _export(course)
    assert len(course.asked) == len(course.dumped) == 1


async def test_info_refuses_what_the_rows_already_show(tmp_path):
    course = _Course(tmp_path, "x.pdf")
    course.job = ("apd", 7, "running")
    with pytest.raises(SubjectBusy, match="7"):
        await _info(course)
    course.job = None
    course.rows = [_material("a\\b.pdf", b"x")]
    with pytest.raises(NotExportable):
        await _info(course)
    assert course.asked == [] and course.dumped == []


async def test_info_names_why_the_course_could_not_be_read(tmp_path):
    class Unreadable(_Course):
        def manifest(self, subject: str) -> Manifest | None:
            raise PermissionError(errno.EACCES, "Permission denied", str(tmp_path))

    with pytest.raises(NotExportable) as refusal:
        await _info(Unreadable(tmp_path))
    assert "the course could not be read: EACCES" in str(refusal.value)
    assert str(tmp_path) not in str(refusal.value)


async def test_the_sound_bundle_is_sound(tmp_path):
    """The fixture import's tests build on passes the manifest, map and index checks."""
    staged_home = tmp_path / "home/transfers/import-1"
    FileRegistry(staged_home).write_manifest(Manifest("apd", None, "t"))
    with zipfile.ZipFile(sound_bundle(tmp_path)) as bundle:
        manifest = read_manifest(bundle.read("bundle.json"))
        bundle.extractall(tmp_path / "data")
    database = SubjectDatabase(tmp_path / "home")
    counts = await BankTransfer(SqlTransferStore(database), SqlBankStore(database)).load(
        staged_home, "apd", tmp_path / "data", manifest.parts, "default"
    )
    assert counts == MapCounts(manifest.topics, manifest.questions)
    built = transfer.build_index(
        staged_home / "subjects/apd/representations/default/index.db",
        tmp_path / "data",
        tmp_path / "home/staging",
        RagTransferBuildRequest(
            operation="op-00001",
            home=str(staged_home),
            subject="apd",
            representation="default",
            folder=str(tmp_path / "data"),
            files=[RagIndexedFile(source=SOURCE, relative_path=PATH, sha256=SHA)],
            model=EMBEDDING_MODEL,
            revision=HF_REVISION,
            dimensions=EMBEDDING_DIM,
            kind="classic-rag",
        ),
        threading.Event(),
        PRESETS[0],
    )
    assert [f.chunks for f in built.files] == [manifest.passages]
    assert (tmp_path / "data/materials" / SOURCE / PATH).read_bytes() == FILE


async def test_the_bundle_is_gathered_under_the_admission(tmp_path):
    course = _Course(tmp_path)
    async with course.admission("apd"):
        export = asyncio.create_task(_export(course))
        await asyncio.sleep(0.2)
        course.job = ("apd", 3, "queued")  # queued by whoever holds the admission
    with pytest.raises(SubjectBusy):
        await export


async def test_the_citations_are_looked_up_under_the_admission(tmp_path):
    course = _Course(tmp_path)
    await _export(course)
    assert course.locked_while_looking == [True]


async def test_an_export_asks_for_the_courses_index(tmp_path):
    asked = []

    class ByLine(_Course):
        async def course(self, subject: str) -> CourseFiles:
            return CourseFiles("by-line", list(self.rows))

        async def export_passages(self, request) -> RagTransferExport:
            asked.append(request.representation)
            return await super().export_passages(request)

    exported = await _export(ByLine(tmp_path))
    assert asked == ["by-line"]
    assert read_manifest(_entries(exported.path)["bundle.json"]).representation == "by-line"


def _staged_bundle(tmp_path: Path) -> Exported:
    bundle = tmp_path / "apd.groundly"
    bundle.write_bytes(b"zip")
    return Exported(bundle, bundle.name, 3, bundle.unlink)


async def test_a_prepared_bundle_is_taken_once(tmp_path):
    prepared, exported = PreparedExports(), _staged_bundle(tmp_path)
    kept = prepared.keep(exported)
    assert (kept.file_name, kept.size) == ("apd.groundly", 3)
    with pytest.raises(ExportGone, match="share the course again"):
        prepared.take("unknown")
    assert prepared.take(kept.id) is exported
    with pytest.raises(ExportGone):
        prepared.take(kept.id)


async def test_a_prepared_bundle_nobody_took_is_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr(application, "KEEP_SECONDS", 0.05)
    prepared, exported = PreparedExports(), _staged_bundle(tmp_path)
    kept = prepared.keep(exported)
    for _ in range(100):
        if not exported.path.exists():
            break
        await asyncio.sleep(0.02)
    assert not exported.path.exists()
    with pytest.raises(ExportGone):
        prepared.take(kept.id)


async def test_a_taken_bundle_outlives_its_time(tmp_path, monkeypatch):
    monkeypatch.setattr(application, "KEEP_SECONDS", 0.05)
    prepared = PreparedExports()
    taken = prepared.take(prepared.keep(_staged_bundle(tmp_path)).id)
    await asyncio.sleep(0.2)
    assert taken.path.exists()
    taken.close()
    assert not taken.path.exists()


@pytest.mark.parametrize("parts", ["index,map", None])
async def test_a_stored_mark_is_in_every_bundle(tmp_path, parts):
    database = SubjectDatabase(tmp_path / "bank")
    FileRegistry(tmp_path / "bank").write_manifest(Manifest("apd", None, "t"))
    with database.engine("apd").begin() as conn:
        insert_material(conn, "a.pdf", SHA, source=SOURCE)
    passage = Passage("a" * 16, SOURCE, "a.pdf", SHA, 1, None, "a passage", 1.0)
    topic = PlannedTopic(None, "Big", "Big", (passage,), ())
    await PresentMaps(database).replace("apd", "default", [topic], ())
    with database.engine("apd").begin() as conn:
        conn.exec_driver_sql(f"INSERT INTO evidence_marks SELECT id, '{SHA}' FROM evidence")
    bank = BankTransfer(SqlTransferStore(database), SqlBankStore(database))

    class Marked(_Course):
        async def dump(self, subject: str, folder: Path, parts, marks=None) -> MapCounts:
            return await bank.dump(subject, folder, parts, marks)

    exported = await _export(Marked(tmp_path), parts)
    (line,) = _entries(exported.path)["map/evidence.jsonl"].splitlines()
    assert json.loads(line)["not_found_at"] == SHA


async def test_an_export_marks_citations_its_index_does_not_hold(tmp_path):
    database = SubjectDatabase(tmp_path / "bank")
    FileRegistry(tmp_path / "bank").write_manifest(Manifest("apd", None, "t"))
    with database.engine("apd").begin() as conn:
        insert_material(conn, "a.pdf", SHA, source=SOURCE)
    passage = Passage("a" * 16, SOURCE, "a.pdf", SHA, 1, None, "a passage", 1.0)
    topic = PlannedTopic(None, "Big", "Big", (passage,), ())
    await PresentMaps(database).replace("apd", "default", [topic], ())
    with database.engine("apd").begin() as conn:
        conn.exec_driver_sql("DELETE FROM evidence_handles")
    bank = BankTransfer(SqlTransferStore(database), SqlBankStore(database))

    class NotThere:
        async def find_citations(self, request):
            return [None] * len(request.citations)

    class Looked(_Course):
        async def dump(self, subject: str, folder: Path, parts, marks=None) -> MapCounts:
            return await bank.dump(subject, folder, parts, marks)

    def rows():
        with database.engine("apd").connect() as conn:
            names = conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type = 'table'")
            return {n: conn.exec_driver_sql(f"SELECT * FROM {n}").all() for (n,) in names.all()}

    course, before = Looked(tmp_path), rows()
    lookup = CitationLookup(SqlCitationStore(database), NotThere())
    handler = ExportBundleHandler(course, course, course, course, course, lookup)
    exported = await handler.handle(ExportBundle("apd", "index,map"))

    assert (exported.marked, exported.unread) == (1, 0)
    (line,) = _entries(exported.path)["map/evidence.jsonl"].splitlines()
    assert json.loads(line)["not_found_at"] == SHA
    assert rows() == before


@pytest.mark.parametrize("parts", ["materials", "materials,index"])
async def test_an_export_without_the_map_asks_nothing(tmp_path, parts):
    course = _Course(tmp_path)
    exported = await _export(course, parts)
    assert course.looked_up == []
    assert (exported.marked, exported.unread) == (0, 0)


@pytest.mark.parametrize(
    "error", [RagFailed("no answer"), RagUnavailable("down"), IndexNotBuilt("apd")]
)
async def test_a_failed_lookup_fails_the_export_and_leaves_no_file(tmp_path, error):
    class Failing(_Course):
        async def missing(self, subject: str, index: str) -> dict[str, str]:
            raise error

    course = Failing(tmp_path)
    with pytest.raises(type(error)) as raised:
        await _export(course)
    assert raised.value is error
    assert course.staging() == []
