from dataclasses import replace

import pytest
from groundly_contracts.api import CourseOutline
from groundly_contracts.rag import (
    RagFileHeadings,
    RagHeading,
    RagHeadingsRequest,
    RagHeadingsResponse,
)
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import IndexNotBuilt, RagFailed, RagUnavailable
from groundly_server.modules.retrieval import GetHeadings, UnknownPath
from groundly_server.modules.retrieval.application import GetHeadingsHandler
from groundly_server.modules.retrieval.domain import HEADINGS_BUDGET
from groundly_server.modules.subjects import IndexChanged, Material, SubjectNotFound
from groundly_server.modules.subjects.adapters import SqlSubjectStore

from tests.server.test_handlers import World

SHA, OLD = "b" * 64, "a" * 64


class HeadingsRag:
    """Answers with every indexed file at or under the requested prefix."""

    def __init__(self):
        self.requests: list[RagHeadingsRequest] = []
        self.files: dict[str, RagFileHeadings] = {}

    def add(self, relative_path, sha256=SHA, heading="1 Processes"):
        self.files[relative_path] = RagFileHeadings(
            relative_path=relative_path,
            sha256=sha256,
            headings=[RagHeading(page=1, heading_path=heading)],
        )

    async def headings(self, request):
        self.requests.append(request)
        prefix = request.prefix
        return RagHeadingsResponse(
            files=[
                file
                for path, file in sorted(self.files.items())
                if prefix is None or path == prefix or path.startswith(f"{prefix}/")
            ]
        )


async def _demo(tmp_path, *paths, statuses=None, **unavailable):
    """Subject `demo` with one linked folder `corpus` whose recorded materials are `paths`;
    `statuses` maps a path to its indexing outcome (default `indexed`)."""
    statuses = statuses or {}
    (tmp_path / "corpus").mkdir()
    w = World(tmp_path, HeadingsRag())
    await w.link("demo", tmp_path / "corpus")
    await w.store.save(
        "demo",
        "default",
        [
            Material(
                "corpus",
                p,
                SHA,
                1,
                1,
                statuses.get(p, "indexed"),
                p not in unavailable,
                1,
                1,
                None,
                "now",
            )
            for p in (*paths, *unavailable)
        ],
    )
    return w


async def _headings(w, path, subject="demo"):
    return await GetHeadingsHandler(w.catalog, w.rag).handle(GetHeadings(subject, path))


@pytest.mark.parametrize(
    ("path", "prefix"),
    [("corpus", None), ("corpus/Lectures", "Lectures"), ("corpus/a #1 100%.md", "a #1 100%.md")],
)
async def test_an_outline_path_reaches_rag_as_source_and_prefix(tmp_path, path, prefix):
    w = await _demo(tmp_path, "Lectures/01.pdf", "a #1 100%.md")
    for relative_path in ("Lectures/01.pdf", "a #1 100%.md"):
        w.rag.add(relative_path)
    result = await _headings(w, path)
    assert w.rag.requests == [
        RagHeadingsRequest(representation="default", subject="demo", source="corpus", prefix=prefix)
    ]
    assert result.files and all(f.path.startswith(path) for f in result.files)
    assert all(f.path.startswith("corpus/") for f in result.files)
    assert result.files[0].headings[0].heading_path == "1 Processes"
    assert result.omitted == [] and result.not_indexed == [] and not result.truncated


@pytest.mark.parametrize(
    "path",
    [
        "corpus/nope",
        "",
        "corpus/",
        "corpus/../x",
        "corpus/Lect",
        "corpus/Lectures/",
        "nope",
        "nope/Lectures",
    ],
)
async def test_an_unknown_path_is_named_and_never_reaches_rag(tmp_path, path):
    w = await _demo(tmp_path, "Lectures/01.pdf")
    with pytest.raises(UnknownPath) as exc:
        await _headings(w, path)
    assert str(exc.value) == (
        f"demo has no source, folder or file at {path} — call outline for its files"
    )
    assert w.rag.requests == []


async def test_an_unknown_subject_is_named(tmp_path):
    w = await _demo(tmp_path)
    with pytest.raises(SubjectNotFound):
        await _headings(w, "corpus", subject="nope")


async def test_only_searchable_files_at_their_revision_are_listed(tmp_path):
    w = await _demo(tmp_path, "kept.md", "edited.md", **{"deleted.md": True})
    w.rag.add("kept.md")
    w.rag.add("edited.md", sha256=OLD)
    w.rag.add("deleted.md")
    w.rag.add("unknown.md")
    result = await _headings(w, "corpus")
    assert [f.path for f in result.files] == ["corpus/kept.md"]
    assert result.not_indexed == ["corpus/edited.md"]


async def test_a_file_on_an_unplugged_source_is_listed(tmp_path):
    w = await _demo(tmp_path, "a.md")
    w.rag.add("a.md")
    (tmp_path / "corpus").rmdir()
    assert [f.path for f in (await _headings(w, "corpus")).files] == ["corpus/a.md"]


async def test_headings_stop_at_the_budget_and_name_the_rest(tmp_path):
    w = await _demo(tmp_path, "a.md", "b.md", "c.md")
    for name in ("a.md", "b.md", "c.md"):
        w.rag.add(name, heading="h" * 25_000)
    first = await _headings(w, "corpus")
    assert not first.truncated
    assert [f.path for f in first.files] == ["corpus/a.md"]
    assert first.omitted == ["corpus/b.md", "corpus/c.md"]
    for path in first.omitted:
        rest = await _headings(w, path)
        assert [f.path for f in rest.files] == [path]
        assert rest.omitted == []
    w.rag.add("a.md", heading="h" * (HEADINGS_BUDGET + 1))
    whole = await _headings(w, "corpus/a.md")
    assert [f.path for f in whole.files] == ["corpus/a.md"]
    assert whole.omitted == []


async def test_found_files_without_text_are_named(tmp_path):
    statuses = {"b-failed.md": "failed", "a-skipped.md": "skipped", "new.md": None}
    w = await _demo(
        tmp_path,
        *statuses,
        "c-lost.md",
        "kept.md",
        "Other/x.md",
        statuses=statuses,
        **{"gone.md": True},
    )
    # The index still holds text of files that are not searchable.
    for name in ("b-failed.md", "new.md", "gone.md", "kept.md"):
        w.rag.add(name)
    result = await _headings(w, "corpus")
    assert [f.path for f in result.files] == ["corpus/kept.md"]
    assert result.not_indexed == [
        "corpus/Other/x.md",
        "corpus/a-skipped.md",
        "corpus/b-failed.md",
        "corpus/c-lost.md",
        "corpus/new.md",
    ]
    assert not result.truncated
    only = await _headings(w, "corpus/Other")
    assert only.not_indexed == ["corpus/Other/x.md"]


async def test_a_path_whose_files_all_wait_never_asks_rag(tmp_path):
    statuses = {"Lab/a.md": None, "Lab/b.md": "failed"}
    w = await _demo(tmp_path, *statuses, "kept.md", statuses=statuses)
    result = await _headings(w, "corpus/Lab")
    assert (result.files, result.omitted) == ([], [])
    assert result.not_indexed == ["corpus/Lab/a.md", "corpus/Lab/b.md"]
    assert w.rag.requests == []


@pytest.mark.parametrize(
    "change",
    [{"sha256": OLD, "status": None}, {"sha256": OLD}],
    ids=["waiting", "indexed again"],
)
async def test_headings_of_a_file_that_changed_meanwhile_are_not_returned(tmp_path, change):
    w = await _demo(tmp_path, "a.md", "b.md")
    w.rag.add("a.md")
    w.rag.add("b.md")
    answer = w.rag.headings

    async def scanned_meanwhile(request):
        row = next(
            m for m in await w.store.materials("demo", "default") if m.relative_path == "a.md"
        )
        await w.store.save("demo", "default", [replace(row, **change)])
        return await answer(request)

    w.rag.headings = scanned_meanwhile
    result = await _headings(w, "corpus")
    assert [f.path for f in result.files] == ["corpus/b.md"]
    assert result.not_indexed == ["corpus/a.md"]


@pytest.mark.parametrize("path", ["corpus", "corpus/Lab", "corpus/Lab/gone.md"])
async def test_a_path_without_a_found_file_is_unknown(tmp_path, path):
    w = await _demo(tmp_path, **{"Lab/gone.md": True})
    w.rag.add("Lab/gone.md")
    with pytest.raises(UnknownPath):
        await _headings(w, path)
    assert w.rag.requests == []


async def test_a_file_on_an_unplugged_source_that_the_index_lacks_is_listed(tmp_path):
    w = await _demo(tmp_path, "a.md")
    (tmp_path / "corpus").rmdir()
    assert (await _headings(w, "corpus")).not_indexed == ["corpus/a.md"]


async def test_the_reply_stays_under_40000_characters(tmp_path):
    names = [f"{'d' * 110}-{i:03}.md" for i in range(400)]
    lacking = [f"{'l' * 110}-{i:03}.md" for i in range(400)]
    w = await _demo(tmp_path, *names, *lacking)
    for name in names:
        w.rag.add(name, heading="h" * 400)
    result = await _headings(w, "corpus")
    reply = CourseOutline(
        subject="demo",
        title=None,
        sources=None,
        topics=None,
        headings=result.files,
        omitted=result.omitted,
        not_indexed=result.not_indexed,
        truncated=result.truncated,
    )
    assert len(reply.model_dump_json()) < 40_000
    assert result.truncated and result.not_indexed == []
    assert (
        result.omitted == [f"corpus/{n}" for n in names[len(result.files) :]][: len(result.omitted)]
    )


async def test_a_file_larger_than_the_budget_comes_whole(tmp_path):
    names = [f"{'n' * 110}-{i:03}.md" for i in range(100)]
    w = await _demo(tmp_path, *names)
    for i, name in enumerate(names):
        w.rag.add(name, heading="h" * (HEADINGS_BUDGET + 1) if i == 0 else "x")
    result = await _headings(w, "corpus")
    assert [f.path for f in result.files] == [f"corpus/{names[0]}"]
    assert result.omitted and result.truncated


async def test_an_unlisted_source_is_listed_until_the_next_scan(tmp_path):
    w = await _demo(tmp_path, "a.md")
    w.rag.add("a.md")
    (tmp_path / "home" / "subjects" / "demo" / "sources.toml").write_text("")
    assert [f.path for f in (await _headings(w, "corpus")).files] == ["corpus/a.md"]


async def _sql_headings_demo(tmp_path):
    (tmp_path / "corpus").mkdir()
    store = SqlSubjectStore(SubjectDatabase(tmp_path / "home"))
    w = World(tmp_path, HeadingsRag(), store=store)
    await w.link("demo", tmp_path / "corpus")
    m = Material("corpus", "a.md", SHA, 1, 1, "indexed", True, 1, 1, None, "now")
    for name, title in (("default", "Standard"), ("by-line", "By line")):
        await store.record_scan("demo", name, title, [replace(m, status=None)], set())
        await store.save("demo", name, [m])
    w.rag.add("a.md")
    return w


@pytest.mark.parametrize("moment", ["step1-ok", "step2-404", "step2-failed", "step3"])
async def test_headings_whose_index_is_deleted_says_so(tmp_path, moment):
    w = await _sql_headings_demo(tmp_path)
    answer = w.rag.headings

    async def delete_during(request):
        await w.store.switch("demo", "by-line")
        await w.store.begin_delete("demo", "default")
        if moment == "step3":
            await w.store.finish_delete("demo", "default")
        if moment == "step2-404":
            raise IndexNotBuilt("demo")
        if moment == "step2-failed":
            raise RagFailed("corrupt")
        return await answer(request)

    w.rag.headings = delete_during
    with pytest.raises(IndexChanged) as exc:
        await _headings(w, "corpus")
    assert "changed meanwhile" in str(exc.value)
    assert "index it with" not in str(exc.value)


async def test_a_switch_meanwhile_changes_nothing_for_headings(tmp_path):
    w = await _sql_headings_demo(tmp_path)
    baseline = await _headings(w, "corpus")
    answer = w.rag.headings

    async def switch_during(request):
        await w.store.switch("demo", "by-line")
        return await answer(request)

    w.rag.headings = switch_during
    result = await _headings(w, "corpus")
    assert result == baseline and w.rag.requests[-1].representation == "default"


@pytest.mark.parametrize("error", [IndexNotBuilt("demo"), RagFailed("bad"), RagUnavailable("down")])
async def test_other_failures_keep_their_cause_in_headings(tmp_path, error):
    w = await _sql_headings_demo(tmp_path)

    async def fail(_request):
        raise error

    w.rag.headings = fail
    with pytest.raises(type(error)) as exc:
        await _headings(w, "corpus")
    assert str(exc.value) == str(error)
