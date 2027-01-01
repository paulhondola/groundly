"""A page rebuilt from its stored passages, and where a citation's text stands in it."""

import random
import shutil
import time
from dataclasses import dataclass, replace
from itertools import count

import httpx
import pytest
from groundly_rag.app import create_app
from groundly_rag.chunking import FixedChunker, SemanticChunker, SourceSpan, StructuralChunker
from groundly_rag.citations import Place, StoredPassage, find, rebuild
from groundly_rag.document import Block, Locator, Page, SplitBoundary
from groundly_rag.embedder import HashEmbedder
from groundly_rag.extraction.extract import ChunkData
from groundly_rag.index_store import IndexStore
from groundly_rag.pipeline import OfflineTokenizer
from groundly_rag.presets import PRESETS
from groundly_rag.spool import serialize_source_spans

SMALL = ((8, 0), (10, 2), (30, 5))


@dataclass(frozen=True)
class Cite:
    text: str
    page: int | None = 1
    current: bool = False


class CharTokenizer:
    """One token a character, so a window can start and end on a line break."""

    def token_offsets(self, text):
        return tuple((i, i + 1) for i in range(len(text)))

    def count_tokens(self, text):
        return len(text) + 2


def _page(texts, number=1, *, kind="paragraph"):
    at = count()
    blocks, start = [], 0
    for order, text in zip(at, texts, strict=False):
        locator = Locator(page=number) if number else Locator(None, start, start + len(text))
        boundaries = tuple(
            SplitBoundary("sentence", i, j)
            for i, j in _sentences(text)  # the chunkers cut long blocks here
        )
        blocks.append(Block(kind, text, (), order, locator, boundaries))
        start += len(text) + 1
    return Page(0, number, tuple(blocks))


def _sentences(text):
    start = 0
    for i, char in enumerate(text):
        if char == ".":
            yield start, i + 1
            start = i + 1


def _stored(chunker, *pages):
    chunks = [chunk for page in pages for chunk in chunker.chunks(page)]
    return [
        StoredPassage(
            i,
            f"{i:016x}",
            c.page,
            " > ".join(c.heading_path) or None,
            c.text,
            c.source_spans,
        )
        for i, c in enumerate(chunks)
    ]


def _passage(i, text, *, page=1, spans=()):
    return StoredPassage(i, f"{i:016x}", page, None, text, tuple(spans))


def _span(order, start, end, locator=None):
    return SourceSpan(order, start, end, locator or Locator(page=1))


def _whole(*texts, page=1):
    """A page of one block per text, each block one passage."""
    return _stored(StructuralChunker(OfflineTokenizer(), size=8, overlap=0), _page(texts, page))


def _random_page(rng, number):
    words = ["a", "b.", "cd", "x = 1", "(e)", "é", "longer_word."]
    texts = []
    for _ in range(rng.randint(1, 6)):
        lines = [
            " ".join(rng.choice(words) for _ in range(rng.randint(1, 9)))
            for _ in range(rng.randint(1, 3))
        ]
        texts.append("\n".join(lines))
    page = _page(texts, number, kind=rng.choice(["paragraph", "text", "list_item"]))
    blocks, path = [], ()
    for block in page.blocks:
        if rng.random() < 0.2:
            blocks.append(replace(block, kind="heading", heading_path=path, split_boundaries=()))
            path = (block.text.strip(),)
        else:
            blocks.append(replace(block, heading_path=path))
    return replace(page, blocks=tuple(blocks))


def _semantic(tokenizer, size):
    # With the default minimum of 64 tokens, these short pages would never be cut.
    return SemanticChunker(tokenizer, HashEmbedder(), size=size, minimum=4)


def _chunkers():
    tokenizer = OfflineTokenizer()
    yield from (preset.build(tokenizer, HashEmbedder()) for preset in PRESETS)
    for size, overlap in SMALL:
        yield StructuralChunker(tokenizer, size=size, overlap=overlap)
        yield FixedChunker(tokenizer, size=size, overlap=overlap)
    yield from (_semantic(tokenizer, size) for size in (12, 30))


@pytest.mark.parametrize("size", [12, 30])
def test_a_citation_of_one_chunker_is_found_in_the_other(size):
    tokenizer = OfflineTokenizer()
    default = next(p for p in PRESETS if p.name == "default").build(tokenizer, HashEmbedder())
    chunkers = (default, _semantic(tokenizer, size))
    rng = random.Random(113)
    cut = 0
    for _ in range(200):
        page = _random_page(rng, rng.choice([1, None]))
        one, other = (_stored(chunker, page) for chunker in chunkers)
        cut += len(other) >= 2
        for saved, index in ((one, other), (other, one)):
            cites = [Cite(p.text, p.page, current=True) for p in saved]
            assert None not in find(index, cites)
    assert cut >= 50


def test_every_presets_pages_rebuild_exactly():
    rng = random.Random(107)
    chunkers = list(_chunkers())
    for _ in range(300):
        page = _random_page(rng, rng.choice([1, None]))
        for chunker in chunkers:
            passages = _stored(chunker, page)
            rebuilt = rebuild(passages)
            assert rebuilt is not None
            text, places = rebuilt
            assert text == "\n".join(block.text for block in page.blocks)
            for passage, at in zip(passages, places, strict=True):
                assert text[at : at + len(passage.text)] == passage.text


def test_a_window_with_line_breaks_at_both_ends_fits():
    page = _page(["abcdef", "ghij", "kl"])
    passages = _stored(FixedChunker(CharTokenizer(), size=8, overlap=0), page)

    assert "\nghij\n" in [p.text for p in passages]
    assert rebuild(passages)[0] == "abcdef\nghij\nkl"


LONG = "w" * 100
SHORT = "w" * 99
BODY = f"{LONG} tail"


@pytest.mark.parametrize(
    "passages",
    [
        pytest.param([_passage(0, BODY)], id="no spans"),
        pytest.param([_passage(0, BODY, spans=[_span(0, 0, 2**63 - 1)])], id="huge end"),
        pytest.param(
            [_passage(0, BODY, spans=[_span(0, 5, 5 + len(BODY))])], id="gap inside a block"
        ),
        pytest.param([_passage(0, BODY, spans=[_span(1, 0, len(BODY))])], id="missing block"),
        pytest.param(
            [_passage(0, BODY, spans=[_span(0, 0, len(BODY), Locator(page=2))])],
            id="span of another page",
        ),
        pytest.param(
            [
                _passage(0, BODY, spans=[_span(0, 0, len(BODY))]),
                _passage(1, "tail", spans=[_span(0, 0, 4)]),
            ],
            id="reads something else",
        ),
        pytest.param(
            [_passage(0, BODY, page=None, spans=[_span(0, 0, len(BODY))])],
            id="page in a file without pages",
        ),
        pytest.param(
            [
                _passage(0, BODY, spans=[_span(0, 0, len(BODY))]),
                _passage(1, "", spans=[_span(1, 0, -3)]),
            ],
            id="negative width, no text",
        ),
        pytest.param(
            [
                _passage(
                    0, BODY, page=None, spans=[_span(0, 0, len(BODY), Locator(None, 0, len(BODY)))]
                ),
                _passage(
                    1, "tail", page=None, spans=[_span(1, 0, 4, Locator(None, 2**62, 2**62 + 4))]
                ),
            ],
            id="far block in a file without pages",
        ),
        pytest.param(
            [
                _passage(
                    0, BODY, page=None, spans=[_span(0, 0, len(BODY), Locator(None, 0, len(BODY)))]
                ),
                _passage(
                    1,
                    "tail",
                    page=None,
                    spans=[_span(1, 0, 4, Locator(None, len(BODY) + 5, len(BODY) + 5 + 4))],
                ),
            ],
            id="missing block in a file without pages",
        ),
    ],
)
def test_spans_that_do_not_fit_fall_back(passages):
    page = passages[0].page
    assert rebuild(passages) is None

    for current in (False, True):
        found, inside, whole = find(
            passages,
            [Cite(LONG, page, current), Cite(SHORT, page, current), Cite(BODY, page, current)],
        )
        assert found == Place(page, passages[0])
        assert inside is None
        assert whole == Place(page, passages[0])

        short = _passage(9, "short whole", page=page)
        cites = [Cite("short whole", page, current), Cite("short", page, current)]
        assert find([*passages, short], cites) == [Place(page, short), None]


def test_a_short_text_must_fill_its_lines():
    line = "x = 1"
    assert find(_whole("  x = 1  \n"), [Cite(line)])[0] is not None
    assert find(_whole("max = 1"), [Cite(line)]) == [None]

    cut = _passage(1, line, spans=[_span(0, 2, 7)])
    mid = [_passage(0, "max = 1", spans=[_span(0, 0, 7)]), cut]
    assert rebuild(mid) is not None
    assert find(mid, [Cite(line)]) == [Place(1, cut)]

    inside = _whole(f"before {LONG} after")
    assert find(inside, [Cite(SHORT), Cite(LONG)]) == [None, Place(1, inside[0])]


def test_a_current_citation_keeps_its_page():
    passages = [
        _passage(0, "x = 1", page=1, spans=[_span(0, 0, 5)]),
        _passage(1, "max = 1;", page=2, spans=[_span(0, 0, 8, Locator(page=2))]),
        _passage(2, "other", page=3, spans=[_span(0, 0, 5, Locator(page=3))]),
    ]

    assert find(passages, [Cite("x = 1", 2)]) == [Place(1, passages[0])]
    assert find(passages, [Cite("x = 1", 2, current=True)]) == [Place(2, passages[1])]
    assert find(passages, [Cite("x = 1", 3, current=True)]) == [None]
    assert find(passages, [Cite("x = 1", 9, current=True)]) == [None]


def test_another_citation_tries_its_page_first_then_the_others_in_order():
    passages = [
        _passage(i, "same line", page=page, spans=[_span(0, 0, 9, Locator(page=page))])
        for i, page in enumerate((3, 1, 2))
    ]

    assert find(passages, [Cite("same line", 2)]) == [Place(2, passages[2])]
    assert find(passages, [Cite("same line", 9)]) == [Place(1, passages[1])]
    assert find(passages, [Cite("same line", None)]) == [Place(1, passages[1])]


def test_the_handle_is_identical_then_shortest_then_first():
    page = "one\ntwo\nthree"
    longer = _passage(0, page, spans=[_span(0, 0, len(page))])
    first = _passage(1, "one\ntwo", spans=[_span(0, 0, 7)])
    second = _passage(2, "\ntwo\nth", spans=[_span(0, 3, 10)])
    identical = _passage(3, "two", spans=[_span(0, 4, 7)])

    assert find([longer, first, second, identical], [Cite("two")]) == [Place(1, identical)]
    assert find([longer, first, second], [Cite("two")]) == [Place(1, first)]

    # The only place where the line is filled is one that no passage covers.
    uncovered = [
        _passage(0, "a tail here", spans=[_span(0, 0, 11)]),
        _passage(1, "\nta", spans=[_span(0, 11, 14)]),
        _passage(2, "il", spans=[_span(0, 14, 16)]),
    ]
    assert rebuild(uncovered)[0] == "a tail here\ntail"
    for current in (False, True):
        assert find(uncovered, [Cite("tail", current=current)]) == [Place(1, None)]


def test_a_text_across_two_passages_has_a_page_and_no_passage():
    passages = _whole("one two three four", "five six seven eight")
    assert len(passages) == 2

    assert find(passages, [Cite("one two three four\nfive six seven eight")]) == [Place(1, None)]


def test_overlapping_places_are_all_seen():
    passages = [
        _passage(0, "a", spans=[_span(0, 0, 1)]),
        _passage(1, "\na\na", spans=[_span(0, 1, 5)]),
    ]
    assert rebuild(passages)[0] == "a\na\na"

    assert find(passages, [Cite("a\na")]) == [Place(1, passages[1])]


def test_a_text_moves_across_the_edge_between_two_parts():
    # 1,100,000 characters, no line twice.
    text = "".join(f"line {i:06d} of the notes\n" for i in range(44_000))
    edge = 1_000_000
    pages = [
        Page(i, None, (Block("text", part, (), 0, Locator(None, start, start + len(part))),))
        for i, (start, part) in enumerate([(0, text[:edge]), (edge, text[edge:])])
    ]
    moved = text[edge - 110 : edge + 10]
    passages = _stored(FixedChunker(OfflineTokenizer()), *pages)

    assert rebuild(passages)[0] == text
    assert find(passages, [Cite(moved, None)]) == [Place(None, None)]


def test_patterns_and_whitespace_are_plain_text():
    passages = _whole("a[i]*(b+c)", "^$", "\u00e9", "tab\t\tend")
    cites = [Cite(text) for text in ("a[i]*(b+c)", "^$", "\u00e9", "e\u0301", ".*", "(")]

    found = find(passages, cites)
    assert [f is not None for f in found] == [True, True, True, False, False, False]

    blank = Cite("\t\t")
    assert find(passages, [blank]) == [None]
    assert find(passages, [replace(blank, current=True)]) == [Place(1, passages[-1])]
    spaced = [_passage(0, "\t\t", spans=[_span(0, 0, 2)])]
    assert find(spaced, [blank]) == [Place(1, spaced[0])]


def test_a_repetitive_page_answers_500_citations():
    line = "ab cd\n"
    page = _page([(line * 170_000)[:1_000_000]])
    passages = _stored(FixedChunker(OfflineTokenizer()), page)
    text = page.blocks[0].text
    cuts = dict.fromkeys(text[i : i + n] for n in range(1, 100) for i in range(len(line)))
    cites = [Cite(cut) for cut in list(cuts)[:500]]
    assert len(cites) == 500

    began = time.perf_counter()
    found = find(passages, cites)

    assert time.perf_counter() - began < 60
    assert any(found) and not all(found)


A, B = "a" * 64, "b" * 64
ACROSS = "one two three four\nfive six seven eight"


class _Fails:
    loaded = False

    def __getattr__(self, name):
        raise AssertionError("a lookup used a model")


def _index(home, passages, spans):
    """A course index of revision A whose stored spans are `spans`, one string per passage."""
    store = IndexStore(home / "subjects/apd/representations/default/index.db")
    chunks = [ChunkData(p.text, p.heading_path, p.page, 2) for p in passages]
    store.replace_file("lec", "a.pdf", A, chunks, HashEmbedder().encode([p.text for p in passages]))
    with store.conn:
        for passage, raw in zip(passages, spans, strict=True):
            store.conn.execute(
                "UPDATE chunks SET source_spans = ? WHERE text = ?", (raw, passage.text)
            )
    store.close()


def _built(home):
    passages = _whole("one two three four", "five six seven eight")
    _index(home, passages, [serialize_source_spans(p.spans) for p in passages])


def _ask(*texts, sha256=A, **over):
    return {
        "subject": "apd",
        "representation": "default",
        "file": {"source": "lec", "relative_path": "a.pdf", "sha256": sha256},
        "citations": [{"text": text, "page": 1, "current": False} for text in texts],
    } | over


async def _post(home, body):
    app = create_app(token="t", home=home, embedder=_Fails(), reranker=_Fails())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as client:
        return await client.post("/citations", json=body)


async def test_the_route_answers_for_a_course_and_for_a_staged_home(tmp_path):
    home = tmp_path / "home"
    _built(home)
    staged = home / "transfers/import-1"
    shutil.copytree(home / "subjects", staged / "subjects")
    ask = _ask("five six seven eight", ACROSS, "nine")

    course = await _post(home, ask)
    assert course.status_code == 200, course.text
    one, across, missing = course.json()["places"]
    assert one["page"] == 1
    assert {k: v for k, v in one["passage"].items() if k != "handle"} == {
        "source": "lec",
        "relative_path": "a.pdf",
        "sha256": A,
        "page": 1,
        "heading_path": None,
        "text": "five six seven eight",
    }
    # Only the rebuilt page holds a text of two passages: the stored spans are read.
    assert across == {"page": 1, "passage": None}
    assert missing is None

    shutil.rmtree(home / "subjects")
    assert (await _post(home, ask | {"home": str(staged)})).json() == course.json()
    assert (await _post(home, ask)).status_code == 404
    assert (await _post(home, ask | {"home": ""})).status_code == 409


async def test_a_revision_the_index_does_not_hold_finds_nothing(tmp_path):
    _built(tmp_path)

    reply = await _post(tmp_path, _ask("five six", "one two three four", sha256=B))

    assert reply.json() == {"places": [None, None]}


async def test_more_than_500_citations_in_one_request_are_refused(tmp_path):
    _built(tmp_path)

    assert (await _post(tmp_path, _ask(*["nine"] * 500))).status_code == 200
    assert (await _post(tmp_path, _ask(*["nine"] * 501))).status_code == 422


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "7",
        "[7]",
        "[{}]",
        "[" * 100_000,
        '[{"block_order":0,"start":"0","end":100,"locator":{"page":1}}]',
        '[{"block_order":0,"start":0,"end":1.5,"locator":{"page":1}}]',
        '[{"block_order":true,"start":0,"end":100,"locator":{"page":1}}]',
        '[{"block_order":0,"start":0,"end":100,"locator":{"page":0}}]',
        '[{"block_order":0,"start":0,"end":100,"locator":7}]',
        '[{"block_order":0,"start":0,"end":100,"locator":{"line":1}}]',
    ],
)
async def test_unreadable_stored_spans_are_a_misfit(tmp_path, raw):
    text = f"{LONG} tail"
    _index(tmp_path, [_passage(0, text)], [raw])

    reply = await _post(tmp_path, _ask(LONG, "tail"))

    assert reply.status_code == 200, reply.text
    inside, short = reply.json()["places"]
    assert inside["passage"]["text"] == text and short is None
