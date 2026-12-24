import asyncio

import pytest
from groundly_server.infra.workers import RagUnavailable
from groundly_server.modules.subjects import (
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
from groundly_server.modules.subjects.adapters import FileRegistry
from groundly_server.modules.subjects.application import (
    ListSubjectsHandler,
    OutlineHandler,
    RemoveSubjectHandler,
    SetTitleHandler,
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
            material("corpus", "Labs/b.png", pages=1, available=False),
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
        ("b.png", False, 1, "indexed"),
    ]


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
    await store.save("demo", [material("corpus", "a.md")])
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


async def test_the_outline_names_the_subject_and_its_title(tmp_path):
    registry, store = FileRegistry(tmp_path / "home"), InMemorySubjectStore()
    subject(registry, tmp_path)
    await store.save("demo", [material("corpus", "Labs/a.md")])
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
