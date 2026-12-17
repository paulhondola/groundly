import pytest
from groundly_contracts.api import CourseOutline
from groundly_contracts.rag import (
    RagFileHeadings,
    RagHeading,
    RagHeadingsRequest,
    RagHeadingsResponse,
)
from groundly_server.modules.retrieval import GetHeadings, UnknownPath
from groundly_server.modules.retrieval.application import GetHeadingsHandler
from groundly_server.modules.retrieval.domain import HEADINGS_BUDGET
from groundly_server.modules.subjects import Material, SubjectNotFound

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
    assert w.rag.requests == [RagHeadingsRequest(subject="demo", source="corpus", prefix=prefix)]
    assert result.files and all(f.path.startswith(path) and not f.stale for f in result.files)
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


async def test_only_files_core_still_has_are_listed_and_edited_ones_are_stale(tmp_path):
    w = await _demo(tmp_path, "kept.md", "edited.md", **{"deleted.md": True})
    w.rag.add("kept.md")
    w.rag.add("edited.md", sha256=OLD)
    w.rag.add("deleted.md")
    w.rag.add("unknown.md")
    result = await _headings(w, "corpus")
    assert [(f.path, f.stale) for f in result.files] == [
        ("corpus/edited.md", True),
        ("corpus/kept.md", False),
    ]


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


async def test_files_the_index_lacks_are_named(tmp_path):
    w = await _demo(
        tmp_path,
        "b-failed.md",
        "a-skipped.md",
        "c-pending.md",
        "edited.md",
        "Other/x.md",
        statuses={"b-failed.md": "failed", "a-skipped.md": "skipped"},
        **{"gone.md": True},
    )
    w.rag.add("edited.md", sha256=OLD)
    result = await _headings(w, "corpus")
    assert result.not_indexed == [
        "corpus/Other/x.md",
        "corpus/a-skipped.md",
        "corpus/b-failed.md",
        "corpus/c-pending.md",
    ]
    assert [(f.path, f.stale) for f in result.files] == [("corpus/edited.md", True)]
    assert not result.truncated
    only = await _headings(w, "corpus/Other")
    assert only.not_indexed == ["corpus/Other/x.md"]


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
