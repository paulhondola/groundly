"""A fake of MinerU's library client, the cases both the fake and the real library are held to,
and, run as a script, the extraction child with the fake in MinerU's place.

Imported by the tests and run by path, so it imports nothing from `tests`."""

import os
import re
import sys
from dataclasses import dataclass, field

from groundly_rag.extraction import mineru
from groundly_rag.extraction.extract_worker import serve_stdio

TOKEN_MAP = "_table_image_token_map"
_BOX = re.compile(
    r"<\|box_start\|>(\d+)\s+(\d+)\s+(\d+)\s+(\d+)<\|box_end\|><\|ref_start\|>(\w+?)<\|ref_end\|>"
)
_TYPES = frozenset(
    [
        "text",
        "title",
        "doc_title",
        "paragraph_title",
        "table",
        "equation",
        "code",
        "algorithm",
        "aside_text",
        "image",
        "chart",
        "image_block",
        "list",
        "equation_block",
        "header",
        "footer",
        "page_number",
        "page_footnote",
        "image_caption",
    ]
)
_NOT_ASKED = frozenset({"image", "chart", "list", "equation_block", "image_block"})
EMPTY_1 = "<table><tr><td></td></tr></table>"
EMPTY_2 = "<table><tr><td></td><td></td></tr></table>"
EMPTY_2X2 = "<table><tr><td></td><td></td></tr><tr><td></td><td></td></tr></table>"


def box(kind: str, x1: int, y1: int, x2: int, y2: int) -> str:
    return f"<|box_start|>{x1} {y1} {x2} {y2}<|box_end|><|ref_start|>{kind}<|ref_end|>"


def at(kind: str, row: int) -> str:
    """A box in a band of its own."""
    return box(kind, 100, row * 100, 900, row * 100 + 80)


class Block(dict):
    """As the library's ContentBlock: a dict, so equality is by value."""

    type = property(lambda self: self["type"])
    bbox = property(lambda self: self["bbox"])
    content = property(
        lambda self: self["content"], lambda self, value: self.__setitem__("content", value)
    )


class _Tokenizer:
    def encode(self, text, add_special_tokens=False):
        assert add_special_tokens is False
        return text.split()


class _Processor:
    tokenizer = _Tokenizer()


class FakeClient:
    """A fixed layout reply and own replies, or an error. Its helper follows the library, but
    drops no box because of another one."""

    def __init__(self, layout="", replies=(), contents=None, tokens=None, error=None) -> None:
        self.prompts = {"[layout]": "layout"}
        self.sampling_params = {"[layout]": None}
        self.processor = _Processor()
        self.layout, self.replies, self.error = layout, list(replies), error
        self.contents = contents or {}
        self.tokens = tokens or {}
        self.sizes: list[tuple[int, int]] = []
        self.asked: list[Block] = []
        self.batches = 0
        self.client = self.helper = self

    def predict(self, image, prompt, params):
        assert prompt == "layout"
        if self.error:
            raise self.error
        return self.layout

    def batch_predict(self, images, prompts, params):
        assert images, "not called without an asked block"
        self.batches += 1
        return self.replies[: len(images)]

    def prepare_for_layout(self, image):
        assert image.mode == "RGB"
        self.sizes.append(image.size)
        return image

    def parse_layout_output(self, output):
        blocks = []
        for match in _BOX.finditer(output):
            *corners, kind = match.groups()
            x1, y1, x2, y2 = map(int, corners)
            kind = "image" if kind.lower() == "unknown" else kind.lower()
            if max(x1, y1, x2, y2) > 1000 or x1 == x2 or y1 == y2 or kind not in _TYPES:
                continue
            bbox = [x1 / 1000, y1 / 1000, x2 / 1000, y2 / 1000]
            blocks.append(Block(type=kind, bbox=bbox, content=None))
        return blocks

    def prepare_for_extract(self, image, blocks):
        indices = [i for i, block in enumerate(blocks) if block.type not in _NOT_ASKED]
        self.asked = [blocks[i] for i in indices]
        for n, block in enumerate(self.asked):
            if block.type == "table" and n in self.tokens:
                block[TOKEN_MAP] = {self.tokens[n]: "data:image/jpeg;base64,AA"}
        count = len(indices)
        return [image] * count, ["p"] * count, [None] * count, indices

    def post_process(self, blocks):
        for n, block in enumerate(self.asked):
            block.pop(TOKEN_MAP, None)
            if n in self.contents:
                block.content = self.contents[n]
        return blocks


@dataclass(frozen=True)
class Case:
    """One page. `contents` is what `post_process` returns for the asked block of that number."""

    name: str
    layout: str
    replies: tuple[str, ...] = ()
    contents: dict[int, str] = field(default_factory=dict)
    library: bool = False  # only the real library shows it
    injected: bool = False  # `contents` is what the real library wouldn't give
    size: tuple[int, int] = (1000, 1000)

    @property
    def for_the_fake(self) -> bool:
        return not self.library

    @property
    def for_the_library(self) -> bool:
        return self.library or not self.injected


_PARAGRAPH = at("text", 0)


def _table(name: str, own: str, content: str | None = None) -> Case:
    """A table beside a paragraph. A given `content` stands in for the library's conversion."""
    return Case(
        name,
        _PARAGRAPH + at("table", 2),
        ("words", own),
        {} if content is None else {1: content},
        injected=content is not None,
    )


def _html(name: str, cell: str) -> Case:
    return _table(name, f"<table><tr><td>{cell}</td><td>b</td></tr></table>")


_BROKEN = at("image", 0) + "<|box_start|>"
# a table reply with a row that row spans cover whole, and what must be stored of it
COVERED_ROWS = [
    ("<fcel>w0q<nl><ucel><nl><fcel>w1q<nl>", "w0q\nw1q"),
    (
        "<ecel><fcel>w2q<nl><ucel><ucel><nl><ucel><ecel><nl><fcel>w4q<ecel><nl>",
        "\tw2q\n\t\nw4q\t",
    ),
    (
        (
            "<fcel>Day<fcel>Room<nl><fcel>Mon<fcel>A1<nl><ucel><ucel><nl><ucel><ecel><nl>"
            "<fcel>Tue<ecel><nl>"
        ),
        "Day\tRoom\nMon\tA1\n\t\nTue\t",
    ),
    (
        '<table><tr><td rowspan="2">A</td></tr><tr></tr><tr><td>zz</td></tr></table>',
        "A\nzz",
    ),
    (  # Docling counts no row of `th` cells that all span rows either
        (
            '<table><tr><th rowspan="2">Day</th><th rowspan="2">Room</th></tr><tr></tr>'
            "<tr><td>Mon</td><td></td></tr></table>"
        ),
        "Day\tRoom\nMon\t",
    ),
    (
        '<table><tr><th rowspan="2">A</th></tr><tr><th>b</th></tr><tr><td>c</td><td>d</td></tr></table>',
        "A\t\n\tb\nc\td",
    ),
]
# pages without any text of their own
UNREADABLE = [
    Case("stray words", "stray words"),
    Case("footer and blank text", at("footer", 0) + at("text", 1), ("Footer", "")),
    Case(
        "footer and a box without width",
        at("footer", 0) + box("text", 100, 200, 100, 280),
        ("Footer",),
    ),
    Case("image and a box without width", at("image", 0) + box("text", 100, 200, 100, 280)),
    Case("image and x over 1000", at("image", 0) + box("text", 100, 200, 1200, 280)),
    Case("image and an unknown type", at("image", 0) + at("sidebar", 2)),
    Case(
        "broken in the coordinates",
        _BROKEN + "100 200",
    ),
    Case("broken in the type", _BROKEN + "100 200 900 280<|box_end|><|ref_start|>te"),
    Case("broken after box_start", _BROKEN),
    Case("only a list", at("list", 0)),
    Case("list and image", at("list", 0) + at("image", 2)),
    Case("list beside a text box", at("list", 0) + at("text", 2), ("[Non-Text]",)),
    Case(
        "caption inside a picture",
        box("image", 0, 0, 1000, 500) + box("image_caption", 100, 100, 900, 200),
        library=True,
    ),
    Case(
        "text inside an empty table",
        box("table", 100, 0, 900, 500) + box("text", 200, 100, 800, 200),
        ("<ecel><nl>",),
        {0: EMPTY_1},
        library=True,
    ),
    Case(
        "text inside a table without text",
        box("table", 100, 0, 900, 500) + box("text", 200, 100, 800, 200),
        ("[Non-Text]",),
        library=True,
    ),
    Case(
        "post_process loses the text",
        at("header", 0) + at("text", 1),
        ("Head", "word"),
        {1: ""},
        injected=True,
    ),
    Case("table box without width", _PARAGRAPH + box("table", 100, 200, 100, 280), ("words",)),
    _table("blank table", ""),
    _table("content lost", "stray words", ""),
    Case(
        "content lost beside a [Non-Text] box",
        _PARAGRAPH + at("table", 2) + at("text", 4),
        ("words", "stray words", "[Non-Text]"),
        {1: ""},
        injected=True,
    ),
    Case(
        "raw marks left",
        _PARAGRAPH + at("table", 2),
        ("words", "<fcel>word<nl>"),
        {1: "<fcel>word<nl>"},
        injected=True,
    ),
    _table(
        "text outside an empty table",
        "Table 1<fcel>alpha<fcel>beta<nl><fcel>c<fcel>d<nl>",
        EMPTY_2X2,
    ),
    _table(
        "rows lost",
        "<fcel>alpha<fcel>beta<nl>note<fcel>c<fcel>d<nl><fcel>e<fcel>f<nl>",
        "<table><tr><td>alpha</td><td>beta</td></tr><tr><td></td><td></td></tr>"
        "<tr><td></td><td></td></tr></table>",
    ),
    _html("less-than before y", "if x<y then"),
    _html("less-than before col", "if i<col and j>0"),
    _html("superscript", "10<sup>3</sup> m"),
    # merge marks that contradict each other: the library's table moves `Algebra` a column on
    Case(
        "merges that contradict each other",
        _PARAGRAPH + at("table", 2),
        ("words", "<fcel>Name<lcel><fcel>Credits<nl><ucel><fcel>Algebra<ecel><nl>"),
        library=True,
    ),
    # a merge mark that no cell covers: the library leaves its place out, and `word` moves left
    Case(
        "column mark at a row's start",
        _PARAGRAPH + at("table", 2),
        ("words", "<fcel>a<fcel>b<nl><lcel><fcel>word<nl>"),
        library=True,
    ),
    Case(
        "row mark with no cell above",
        _PARAGRAPH + at("table", 2),
        ("words", "<ucel><fcel>word<nl>"),
        library=True,
    ),
    _table(
        "cell not at its mark",
        "<lcel><fcel>word<nl>",
        "<table><tr><td>word</td></tr></table>",
    ),
    _table(
        "row span of 0",
        '<table><tr><td rowspan="0"></td><td>b</td></tr><tr><td>c</td><td>d</td></tr></table>',
    ),
    _table(
        "column span of 0",
        '<table><tr><td colspan="0"></td><td>b</td></tr><tr><td>c</td><td>d</td></tr></table>',
    ),
    _table(
        "row span past the last row",
        '<table><tr><td rowspan="3">a</td><td>b</td></tr><tr><td>c</td></tr></table>',
    ),
    _table(
        "two cells in one place",
        '<table><tr><td>a</td><td rowspan="2">b</td></tr><tr><td colspan="2">c</td></tr></table>',
    ),
    _table(
        "text outside the grid",
        '<table><tr><td rowspan="2">a</td></tr><tr><td>b</td></tr></table>',
    ),
    Case(
        "table crop under one pixel",
        _PARAGRAPH + box("table", 100, 150, 900, 151),
        ("words",),
        library=True,
        size=(1440, 810),
    ),
]

EMPTY_PAGES = [
    Case("empty layout", ""),
    Case("only an image", at("image", 0)),
    Case("only a header", at("header", 0), ("Head",)),
    Case("[Non-Text] text", at("text", 0), ("[Non-Text]",)),
    Case("[Non-Text] table", at("table", 0), ("[Non-Text]",)),
    Case("[Non-Text] equation", at("equation", 0), ("[Non-Text]",)),
    Case(
        "[Non-Text] equations in a block",
        box("equation_block", 100, 0, 900, 300)
        + box("equation", 100, 0, 900, 100)
        + box("equation", 100, 150, 900, 250),
        ("[Non-Text]", "[Non-Text]"),
    ),
    Case(
        "list with a [Non-Text] box",
        box("list", 100, 0, 900, 300) + box("text", 100, 100, 900, 200),
        ("[Non-Text]",),
    ),
    Case("empty cells", at("table", 0), ("<ecel><ecel><nl>",), {0: EMPTY_2}),
    Case(
        "two text boxes in one place",
        box("text", 100, 100, 900, 200) + box("text", 100, 101, 900, 201),
        ("[Non-Text]",),
        library=True,
    ),
    Case(
        "two tables in one place",
        box("table", 100, 100, 900, 500) + box("table", 100, 101, 900, 501),
        ("<ecel><nl>",),
        library=True,
    ),
]


# the extraction child, with the fake in MinerU's place: what the page it was asked for does
WORDS = ("alpha", "bravo", "charlie")


class _ByPage(FakeClient):
    def __init__(self, behavior: str) -> None:
        super().__init__()
        self.behavior = behavior
        self.page = 0

    def predict(self, image, prompt, params):
        self.page += 1
        self.layout = at("text", 0)
        self.replies = [f"mineru {WORDS[(self.page - 1) % len(WORDS)]}"]
        if self.page == 2:
            match self.behavior:
                case "limit-2":
                    return "word " * 7783
                case "silent-2":
                    self.layout, self.replies = at("text", 0) + at("text", 1), ["", " "]
                case "error-2":
                    raise ValueError("the answer broke off")
                case "empty-2":
                    return ""
                case "gpu-2":
                    raise RuntimeError("[METAL] Command buffer execution failed")
        return self.layout


def _read_with_the_real_library(folder: str) -> None:
    """The contract: run in a child with the model's loading replaced."""
    from pathlib import Path
    from types import SimpleNamespace

    from groundly_rag.extraction.extract_worker import _iter_paged_document_pages
    from groundly_rag.extraction.failures import PageFailed
    from mineru_vl_utils import mlx_compat
    from PIL import Image

    loaded = []

    def load(path, **kwargs):
        loaded.append(path)
        config = SimpleNamespace(text_config=SimpleNamespace(max_position_embeddings=16384))
        return SimpleNamespace(config=config), _Processor()

    mlx_compat.load_mlx_model = load
    os.environ["GROUNDLY_ENGINE_MODEL"] = folder
    model = Path(folder)
    client = mineru._client(model)
    assert mineru._client(model) is client
    assert loaded == [str(model)]
    assert {p.max_new_tokens for p in client.sampling_params.values()} == {8192}
    assert set(client.helper.sampling_params) == set(client.sampling_params)

    client.client.processor = _Processor()
    _check_what_the_model_is_sent(client)

    def read(layout, replies, size=(1000, 1000)):
        client.client.predict = lambda image, prompt, params: layout
        client.client.batch_predict = lambda images, prompts, params: list(replies[: len(images)])
        Image.new("RGB", size, "white").save("page.png")
        found = list(mineru.read_pages(Path("page.png"), [1], None))
        [page] = _iter_paged_document_pages(found, expected_pages=[1])
        return found[0][1], page.blocks

    doc, [block] = read(at("table", 0), ["<fcel>alpha<fcel>beta<nl>"])
    assert (len(doc.tables), len(doc.tables[0].data.table_cells), block.text) == (
        1,
        2,
        "alpha\tbeta",
    )
    doc, blocks = read(
        box("table", 100, 100, 900, 500) + box("table", 100, 101, 900, 501),
        ["<fcel>alpha<fcel>beta<nl>"],
    )
    assert [b.text for b in blocks] == ["alpha\tbeta"]

    # formulas stay as the model wrote them
    for formula in ("x_{1}_{2} + y", "a_{i}_{j} = 3"):
        _, [block] = read(at("equation", 0), [formula])
        assert block.text == formula, block.text
    _, blocks = read(
        box("equation_block", 100, 0, 900, 300)
        + box("equation", 100, 0, 900, 100)
        + box("equation", 100, 150, 900, 250),
        ["a = 1", "b = 2"],
    )
    assert [b.text for b in blocks] == ["a = 1", "b = 2"]

    for reply, text in COVERED_ROWS:
        _, [block] = read(at("table", 0), [reply])
        assert block.text == text, (reply, block.text)

    # pads every crop to a fiftieth of its width: refused before the library makes any
    try:
        read(at("table", 0), ["<fcel>a<nl>"], (300_000, 100))
        raise AssertionError("a strip was read")
    except PageFailed as error:
        assert "so long and narrow" in str(error), error

    wrong = []
    for case in [c for c in UNREADABLE if c.for_the_library]:
        try:
            read(case.layout, case.replies, case.size)
            wrong.append((case.name, "read"))
        except PageFailed as error:
            if str(error) != "page 1: MinerU's answer couldn't be read":
                wrong.append((case.name, str(error)))
    for case in [c for c in EMPTY_PAGES if c.for_the_library]:
        try:
            _, blocks = read(case.layout, case.replies, case.size)
            if blocks:
                wrong.append((case.name, "has text"))
        except PageFailed as error:
            wrong.append((case.name, str(error)))
    assert not wrong, wrong
    client.helper.parse_layout_output("secret words")


def _check_what_the_model_is_sent(client) -> None:
    """A page with a text and a table: each call's picture, prompt and sampling parameters."""
    from pathlib import Path

    from PIL import Image, ImageDraw

    sent = []

    def predict(image, prompt, params):
        sent.append((image, prompt, params))
        return at("text", 1) + at("table", 3)

    def batch_predict(images, prompts, params):
        sent.extend(zip(images, prompts, params, strict=True))
        return ["words", "<fcel>alpha<nl>"]

    client.client.predict, client.client.batch_predict = predict, batch_predict
    page = Image.new("RGB", (1000, 1000), "white")
    draw = ImageDraw.Draw(page)
    draw.rectangle((100, 100, 899, 179), fill="red")
    draw.rectangle((100, 300, 899, 379), fill="blue")
    page.save("page.png")
    list(mineru.read_pages(Path("page.png"), [1], None))

    layout, text, table = sent
    assert "Layout" in layout[1] and "Text Recognition" in text[1], (layout[1], text[1])
    assert "Table Recognition" in table[1], table[1]
    for (_, _, params), kind in zip(sent, ("[layout]", "[default]", "table"), strict=True):
        assert params == client.helper.sampling_params[kind], (kind, params)
        assert params.max_new_tokens == 8192, (kind, params)
    assert text[2].frequency_penalty and table[2].presence_penalty  # the library's own, kept
    for (picture, _, _), colour in zip((text, table), ((255, 0, 0), (0, 0, 255)), strict=True):
        assert (picture.size, picture.getcolors()) == ((800, 80), [(64000, colour)])


if __name__ == "__main__":
    behavior = sys.argv[1]
    if behavior == "contract":
        _read_with_the_real_library(sys.argv[2])
    else:
        fake = _ByPage(behavior)
        mineru._client = lambda model: fake
        serve_stdio()
