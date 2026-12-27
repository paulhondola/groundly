"""Presets only tests have."""

from groundly_rag.chunking import Chunker, Passage, SourceSpan, StructuralChunker
from groundly_rag.engines import Engine
from groundly_rag.models.catalog import ModelFile, ModelSpec
from groundly_rag.presets import PRESETS, BuiltWith, Preset


class _ByLine:
    """One passage per line of a page; splitting a page calls the shared embedder once."""

    def __init__(self, tokenizer, embedder) -> None:
        self._tokenizer = tokenizer
        self._embedder = embedder

    def chunks(self, page):
        found = []
        for block in page.blocks:
            start = 0
            for line in block.text.split("\n"):
                if line.strip():
                    found.append(
                        Passage(
                            text=line,
                            ranking_text=line,
                            page=page.physical_page,
                            heading_path=block.heading_path,
                            source_spans=(
                                SourceSpan(block.order, start, start + len(line), block.locator),
                            ),
                            token_count=self._tokenizer.count_tokens(line),
                        )
                    )
                start += len(line) + 1
        self._embedder.encode([passage.text for passage in found])
        yield from found


BY_LINE = Preset("by-line", "By line", BuiltWith("lines", 1, {}), _ByLine)


def StubDefault(chunker: Chunker) -> Preset:
    """`default` with `chunker` in place of its own."""
    default = next(preset for preset in PRESETS if preset.name == "default")
    return Preset(default.name, default.title, default.built_with, lambda _t, _e: chunker)


def _read_in_the_child(path, pages, ocr_lang):
    raise AssertionError("only the extraction child reads pages")


THROWAWAY = Engine("throwaway", "Throwaway", lambda: "1", _read_in_the_child)
THROWAWAY_PRESET = Preset(
    "throwaway",
    "Throwaway",
    BuiltWith("structural", 1, {"size": 512, "overlap": 64}, "throwaway"),
    lambda tokenizer, _embedder: StructuralChunker(tokenizer, size=512, overlap=64),
)
# The throwaway engine's optional model, for the tests that give the engine one.
THROWAWAY_MODEL = ModelSpec(
    name="throwaway",
    files=(ModelFile("test/throwaway", "000000000001", "file.bin", 1, "0" * 64, "file.bin"),),
    finish=lambda _source, _out: None,
    engine_title="Throwaway",
)
