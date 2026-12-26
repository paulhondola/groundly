from collections import Counter

import pytest
from groundly_contracts.api import (
    FusedPlace,
    HitExplain,
    SearchHit,
    SearchResult,
    SearchSettings,
)

from bench.retrieval import fusion
from bench.retrieval.fusion import BASELINE, against, methods_of, reciprocal, sign_test

# Invented names: the script may know the baseline's only.
OTHERS = ("late", "shifted")
# Passage IDs in each method's order. Passage 0 is the one on the labelled page: it comes first,
# 20th and 45th. Of the first 12 they share 0 and 6 with the baseline.
ORDERS = {
    BASELINE: list(range(50)),
    "late": [*range(31, 50), *range(31)],
    "shifted": [*range(6, 50), *range(6)],
}


def test_reciprocal_place_counts_the_first_page_within_one():
    miss, hit = ("other.pdf", 3), ("file.pdf", 4)  # one page off still counts
    hits = [
        [hit],
        [miss] * 19 + [hit, hit],
        [miss] * 49 + [hit],
        [("other.pdf", 3)],
        [],
    ]
    labelled = [{"file": "file.pdf", "page": 3}] * len(hits)
    assert reciprocal(labelled, hits) == [1, 0.05, 0.02, 0, 0]


@pytest.mark.parametrize(
    ("better", "worse", "p"),
    [(6, 0, 0.03125), (5, 0, 0.0625), (14, 4, 0.0309), (0, 6, 0.03125), (0, 0, 1.0)],
)
def test_sign_test_is_two_sided_and_ignores_equal_queries(better, worse, p):
    assert sign_test(better, worse) == pytest.approx(p, abs=1e-4)


def test_against_reads_the_result_as_the_spec_says():
    def verdict(*gains: tuple[int, float]) -> str:
        """The verdict on 50 queries that start at 0.5 and change by `gains`: (how many, by what)."""
        changes = [by for count, by in gains for _ in range(count)]
        changes += [0.0] * (50 - len(changes))
        return against([0.5] * 50, [0.5 + by for by in changes])["verdict"]

    assert verdict((6, 0.1)) == "better"
    assert verdict((6, -0.1)) == "worse"
    assert verdict((5, 0.1)) == "not distinguishable on 50 queries"
    assert verdict((14, 0.01), (4, -0.4)) == "mixed: more queries better, but a lower mean"
    assert verdict((14, -0.01), (4, 0.4)) == "mixed: more queries worse, but a higher mean"

    base, other = [0.5] * 50, [1.0] * 6 + [0.25] * 2 + [0.5] * 42
    first = against(base, other)
    assert (first["better"], first["worse"], first["equal"]) == (6, 2, 42)
    assert first["difference"] == pytest.approx(0.05)
    low, high = first["interval"]
    assert low < first["difference"] < high
    assert against(base, other)["interval"] == first["interval"]
    assert against(base, base)["interval"] == [0.0, 0.0]


class FakeClient:
    """`Client.search`'s signature over `ORDERS`, on a clock that only searches advance."""

    def __init__(self, used: str | None = None) -> None:
        self.calls: list[tuple] = []
        self.now = 0.0
        self.used = used  # the method a named search reports instead of the one asked for

    def search(
        self,
        subject: str,
        query: str,
        k: int = 8,
        *,
        explain: bool = False,
        rerank: bool = True,
        profile: str | None = None,
    ) -> SearchResult:
        self.calls.append((query, k, explain, rerank, profile))
        method = profile or BASELINE
        self.now += (list(ORDERS).index(method) + 1) / 1000
        ids = ORDERS[method][:k]
        hits = [
            SearchHit(
                uri=f"groundly://apd/s/{i}",
                handle=f"h{i}",
                source="s",
                relative_path="file.pdf" if i == 0 else "other.pdf",
                page=3,
                heading_path=None,
                text="passage",
                score=1.0,
                available=True,
            )
            for i in ids
        ]
        explained = [
            HitExplain(
                channels={},
                fused_score=1.0,
                fused_rank=1,
                other_methods={name: FusedPlace(score=1.0, rank=1) for name in OTHERS},
            )
            for _ in ids
        ]
        return SearchResult(
            subject=subject,
            query=query,
            hits=hits,
            explain=explained if explain else None,
            waiting=0,
            failed=0,
            settings=SearchSettings(
                profile=method,
                channels=["dense"],
                depth=50,
                fusion=self.used if profile and self.used else method,
                rerank_pool=max(k, 12) if rerank else None,
            ),
        )


LABELLED = [{"query": f"query {i}", "file": "file.pdf", "page": 3} for i in range(50)]


def test_methods_come_from_the_reply():
    client = FakeClient()
    assert methods_of(client.search("apd", "q", explain=True)) == [BASELINE, *OTHERS]
    # without an explained hit nothing names the other methods
    with pytest.raises(SystemExit):
        methods_of(client.search("apd", "q"))
    # and a comparison without its baseline is none
    other = client.search("apd", "q", explain=True, profile="late")
    with pytest.raises(SystemExit):
        methods_of(other)


def test_the_measurement_searches_every_method_the_same_way(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(fusion, "perf_counter", lambda: client.now)

    out = fusion._measure(client, LABELLED)

    first, *rest = client.calls
    assert (first[2], first[4]) == (True, None)  # explained, without a profile
    assert Counter((k, explain, rerank, profile) for _, k, explain, rerank, profile in rest) == {
        (k, False, rerank, method): count
        for method in ORDERS
        for k, rerank, count in ((50, False, 50), (12, True, 50), (8, False, 6 * 50))
    }
    timed = rest[-6 * 50 * 3 :]
    assert all((k, rerank) == (8, False) for _, k, _, rerank, _ in timed)
    # the methods take turns at each query, and each of them goes first
    turns = [timed[i : i + 3] for i in range(0, len(timed), 3)]
    assert all(len({query for query, *_ in turn}) == 1 for turn in turns)
    assert {turn[0][4] for turn in turns} == set(ORDERS)

    rows = out["methods"]
    assert list(rows) == [BASELINE, *OTHERS]
    assert [rows[m]["main"] for m in rows] == pytest.approx([1.0, 0.05, 1 / 45])
    assert [rows[m]["mrr_within1@8"] for m in rows] == [1.0, 0.0, 0.0]
    assert [rows[m]["hit_exact@8"] for m in rows] == [1.0, 0.0, 0.0]
    assert [rows[m]["median_ms"] for m in rows] == pytest.approx([1.0, 2.0, 3.0])
    assert [rows[m]["timed"] for m in rows] == [5 * 50] * 3  # the first round isn't counted
    assert rows["late"]["handles"][0] == [f"h{i}" for i in range(31, 43)]
    assert rows["late"]["settings"]["reranked"]["rerank_pool"] == 12
    assert rows["late"]["settings"]["fused"]["rerank_pool"] is None

    assert list(out["against"]) == list(OTHERS)
    assert out["against"]["late"]["verdict"] == "worse"
    assert (out["against"]["late"]["shared_mean"], out["against"]["late"]["shared_lowest"]) == (
        0,
        0,
    )
    assert out["against"]["shifted"]["shared_mean"] == 6

    screen = fusion.table(out)
    assert "| late | 0.050 |" in screen
    assert "query" not in screen.replace("queries", "")
    assert ".pdf" not in screen


def test_a_search_that_used_another_method_stops_the_run():
    with pytest.raises(SystemExit, match="used"):
        fusion._measure(FakeClient(used="late"), LABELLED)
