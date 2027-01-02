"""The help of `groundly index --index`, which says what choosing an index costs."""

INDEX_HELP = (
    "Which index to build or update; without it, the course's own. `fixed` splits "
    "text into equal windows: it keeps few of the headings of notes, so a map made from "
    "them is coarser, and an edit to a file marks a citation changed only when its own "
    "window was edited."
)
