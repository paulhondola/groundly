import os
import re
import shutil

import pytest
from groundly_contracts.rag import RagFileOutcome, RagHit, RagIndexDone, RagSearchResponse
from groundly_server.modules.indexing import (
    IndexSources,
    IndexSourcesHandler,
    SourceIndexer,
    UnknownSource,
)
from groundly_server.modules.retrieval import RagFailed, Search, SearchHandler, citation_uri
from groundly_server.modules.subjects import (
    InvalidSubjectName,
    LeftoverSubjectData,
    LinkResult,
    LinkSource,
    LinkSourceHandler,
    NotAFolder,
    SubjectNotFound,
)
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore

from tests.server.fakes import InMemorySubjectStore


class FakeRag:
    """Streams one outcome per sent file, then the done line; `events` replaces that stream."""

    def __init__(self, fail=(), events=None):
        self.requests = []
        self.fail = set(fail)
        self.events = events

    async def index(self, request):
        self.requests.append(request)
        if self.events is not None:
            for event in self.events:
                yield event
            return
        for f in request.files:
            yield RagFileOutcome(
                source=f.source,
                relative_path=f.relative_path,
                status="failed" if f.relative_path in self.fail else "indexed",
                pages=3,
                chunks=4,
                error="broken" if f.relative_path in self.fail else None,
            )
        yield RagIndexDone(done=True, cancelled=False)

    async def health(self):
        return True

    async def search(self, request):
        return RagSearchResponse(
            hits=[
                RagHit(
                    source="corpus",
                    relative_path="Lectures/01 processes.pdf",
                    page=3,
                    heading_path="1.2 Deadlock",
                    text="circular wait",
                    score=0.9,
                )
            ]
        )


class World:
    def __init__(self, tmp_path, rag=None, store=None):
        self.registry = FileRegistry(tmp_path / "home")
        self.store = store or InMemorySubjectStore()
        self.rag = rag or FakeRag()

    async def link(self, subject, folder, name=None) -> LinkResult:
        return await LinkSourceHandler(self.registry).handle(LinkSource(subject, str(folder), name))

    async def index(self, subject, sources=None):
        indexer = SourceIndexer(self.registry, self.store, self.rag)
        return await IndexSourcesHandler(indexer).handle(IndexSources(subject, sources))

    async def link_and_index(self, subject, folder, name=None):
        link = await self.link(subject, folder, name)
        return await self.index(subject, (link.source,))


def _statuses(result):
    return {f.relative_path: f.status for f in result.files}


def _indexed(relative_path):
    return RagFileOutcome(
        source="corpus",
        relative_path=relative_path,
        status="indexed",
        pages=1,
        chunks=1,
        error=None,
    )


def _two_files(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    for name in ("a.md", "b.md"):
        (corpus / name).write_text(name)
    return corpus


async def test_an_outcome_for_a_file_that_was_not_sent_is_refused_by_name(tmp_path):
    rag = FakeRag(events=[_indexed("ghost.md"), RagIndexDone(done=True, cancelled=False)])
    with pytest.raises(RagFailed, match="corpus/ghost.md"):
        await World(tmp_path, rag).link_and_index("os", _two_files(tmp_path))


async def test_a_sent_file_with_no_outcome_fails_when_the_run_finished(tmp_path):
    rag = FakeRag(events=[_indexed("a.md"), RagIndexDone(done=True, cancelled=False)])
    result = await World(tmp_path, rag).link_and_index("os", _two_files(tmp_path))
    b = next(f for f in result.files if f.relative_path == "b.md")
    assert _statuses(result) == {"a.md": "indexed", "b.md": "failed"}
    assert b.error == "the RAG service returned no outcome for this file"


async def test_a_cancelled_run_reports_only_the_files_it_processed(tmp_path):
    rag = FakeRag(events=[_indexed("a.md"), RagIndexDone(done=True, cancelled=True)])
    result = await World(tmp_path, rag).link_and_index("os", _two_files(tmp_path))
    assert _statuses(result) == {"a.md": "indexed"}


async def test_reindex_sends_only_new_modified_and_failed_files(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    for name in ("a.md", "b.md", "c.md"):
        (corpus / name).write_text(name)
    w = World(tmp_path, FakeRag(fail={"c.md"}))
    first = await w.link_and_index("os", corpus)
    assert _statuses(first) == {"a.md": "indexed", "b.md": "indexed", "c.md": "failed"}
    w.rag.fail.clear()
    (corpus / "b.md").write_text("b, edited")
    os.utime(corpus / "b.md", ns=(1, 1))
    result = await w.index("os")
    assert [f.relative_path for f in w.rag.requests[1].files] == ["b.md", "c.md"]
    assert _statuses(result) == {"a.md": "unchanged", "b.md": "indexed", "c.md": "indexed"}
    assert {f.source for f in result.files} == {"corpus"}
    assert w.store.rows["os"][("corpus", "b.md")].mtime_ns == 1


@pytest.mark.parametrize("sql", [False, True], ids=["memory", "sql"])
async def test_a_deleted_file_is_missing_and_kept_then_returns(tmp_path, sql):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "a.md").write_text("a")
    (corpus / "b.md").write_text("b")
    w = World(tmp_path, store=SqlSubjectStore(tmp_path / "home") if sql else None)

    async def b_available():
        rows = {m.relative_path: m for m in await w.store.materials("os")}
        return rows["b.md"].available

    await w.link_and_index("os", corpus)
    (corpus / "b.md").unlink()
    result = await w.index("os")
    assert _statuses(result) == {"a.md": "unchanged", "b.md": "missing"}
    assert await b_available() is False
    assert len(w.rag.requests) == 1  # nothing new to send
    (corpus / "b.md").write_text("b")
    result = await w.index("os")
    assert _statuses(result)["b.md"] == "returned"
    assert await b_available() is True
    assert len(w.rag.requests) == 1
    assert _statuses(await w.index("os", ("corpus", "corpus")))["b.md"] == "unchanged"


async def test_a_file_path_is_refused_with_its_folder_named(tmp_path):
    (tmp_path / "x.md").write_text("x")
    w = World(tmp_path)
    with pytest.raises(NotAFolder, match=re.escape(f"groundly index os {tmp_path}")):
        await w.link("os", tmp_path / "x.md")
    assert not (tmp_path / "home" / "subjects" / "os").exists()


async def test_linking_the_same_folder_through_a_symlink_reuses_the_source(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (tmp_path / "alias").symlink_to(corpus)
    w = World(tmp_path)
    assert await w.link("os", corpus) == LinkResult("corpus", created=True)
    assert await w.link("os", tmp_path / "alias", name="other") == LinkResult(
        "corpus", created=False
    )
    assert [s.name for s in w.registry.sources("os")] == ["corpus"]


async def test_two_sources_with_a_readme_each_are_both_indexed(tmp_path):
    w = World(tmp_path)
    for lab in ("lab1", "lab2"):
        (tmp_path / lab).mkdir()
        (tmp_path / lab / "README.md").write_text(lab)
        await w.link("os", tmp_path / lab)
    result = await w.index("os")
    assert [(f.source, f.relative_path, f.status) for f in result.files] == [
        ("lab1", "README.md", "indexed"),
        ("lab2", "README.md", "indexed"),
    ]
    assert set(w.store.rows["os"]) == {("lab1", "README.md"), ("lab2", "README.md")}


async def test_leftover_phase_1_data_is_refused(tmp_path):
    (tmp_path / "home" / "subjects" / "os").mkdir(parents=True)
    (tmp_path / "home" / "subjects" / "os" / "subject.db").write_bytes(b"")
    (tmp_path / "corpus").mkdir()
    with pytest.raises(LeftoverSubjectData, match=re.escape(str(tmp_path / "home"))):
        await World(tmp_path).link("os", tmp_path / "corpus")


async def test_an_unknown_source_names_the_subjects_sources(tmp_path):
    (tmp_path / "corpus").mkdir()
    w = World(tmp_path)
    await w.link("os", tmp_path / "corpus")
    with pytest.raises(UnknownSource, match="no source named labs in os — its sources: corpus"):
        await w.index("os", ("labs",))


async def test_indexing_a_subject_without_a_manifest_names_how_to_create_it(tmp_path):
    with pytest.raises(SubjectNotFound, match="groundly index os <folder>"):
        await World(tmp_path).index("os")


async def test_an_unplugged_source_is_unavailable_and_nothing_goes_missing(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "a.md").write_text("a")
    w = World(tmp_path)
    await w.link_and_index("os", corpus)
    corpus.rename(tmp_path / "unplugged")
    result = await w.index("os")
    assert result.unavailable_sources == ["corpus"] and result.files == []
    assert w.store.rows["os"][("corpus", "a.md")].available is True


async def test_symlinks_unreadable_files_and_unlisted_folders_are_reported(tmp_path):
    corpus = tmp_path / "corpus"
    (corpus / "locked").mkdir(parents=True)
    (corpus / "ok.md").write_text("ok")
    (corpus / "secret.md").write_text("s")
    (corpus / "link.md").symlink_to(corpus / "ok.md")
    w = World(tmp_path)
    (corpus / "secret.md").chmod(0)
    (corpus / "locked").chmod(0)
    try:
        result = await w.link_and_index("os", corpus)
    finally:
        (corpus / "secret.md").chmod(0o600)
        (corpus / "locked").chmod(0o700)
    by_path = {f.relative_path: f for f in result.files}
    assert (by_path["link.md"].status, by_path["link.md"].error) == (
        "skipped",
        "symlink — not followed",
    )
    assert (by_path["locked"].status, by_path["locked"].error) == (
        "failed",
        "cannot list folder — check its permissions",
    )
    assert by_path["secret.md"].status == "failed"
    assert by_path["secret.md"].error.startswith("cannot read:")
    assert [f.relative_path for f in w.rag.requests[0].files] == ["ok.md"]


async def _indexed_demo(tmp_path):
    corpus = tmp_path / "corpus"
    (corpus / "Lectures").mkdir(parents=True)
    (corpus / "Lectures" / "01 processes.pdf").write_text("x")
    w = World(tmp_path)
    await w.link_and_index("demo", corpus)
    return w, corpus


async def _search(w):
    return await SearchHandler(w.registry, w.store, FakeRag()).handle(Search("demo", "deadlock"))


async def test_search_builds_the_citation_from_source_and_path(tmp_path):
    w, _ = await _indexed_demo(tmp_path)
    hit = (await _search(w)).hits[0]
    assert hit.uri == "groundly://demo/corpus/Lectures/01%20processes.pdf#page=3"
    assert (hit.source, hit.available) == ("corpus", True)


def test_citation_omits_the_fragment_without_a_page():
    assert (
        citation_uri("demo", "corpus", "Labs/README.md", None)
        == "groundly://demo/corpus/Labs/README.md"
    )


async def test_hits_from_a_missing_file_are_unavailable(tmp_path):
    w, corpus = await _indexed_demo(tmp_path)
    (corpus / "Lectures" / "01 processes.pdf").unlink()
    await w.index("demo")
    assert (await _search(w)).hits[0].available is False


async def test_hits_from_an_unplugged_source_are_unavailable(tmp_path):
    w, corpus = await _indexed_demo(tmp_path)
    shutil.rmtree(corpus)
    assert (await _search(w)).hits[0].available is False


async def test_hits_from_an_unlisted_source_are_unavailable(tmp_path):
    w, _ = await _indexed_demo(tmp_path)
    (tmp_path / "home" / "subjects" / "demo" / "sources.toml").write_text("")
    assert (await _search(w)).hits[0].available is False


@pytest.mark.parametrize("name", ["../x", "a/b", "", "-x", "x\n"])
async def test_bad_subject_names_are_refused_before_any_io(name, tmp_path):
    w = World(tmp_path)
    with pytest.raises(InvalidSubjectName):
        await SearchHandler(w.registry, w.store, FakeRag()).handle(Search(name, "q"))
    with pytest.raises(InvalidSubjectName):
        await w.link(name, tmp_path)
    assert not (tmp_path / "home").exists()


async def test_search_of_an_unknown_subject_names_how_to_create_it(tmp_path):
    w = World(tmp_path)
    with pytest.raises(SubjectNotFound, match="index it first: groundly index demo <folder>"):
        await SearchHandler(w.registry, w.store, FakeRag()).handle(Search("demo", "q"))
