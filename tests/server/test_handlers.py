import pytest
from groundly_contracts.rag import RagFileOutcome, RagHit, RagIndexResponse, RagSearchResponse
from groundly_server.modules.indexing import IndexMaterials, IndexMaterialsHandler
from groundly_server.modules.retrieval import Search, SearchHandler, citation_uri
from groundly_server.modules.subjects import InvalidSubjectName, SubjectNotFound

from tests.server.fakes import InMemorySubjectStore


class FakeRag:
    def __init__(self):
        self.requests = []

    async def index(self, request):
        self.requests.append(request)
        return RagIndexResponse(
            files=[
                RagFileOutcome(
                    relative_path=f.relative_path, status="indexed", pages=3, chunks=4, error=None
                )
                for f in request.files
            ]
        )

    async def health(self):
        return True

    async def search(self, request):
        return RagSearchResponse(
            hits=[
                RagHit(
                    relative_path="Lectures/01 processes.pdf",
                    page=3,
                    heading_path="1.2 Deadlock",
                    text="circular wait",
                    score=0.9,
                )
            ]
        )


async def test_index_sends_sorted_relative_paths_and_skips_hidden_files(tmp_path):
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "2.pdf").write_bytes(b"x")
    (tmp_path / "1.md").write_text("x")
    (tmp_path / ".hidden").write_text("x")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "c").write_text("x")
    rag, store = FakeRag(), InMemorySubjectStore()
    result = await IndexMaterialsHandler(store, rag).handle(IndexMaterials("demo", str(tmp_path)))
    assert [f.relative_path for f in rag.requests[0].files] == ["1.md", "b/2.pdf"]
    assert [m.relative_path for m in store.materials["demo"]] == ["1.md", "b/2.pdf"]
    assert result.files[0].status == "indexed"


async def test_search_builds_the_citation_from_the_relative_path():
    store = InMemorySubjectStore()
    store.materials["demo"] = []
    result = await SearchHandler(store, FakeRag()).handle(Search("demo", "deadlock"))
    assert result.hits[0].uri == "groundly://demo/Lectures/01%20processes.pdf#page=3"


def test_citation_omits_the_fragment_without_a_page():
    assert citation_uri("demo", "Labs/README.md", None) == "groundly://demo/Labs/README.md"


@pytest.mark.parametrize("name", ["../x", "a/b", "", "-x", "x\n"])
async def test_bad_subject_names_are_refused_before_any_io(name):
    with pytest.raises(InvalidSubjectName):
        await SearchHandler(InMemorySubjectStore(), FakeRag()).handle(Search(name, "q"))


async def test_search_of_an_unknown_subject_names_how_to_create_it():
    with pytest.raises(SubjectNotFound, match="index it first: groundly index demo <folder>"):
        await SearchHandler(InMemorySubjectStore(), FakeRag()).handle(Search("demo", "q"))
