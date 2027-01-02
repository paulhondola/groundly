"""The help of `groundly index --index`, which says what choosing an index costs."""

INDEX_HELP = (
    "Which index to build or update; without it, the course's own. `fixed` splits "
    "text into equal windows: it keeps few of the headings of notes, so a map made from "
    "them is coarser, and an edit to a file marks a citation changed only when its own "
    "window was edited. "
    "`mineru` (experimental) reads PDFs and images with the MinerU model. It missed checks "
    "that the standard index passes: one topic of 47 in one course, and two more of 80 "
    "questions than the standard index. A first reading took 28 to 35 times as long as the "
    "standard one, and at its peak about 10 GB of memory, on a Mac with 16 GB. Accuracy on "
    "pictures of pages, where 1.00 is perfect: English 0.93 (Docling 0.97), Romanian 0.96 "
    "(Docling 0.94). These come from clean pages and don't hold for bad scans, photos or "
    "handwriting, and MinerU's makers don't list Romanian among its languages. The standard "
    "index copies the text of a digital PDF, where MinerU reads a picture of it and can get "
    # Typer reads an unescaped [research] as a style tag and drops it.
    "a word wrong. It needs `groundly\\[research]`; get its model with "
    "`groundly models install mineru`."
)
