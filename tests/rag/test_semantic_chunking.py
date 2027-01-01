"""`SemanticChunker`: where it cuts, what its passages hold, and how a failing embedder ends."""

import json
import unicodedata
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import httpx
import numpy as np
import pytest
from groundly_rag import chunking
from groundly_rag.app import create_app
from groundly_rag.chunking import SemanticChunker, _join_short, _sentence_boundaries, load_tokenizer
from groundly_rag.document import Block, Locator, Page, SplitBoundary
from groundly_rag.embedder import HashEmbedder
from groundly_rag.extraction.extract_worker import _sentence_split_boundaries
from groundly_rag.pins import EMBEDDING_DIM
from groundly_rag.pipeline import OfflineTokenizer
from groundly_rag.presets import BuiltWith, Preset
from groundly_rag.reranker import OverlapReranker

from tests.rag.test_app import STUB, _body, _outcomes


class Alike:
    """Embedder whose neighbouring texts are exactly as alike as told: text `i`, counted over
    all calls, and text `i + 1` have the product `similarities[i]`, or `rest`."""

    def __init__(self, similarities=(), rest=1.0):
        self.similarities, self.rest = list(similarities), rest
        self.calls: list[list[str]] = []
        self.count = 0

    def encode(self, texts):
        rows = []
        for i in range(self.count, self.count + len(texts)):
            row = np.zeros(EMBEDDING_DIM, np.float32)
            row[i % EMBEDDING_DIM] = 1.0
            row[(i + 1) % EMBEDDING_DIM] = (
                self.similarities[i] if i < len(self.similarities) else self.rest
            )
            rows.append((row, {}))
        self.count += len(texts)
        self.calls.append(list(texts))
        return rows


def _words(n, word="w"):
    return " ".join(f"{word}{i}" for i in range(n))


def _sentence(n, word="w"):
    return f"{_words(n, word)}."


def _page(*blocks, number=1):
    """Each block a text, or `(kind, text)` or `(kind, text, heading_path)`."""
    made, start = [], 0
    for order, spec in enumerate(blocks):
        kind, text, path = (*(("paragraph", spec) if isinstance(spec, str) else spec), ())[:3]
        locator = Locator(page=number) if number else Locator(None, start, start + len(text))
        made.append(Block(kind, text, path, order, locator))
        start += len(text) + 1
    return Page(0, number, tuple(made))


def _chunks(page, similarities=(), rest=1.0, tokenizer=None):
    embedder = Alike(similarities, rest)
    chunker = SemanticChunker(tokenizer or OfflineTokenizer(), embedder)
    return list(chunker.chunks(page)), embedder


def _sizes(passages):
    return [len(p.text.split()) for p in passages]


def _covers(page, passages):
    """Every block's spans, in order, run from 0 to its end without a gap or an overlap."""
    for block in page.blocks:
        at = 0
        for span in (s for p in passages for s in p.source_spans if s.block_order == block.order):
            assert span.start == at
            at = span.end
        assert at == len(block.text)


LONG_PATH = ("A long heading about the scheduling of processes " * 4, "Round robin " * 10)
MARKS = unicodedata.normalize("NFD", "ăâîșț éèê öü ") * 200
PAGES = [
    _page(*[("paragraph", _sentence(30, f"p{i}"), LONG_PATH) for i in range(50)]),
    _page(
        (
            "table",
            "\n".join(f"pid{i}\tburst {i}\tpriority {i % 3}" for i in range(200)),
            LONG_PATH,
        )
    ),
    _page(("code", "\n".join(f"x{i} = y + {i}  # step" for i in range(200)))),
    _page(("equation", "a + b = " * 300)),
    _page(("title", "Deadlocks"), ("heading", _words(700, "h"), ("Deadlocks",))),
    _page(("text", MARKS + "." + MARKS)),
    _page(("text", "\n\n".join(_sentence(40, f"n{i}") for i in range(30))), number=None),
]


@pytest.mark.parametrize("tok_kind", ["stub", "installed"])
def test_passages_are_verbatim_bounded_and_cover_the_page(tok_kind, docling_models: Path):
    tokenizer = OfflineTokenizer() if tok_kind == "stub" else load_tokenizer(docling_models)
    for page in PAGES:
        passages, _ = _chunks(page, [0.1, 0.9] * 500, tokenizer=tokenizer)
        assert passages
        texts = {b.order: b.text for b in page.blocks}
        for p in passages:
            assert p.token_count == tokenizer.count_tokens(p.ranking_text) <= 512
            assert p.ranking_text.endswith(p.text)
            assert p.page == page.physical_page
            spanned = "\n".join(texts[s.block_order][s.start : s.end] for s in p.source_spans)
            assert p.text in {spanned, f"\n{spanned}", f"{spanned}\n"}
        _covers(page, passages)


def test_a_cut_comes_only_below_the_cutoff():
    page = _page(*[_sentence(80, f"u{i}") for i in range(4)])

    passages, _ = _chunks(page, [0.9, 0.42, 0.43])

    assert _sizes(passages) == [160, 160]
    assert passages[1].text.startswith("u20 ")

    # 0.5 is exact in float32, so this similarity equals the cutoff.
    chunker = SemanticChunker(OfflineTokenizer(), Alike([0.5]), cutoff_percent=50)
    assert len(list(chunker.chunks(_page(_sentence(80), _sentence(80))))) == 1


def test_a_text_without_boundaries_is_split_into_its_sentences():
    sentences = [_sentence(80, f"s{i}") for i in range(4)]

    passages, embedder = _chunks(_page(("text", " ".join(sentences))), [0.9, 0.1, 0.9])

    assert [[text.strip() for text in call] for call in embedder.calls] == [sentences]
    assert _sizes(passages) == [160, 160]
    assert passages[1].text.startswith("s20 ")

    _, embedder = _chunks(_page(("text", " ".join(s[:-1] for s in sentences))), rest=0.1)
    assert embedder.calls == []


@pytest.mark.parametrize(
    "text",
    [
        "",
        "no break at all",
        "One. Two! Three? Four.",
        "One.\nTwo.\n\nThree.   Four.",
        "  Both ends. Spaced.  \n",
        "Pi is 3.14 and no more. Yes.",
        "def f(x):\n    return x.y  # done. ok\n",
    ],
)
def test_sentences_are_found_as_extraction_finds_them(text):
    assert _sentence_boundaries(text) == _sentence_split_boundaries(text)


def test_a_heading_alone_makes_no_cut_and_stays_with_its_text():
    one, two = _sentence(80, "a"), _sentence(80, "b")
    page = _page(
        ("heading", "First"),
        ("paragraph", one, ("First",)),
        ("heading", "Second"),
        ("paragraph", two, ("Second",)),
    )

    passages, _ = _chunks(page)
    assert len(passages) == 1

    passages, _ = _chunks(page, [0.1])
    assert len(passages) == 2
    assert passages[1].text == f"Second\n{two}"

    nested = _page(
        ("paragraph", one),
        ("heading", "Part"),
        ("heading", "Section", ("Part",)),
        ("paragraph", two, ("Part", "Section")),
    )
    passages, embedder = _chunks(nested, [0.1])
    assert embedder.calls == [[one, f"Part\nSection\n{two}"]]
    assert passages[1].text == f"Part\nSection\n{two}"

    _, embedder = _chunks(_page(one, ("heading", "Left"), ("heading", "Over")))
    assert embedder.calls == [[one, "Left\nOver"]]


def test_a_table_code_and_equation_are_one_unit_each():
    table, code, equation = "a\tb. c\nd\te.", "x = 1.  # one.\ny = 2", "a. b = c. d"
    page = _page(
        ("table", table, ("Data",)), ("code", code, ("Data",)), ("equation", equation, ("Data",))
    )

    _, embedder = _chunks(page)

    assert embedder.calls == [[table, code, equation]]


@pytest.mark.parametrize(
    ("words", "similarities", "sizes"),
    [
        pytest.param((80, 20, 80), (0.1, 0.3), [80, 100], id="the one after"),
        pytest.param((80, 20, 80), (0.3, 0.1), [100, 80], id="the one before"),
        pytest.param((80, 20, 80), (0.2, 0.2), [100, 80], id="a tie"),
        pytest.param((20, 80, 80), (0.1, 0.1), [100, 80], id="first"),
        pytest.param((80, 80, 20), (0.1, 0.1), [80, 100], id="last"),
        pytest.param((80, 30, 20, 80), (0.3, 0.2, 0.1), [130, 80], id="two short"),
        pytest.param((80, 40, 30, 80), (0.3, 0.2, 0.1), [80, 70, 80], id="the smallest first"),
        pytest.param((20, 20), (0.1,), [40], id="a short page"),
        pytest.param((63, 80), (0.1,), [143], id="63 tokens join"),
        pytest.param((64, 80), (0.1,), [64, 80], id="64 tokens stay"),
    ],
)
def test_a_short_piece_joins_the_neighbour_it_is_more_alike_to(words, similarities, sizes):
    page = _page(*[_sentence(n, f"b{i}x") for i, n in enumerate(words)])

    passages, _ = _chunks(page, similarities)

    assert _sizes(passages) == sizes


def test_each_window_names_the_section_it_starts_in():
    page = _page(
        ("title", "A"),
        ("paragraph", _words(400, "a"), ("A",)),
        ("title", "B"),
        ("paragraph", _words(500, "b"), ("B",)),
    )

    first, *rest = _chunks(page)[0]

    assert first.heading_path == ("A",)
    assert rest and rest[0].text.lstrip().startswith("b")
    assert rest[0].heading_path == ("B",)
    assert rest[0].ranking_text.startswith("B\n")

    page = _page(
        ("heading", _words(700, "h"), ("Top",)),
        ("paragraph", _words(100, "p"), ("Top", "Long")),
    )
    assert _chunks(page)[0][0].heading_path == ("Top",)


@pytest.mark.parametrize(
    "page",
    [
        pytest.param(_page("One sentence."), id="one sentence"),
        pytest.param(_page(("heading", "Title"), "One sentence."), id="a heading and a sentence"),
        pytest.param(Page(0, 1, ()), id="no text"),
    ],
)
def test_a_page_with_one_unit_calls_no_embedder(page):
    passages, embedder = _chunks(page)

    assert embedder.calls == []
    assert len(passages) == bool(page.blocks)


class _CountingTokenizer(OfflineTokenizer):
    def __init__(self):
        self.characters = 0

    def count_tokens(self, text):
        self.characters += len(text)
        return len(super().token_offsets(text)) + 2

    def token_offsets(self, text):
        self.characters += len(text)
        return super().token_offsets(text)


class _Counting(tuple):
    """A tuple that counts every item read by index, slice or iteration."""

    reads = 0

    def __getitem__(self, key):
        found = super().__getitem__(key)
        self.reads += len(found) if isinstance(key, slice) else 1
        return found

    def __iter__(self):
        for item in super().__iter__():
            self.reads += 1
            yield item


SENTENCE = "ab " * 79 + "ab."


def _blocks(n):
    return _page(*[SENTENCE] * (n // len(SENTENCE) + 2), number=None)


def _one_block(n, *, boundaries):
    text = " ".join([SENTENCE] * (n // len(SENTENCE) + 2))
    page = _page(("text", text), number=None)
    if not boundaries:
        return page
    (block,) = page.blocks
    found = tuple(SplitBoundary("sentence", b.start, b.end) for b in _sentence_boundaries(text))
    return replace(page, blocks=(replace(block, split_boundaries=found),))


def _unbroken(n):
    return _page(("text", "ab " * (n // 3 + 100)), number=None)


@pytest.mark.parametrize(
    ("build", "rest"),
    [
        pytest.param(_blocks, 0.1, id="many blocks"),
        pytest.param(lambda n: _one_block(n, boundaries=True), 1.0, id="one block"),
        pytest.param(lambda n: _one_block(n, boundaries=False), 1.0, id="plain text"),
        pytest.param(_unbroken, 1.0, id="no break"),
    ],
)
def test_a_very_long_text_is_split_in_bounded_work(build, rest, monkeypatch):
    joined_of = chunking._joined
    seen = []

    def counting(tokenizer, page):
        joined = joined_of(tokenizer, page)
        seen.append(
            replace(joined, blocks=_Counting(joined.blocks), offsets=_Counting(joined.offsets))
        )
        return seen[-1]

    monkeypatch.setattr(chunking, "_joined", counting)
    characters, reads = [], []
    for n in (500_000, 1_000_000):
        page = build(n)
        text = "\n".join(b.text for b in page.blocks)
        assert len(text) > n
        tokenizer = _CountingTokenizer()

        passages, embedder = _chunks(page, rest=rest, tokenizer=tokenizer)

        characters.append(tokenizer.characters)
        joined = seen[-1]
        reads.append((joined.blocks.reads / len(passages), joined.offsets.reads / len(passages)))
        _covers(page, passages)
        if build is _unbroken:
            assert embedder.calls == []
        else:
            assert max(map(len, embedder.calls)) <= 32
            assert embedder.count == text.count(".")
        if build is _blocks:
            assert len(passages) == len(page.blocks)
    assert characters[1] < 2.5 * characters[0]
    if build is _blocks:
        for at_n, at_2n in zip(*reads, strict=True):
            assert 0 < at_2n < 1.5 * at_n


class _CountingList(list):
    reads = 0

    def __getitem__(self, key):
        self.reads += 1
        return super().__getitem__(key)

    def __iter__(self):
        for item in super().__iter__():
            self.reads += 1
            yield item


def test_joining_many_short_pieces_does_not_scan_them_all():
    cuts = _CountingList([0.1] * 20_000)

    kept = _join_short([1] * 20_000, cuts, 64)

    assert kept[0] == 0 and all(b - a >= 64 for a, b in pairwise(kept))
    assert cuts.reads <= 4 * 20_000


class _BreaksOnce(HashEmbedder):
    def __init__(self):
        self.broken: str | None = None
        self.seen: list[str] = []

    def encode(self, texts):
        how, self.broken = self.broken, None
        if how:
            self.seen = list(texts)
        if how == "raises":
            raise RuntimeError("out of memory")
        rows = super().encode(texts)
        return rows[:1] if how == "one row" else rows


@pytest.mark.parametrize(
    ("how", "cause"),
    [("raises", "out of memory"), ("one row", "embedder returned 1 rows for 2 units")],
)
async def test_an_embedder_that_fails_while_splitting_fails_only_that_file(tmp_path, how, cause):
    names = ("slide-a.pdf", "slide-b.pdf")
    files = [{"source": "lec", "path": str(tmp_path / n), "relative_path": n} for n in names]
    embedder = _BreaksOnce()
    topics = Preset(
        "topics", "Topics", BuiltWith("semantic", 1, {}), lambda t, e: SemanticChunker(t, e)
    )
    app = create_app(
        token="t",
        home=tmp_path,
        embedder=embedder,
        reranker=OverlapReranker(),  # the real one would be fetched for the search
        extractor_argv=STUB,
        extra_presets=[topics],
    )

    def body(run):
        for name in names:
            (tmp_path / name).write_text(f"{name} {run}")
        return _body("s", files, operation=f"op-0000{run}") | {"representation": "topics"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    ) as c:
        first = _outcomes(await c.post("/index", json=body(1)))
        assert [out["status"] for out in first] == ["indexed", "indexed"]
        embedder.broken = how

        a, b = _outcomes(await c.post("/index", json=body(2)))

        assert embedder.seen == ["Deadlocks\ncircular wait", "hold and wait"]
        assert a["status"] == "failed" and cause in a["error"], json.dumps(a)
        assert b["status"] == "indexed"
        where = {"subject": "s", "representation": "topics"}
        indexed = (await c.post("/indexed", json=where)).json()["files"]
        assert [f["relative_path"] for f in indexed] == ["slide-b.pdf"]
        hits = (await c.post("/search", json=where | {"query": "circular wait"})).json()["hits"]
        assert hits and {h["relative_path"] for h in hits} == {"slide-b.pdf"}
