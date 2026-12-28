"""The measures of the accuracy benchmark. They were fixed before any page was read, and don't
change after a result is seen."""

import random
import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from statistics import fmean

from bench.retrieval.run import _percentile

RESAMPLES = 10_000
SEED = 0
_CEDILLA = str.maketrans("şţ", "șț")
_ROMANIAN = frozenset("ăâîșț")
_WORD = re.compile(r"[^\W\d_]{3,}")


def words(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text).lower().translate(_CEDILLA)
    text = text.replace("<!-- image -->", " ")
    text = re.sub(r"\]\([^)]*\)", "]", text)  # a link keeps its label and loses its target
    return _WORD.findall(re.sub(r"[#*|`]", "", text))


@dataclass(frozen=True)
class PageScore:
    f1: float
    precision: float
    recall: float
    pair_f1: float
    romanian: tuple[int, int]  # words with a Romanian letter: right, of how many


def _overlap(reference: Sequence, read: Sequence) -> tuple[float, float, float]:
    """Precision, recall and F1 of two multisets."""
    if not reference or not read:
        both = float(not reference and not read)
        return both, both, both
    common = (Counter(reference) & Counter(read)).total()
    precision, recall = common / len(read), common / len(reference)
    return precision, recall, 2 * precision * recall / (precision + recall) if common else 0.0


def score(reference: str, read: str | None) -> PageScore:
    """`read` is None for a page that failed, which scores 0 even against an empty reference."""
    wanted = words(reference)
    romanian = [word for word in wanted if _ROMANIAN.intersection(word)]
    if read is None:
        return PageScore(0.0, 0.0, 0.0, 0.0, (0, len(romanian)))
    got = words(read)
    precision, recall, f1 = _overlap(wanted, got)
    *_, pair_f1 = _overlap(list(pairwise(wanted)), list(pairwise(got)))
    right = (Counter(romanian) & Counter(got)).total()
    return PageScore(f1, precision, recall, pair_f1, (right, len(romanian)))


def interval(differences: Sequence[float]) -> tuple[float, float, float]:
    """The mean difference and its 95% interval, by resampling the pages."""
    pick = random.Random(SEED)
    means = [fmean(pick.choices(differences, k=len(differences))) for _ in range(RESAMPLES)]
    return fmean(differences), _percentile(means, 0.025), _percentile(means, 0.975)
