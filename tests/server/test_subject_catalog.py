from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from dishka import make_async_container
from groundly_server.container import providers
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.modules.indexing.ports import SourceCatalog
from groundly_server.modules.jobs.ports import SubjectGate
from groundly_server.modules.retrieval.ports import MaterialCatalog
from groundly_server.modules.subjects import (
    FolderOverlapsHome,
    Imported,
    Manifest,
    Material,
    Source,
    SourceIsCopied,
    SourceIsLinked,
    SourceNameTaken,
    SourceNested,
)
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from groundly_server.modules.subjects.application import LinkResult, SubjectCatalog
from groundly_server.settings import Settings

from tests.server.fakes import InMemorySubjectStore
from tests.worker import FixedWorker, no_agents


def _material(source: str, path: str) -> Material:
    return Material(
        source=source,
        relative_path=path,
        sha256="x",
        size=1,
        mtime_ns=1,
        status="indexed",
        available=True,
        pages=1,
        chunks=1,
        error=None,
        indexed_at="t",
    )


async def test_subject_catalog_reports_existence_and_availability(tmp_path: Path) -> None:
    registry = FileRegistry(tmp_path / "home")
    catalog = SubjectCatalog(registry, InMemorySubjectStore())
    course = tmp_path / "course"
    course.mkdir()
    link = catalog.link("demo", course, None)

    assert link.source == "course" and link.created is True
    assert catalog.exists("demo") is True
    assert catalog.exists("nope") is False
    assert await catalog.source_availability("demo") == {"course": True}
    assert await catalog.source_presence(catalog.sources("demo")) == {
        Source("course", course.resolve()): True
    }

    course.rename(tmp_path / "moved")
    assert await catalog.source_availability("demo") == {"course": False}
    assert await catalog.source_presence(catalog.sources("demo")) == {
        Source("course", course.resolve()): False
    }


async def test_subject_catalog_delegates_sources_and_materials(tmp_path: Path) -> None:
    registry = FileRegistry(tmp_path / "home")
    catalog = SubjectCatalog(registry, InMemorySubjectStore())
    course = tmp_path / "course"
    course.mkdir()
    first = catalog.link("demo", course, None)
    second = catalog.link("demo", course, None)

    assert (first.source, first.created) == ("course", True)
    assert (second.source, second.created) == ("course", False)
    assert catalog.sources("demo") == [Source("course", course.resolve())]

    await catalog.save("demo", "default", [_material("course", "notes.md")])
    assert [
        (m.source, m.relative_path, m.available) for m in await catalog.materials("demo", "default")
    ] == [("course", "notes.md", True)]

    gone = replace(_material("course", "notes.md"), available=False)
    await catalog.record_scan("demo", "default", "Standard", [gone], [])
    assert [
        (m.source, m.relative_path, m.available) for m in await catalog.materials("demo", "default")
    ] == [("course", "notes.md", False)]


async def test_container_provides_same_app_scoped_catalog_for_all_three_ports(
    tmp_path: Path,
) -> None:
    container = make_async_container(
        *providers(Settings(home=tmp_path / "home"), FixedWorker(httpx.AsyncClient()), *no_agents())
    )
    try:
        material_catalog = await container.get(MaterialCatalog)
        source_catalog = await container.get(SourceCatalog)
        subject_gate = await container.get(SubjectGate)
        assert isinstance(material_catalog, SubjectCatalog)
        assert material_catalog is source_catalog is subject_gate
    finally:
        await container.close()


def _catalog(tmp_path: Path) -> SubjectCatalog:
    return SubjectCatalog(FileRegistry(tmp_path / "home"), InMemorySubjectStore())


def _folder(tmp_path: Path, relative: str) -> Path:
    folder = tmp_path / relative
    folder.mkdir(parents=True)
    return folder


def test_copying_a_new_folder_records_a_copied_source(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)

    link = catalog.link("demo", _folder(tmp_path, "course"), None, copy=True)

    assert link == LinkResult("course", created=True)
    subject = tmp_path.resolve() / "home/subjects/demo"
    assert catalog.sources("demo") == [Source("course", subject / "materials/course", "copied")]
    assert not (subject / "materials").exists()


def test_copying_again_returns_the_same_source(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    course = _folder(tmp_path, "course")
    catalog.link("demo", course, None, copy=True)

    again = catalog.link("demo", course, None, copy=True)
    moved = catalog.link("demo", _folder(tmp_path, "elsewhere"), "course", copy=True)

    assert again == moved == LinkResult("course", created=False)
    assert [s.name for s in catalog.sources("demo")] == ["course"]


def test_a_mode_change_is_refused_both_ways(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    linked = _folder(tmp_path, "lectures")
    copied = _folder(tmp_path, "a/notes")
    catalog.link("demo", linked, None)
    catalog.link("demo", copied, None, copy=True)
    record = tmp_path / "home/subjects/demo/sources.toml"
    before = record.read_bytes()

    with pytest.raises(SourceIsLinked, match="lectures is a linked folder"):
        catalog.link("demo", linked, None, copy=True)
    with pytest.raises(SourceIsLinked):
        catalog.link("demo", _folder(tmp_path, "other"), "lectures", copy=True)
    for folder, name in [
        (_folder(tmp_path, "b/notes"), None),  # derived
        (_folder(tmp_path, "c"), "notes"),  # given
        (linked, "notes"),  # given, for a folder already linked
    ]:
        with pytest.raises(SourceIsCopied, match="notes is a copied source.*--copy --name notes`"):
            catalog.link("demo", folder, name)

    assert record.read_bytes() == before


def test_relinking_a_folder_whose_derived_name_is_a_copy_returns_it(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    linked = _folder(tmp_path, "a/notes")
    catalog.link("demo", linked, "lectures")
    catalog.link("demo", _folder(tmp_path, "b/notes"), None, copy=True)

    assert catalog.link("demo", linked, None) == LinkResult("lectures", created=False)


def test_a_copy_that_nests_with_a_linked_folder_is_refused(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    catalog.link("demo", _folder(tmp_path, "course"), None)

    with pytest.raises(SourceNested):
        catalog.link("demo", _folder(tmp_path, "course/labs"), None, copy=True)


def test_a_copy_from_inside_the_home_is_refused(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)

    with pytest.raises(FolderOverlapsHome):
        catalog.link("demo", _folder(tmp_path, "home/inside"), None, copy=True)

    assert not catalog.exists("demo")


def test_two_copies_whose_names_differ_only_in_case_are_refused(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    catalog.link("demo", _folder(tmp_path, "a"), "Notes", copy=True)

    with pytest.raises(SourceNameTaken):
        catalog.link("demo", _folder(tmp_path, "b"), "notes", copy=True)

    assert catalog.link("demo", _folder(tmp_path, "c"), "notes").created is True


async def test_a_copied_source_without_its_folder_is_unavailable(tmp_path: Path) -> None:
    catalog = _catalog(tmp_path)
    catalog.link("demo", _folder(tmp_path, "course"), None, copy=True)
    assert await catalog.source_availability("demo") == {"course": False}

    (tmp_path / "home/subjects/demo/materials/course").mkdir(parents=True)

    assert await catalog.source_availability("demo") == {"course": True}


async def test_a_staged_subject_reads_back_through_the_ordinary_catalog_once_placed(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    registry = FileRegistry(home)
    catalog = SubjectCatalog(registry, SqlSubjectStore(SubjectDatabase(home)))
    note = Imported("2026-12-01T10:00:00+00:00", "2.0.0")
    manifest = Manifest("demo", "OS", "2026-12-22T00:00:00+00:00", imported=note)
    staged = catalog.transfer("import")

    folder = catalog.stage(staged, manifest, ["lab", "curs"])
    rows = [_material("curs", "a.pdf")]
    await catalog.stage_materials(staged, "demo", "default", "Standard", rows, mapped=False)
    assert folder == staged / "subjects" / "demo" and not catalog.exists("demo")
    await catalog.place(staged, "demo", False)

    assert catalog.manifest("demo") == manifest and catalog.leftover("demo") is None
    assert [(s.name, s.mode, s.path) for s in catalog.sources("demo")] == [
        ("lab", "copied", registry.copy_path("demo", "lab")),
        ("curs", "copied", registry.copy_path("demo", "curs")),
    ]
    rows = await catalog.materials("demo", "default")
    assert [replace(m, id=None) for m in rows] == [_material("curs", "a.pdf")]


async def test_a_staged_subject_without_rows_has_no_subject_db(tmp_path: Path) -> None:
    home = tmp_path / "home"
    catalog = SubjectCatalog(FileRegistry(home), SqlSubjectStore(SubjectDatabase(home)))
    staged = catalog.transfer("import")
    folder = catalog.stage(staged, Manifest("demo", None, "t"), [])
    await catalog.stage_materials(staged, "demo", "default", "Standard", [], mapped=False)
    assert not (folder / "subject.db").exists()


async def test_subject_catalog_passes_reread_drop_removed_and_records(tmp_path: Path) -> None:
    home = tmp_path / "home"
    registry = FileRegistry(home)
    registry.write_manifest(Manifest("demo", None, "t"))
    catalog = SubjectCatalog(registry, SqlSubjectStore(SubjectDatabase(home)))

    assert not await catalog.records("demo", "default")
    assert not await catalog.records("missing", "default")

    await catalog.record_scan(
        "demo", "default", "Standard", [_material("a", "x.pdf")], [("a", "x.pdf", "x")]
    )
    assert await catalog.records("demo", "default")
    assert not await catalog.records("demo", "by-line")

    course = await catalog.course("demo")
    assert [m.relative_path for m in await catalog.reread("demo", course)] == ["x.pdf"]

    await catalog.drop_removed("demo", [("a", "x.pdf")])
    assert [m.status for m in await catalog.materials("demo", "default")] == [None]
