import pytest
from groundly_server.modules.retrieval import (
    Citation,
    InvalidCitation,
    citation_uri,
    parse_citation_uri,
)


def test_parse_inverts_citation_uri_for_odd_paths():
    for path in ["Lectures/01 intro.pdf", "Curs ă/ș.pdf", "a#b.pdf", "100%25.pdf"]:
        uri = citation_uri("demo", "corpus", path, 3)
        assert parse_citation_uri(uri) == Citation("demo", "corpus", path, 3)
    assert parse_citation_uri(citation_uri("demo", "corpus", "notes.md", None)).page is None


@pytest.mark.parametrize(
    "uri",
    [
        "http://demo/corpus/a.pdf",
        "groundly://demo",
        "groundly://demo/corpus",
        "groundly://demo/corpus/",
        "groundly://demo/corpus/../x.pdf",
        "groundly://demo/corpus/a//x.pdf",
        "groundly://demo/corpus/a/./x.pdf",
        "groundly://demo/corpus/a/%00x.pdf",
        "groundly://demo/corpus/%2e%2e/x.pdf",
        "groundly://demo/corpus/a/..%2fx.pdf",
        "groundly://demo/corpus/%2fx.pdf",
        "groundly://demo/corpus/a.pdf#page=" + "9" * 5000,
        "groundly://demo/corpus/a.pdf#page=0",
        "groundly://demo/corpus/a.pdf#page=-1",
        "groundly://demo/corpus/a.pdf#page=٣",
        "groundly://demo/corpus/a.pdf#p=1",
        "groundly://demo/corpus/a.pdf#",
        "groundly://Bad Name/corpus/a.pdf",
        "groundly://demo/Bad Source/a.pdf",
    ],
)
def test_parse_refuses_what_search_never_produces(uri):
    with pytest.raises(InvalidCitation, match="not a groundly citation uri"):
        parse_citation_uri(uri)
