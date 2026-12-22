from pathlib import Path

import httpx
from dishka import make_async_container
from groundly_server.container import providers
from groundly_server.modules.indexing.ports import SourceCatalog
from groundly_server.modules.jobs.ports import SubjectGate
from groundly_server.modules.retrieval.ports import MaterialCatalog
from groundly_server.modules.subjects import Material, Source
from groundly_server.modules.subjects.adapters import FileRegistry
from groundly_server.modules.subjects.application import SubjectCatalog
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

    await catalog.save("demo", [_material("course", "notes.md")])
    assert [(m.source, m.relative_path, m.available) for m in await catalog.materials("demo")] == [
        ("course", "notes.md", True)
    ]

    await catalog.set_available("demo", [("course", "notes.md")], False)
    assert [(m.source, m.relative_path, m.available) for m in await catalog.materials("demo")] == [
        ("course", "notes.md", False)
    ]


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
