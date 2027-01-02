import asyncio
import json
from types import SimpleNamespace

import pytest

from bench import question_gate

# A topic id per leaf, and one leaf that holds no question, for the wrong citations.
TOPICS = [
    {"id": i, "title": title, "question_count": count, "subtopics": []}
    for i, (title, count) in enumerate([("a", 1), ("b", 1), ("c", 1), ("empty", 0)], start=1)
]


class Mcp:
    """Accepts every question; a page holds one passage, named after it, unless it is empty."""

    def __init__(self, empty: frozenset[str] = frozenset()) -> None:
        self.empty, self.calls = empty, []
        self.map = 0  # each accepted submit_tree stores the map again, under new topic ids

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    def topics(self) -> list[dict]:
        return [{**t, "id": t["id"] + 100 * self.map} for t in TOPICS]

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return SimpleNamespace(structured_content=self._answer(name, arguments))

    def _answer(self, name, arguments):
        if name == "get_page":
            file = arguments["uri"].split("/")[-1].split("#")[0]
            return {"result": [] if file in self.empty else [{"handle": file, "text": "w"}]}
        if name == "outline":
            return {"topics": self.topics(), "sources": [{"name": "src"}]}
        if name == "submit_tree":
            self.map += 1
            return {"accepted": True, "rejections": []}
        if name == "submit_questions" and arguments["topic_id"] not in [
            t["id"] for t in self.topics()
        ]:
            gone = {"reason": "unknown_topic_id", "detail": "no such topic"}
            rejected = [{"index": i, **gone} for i, _ in enumerate(arguments["questions"])]
            return {"accepted": [], "rejected": rejected}
        accepted = [{"index": i, "id": i} for i, _ in enumerate(arguments.get("questions", []))]
        return {"accepted": accepted, "rejected": []}

    def pages(self) -> list[str]:
        return [a["uri"] for name, a in self.calls if name == "get_page"]

    def submitted(self) -> list[dict]:
        return [a for name, a in self.calls if name == "submit_questions"]


def question(file: str, topic: str) -> dict:
    return {
        "topic": topic,
        "kind": "open",
        "stem": f"stem {file}",
        "code": None,
        "reference_answer": "r",
        "options": [],
        "cites": [{"file": file, "page": 1, "text": "w"}],
    }


@pytest.fixture
def course(tmp_path):
    """A course whose six files exist in its folder."""

    def make(mcp: Mcp, **kwargs) -> question_gate.Course:
        for n in range(6):
            (tmp_path / f"f{n}").touch()
        return question_gate.Course(mcp, "apd", tmp_path, **kwargs)

    return make


SIX = [question(f"f{n}", "abc"[n // 2]) for n in range(6)]


def test_a_question_without_a_passage_is_not_submitted(course):
    mcp = Mcp(empty=frozenset({"f1"}))
    questions = [question(f"f{n}", "a") for n in range(3)]
    tally = asyncio.run(question_gate._real(course(mcp), questions, TOPICS))
    assert (tally["submitted"], tally["accepted"]) == (3, 2)
    assert tally["rejected"] == {"no passage": 1}
    (call,) = mcp.submitted()
    assert [d["stem"] for d in call["questions"]] == ["stem f0", "stem f2"]


def test_a_question_on_a_failed_file_asks_for_no_page(course):
    mcp = Mcp()
    failed = course(mcp, failed=frozenset({"f0"}))
    tally = asyncio.run(question_gate._real(failed, [question("f0", "a")], TOPICS))
    assert (tally["submitted"], tally["rejected"]) == (1, {"no passage": 1})
    assert not mcp.pages()


def test_a_topic_whose_questions_all_lack_passages_submits_nothing(course):
    mcp = Mcp(empty=frozenset({"f0", "f1"}))
    questions = [question("f0", "a"), question("f1", "a")]
    tally = asyncio.run(question_gate._real(course(mcp), questions, TOPICS))
    assert (tally["submitted"], tally["accepted"]) == (2, 0)
    assert tally["rejected"] == {"no passage": 2}
    assert not mcp.submitted()


@pytest.mark.parametrize(
    ("failed", "reason"), [(frozenset(), "no topic"), (frozenset({"f0"}), "no passage")]
)
def test_a_question_whose_topic_is_gone_is_counted(course, failed, reason):
    mcp = Mcp()
    questions = [question("f0", "gone"), question("f1", "a")]
    tally = asyncio.run(question_gate._real(course(mcp, failed=failed), questions, TOPICS))
    assert (tally["submitted"], tally["accepted"]) == (2, 1)
    assert tally["rejected"] == {reason: 1}


def _wrong_handles(mcp: Mcp) -> list[list[str]]:
    return [d["handles"] for call in mcp.submitted() for d in call["questions"]]


def test_wrong_citations_come_only_from_questions_with_passages(course):
    mcp = Mcp(empty=frozenset({"f0", "f3"}))
    tally = asyncio.run(question_gate._wrong(course(mcp), SIX))
    assert tally["submitted"] == question_gate.ROUNDS * len(SIX)
    drawn = _wrong_handles(mcp)
    assert all(drawn)
    assert not {"f0", "f3"} & {h for handles in drawn for h in handles}


# What seed 0 draws for SIX, five rounds of six questions.
DRAWS = """
f5 f5 f0 f4 f3 f3
f4 f5 f4 f1 f1 f2
f3 f2 f4 f1 f2 f0
f2 f4 f5 f0 f2 f3
f4 f3 f5 f5 f2 f0
"""


def test_the_draws_are_unchanged_when_every_question_has_passages(course):
    mcp = Mcp()
    asyncio.run(question_gate._wrong(course(mcp), SIX))
    drawn = [h for handles in _wrong_handles(mcp)[: len(DRAWS.split())] for h in handles]
    assert len(DRAWS.split()) == question_gate.ROUNDS * len(SIX)
    assert drawn == DRAWS.split()


@pytest.mark.parametrize(
    ("accepted", "missing", "failures"),
    [(77, 3, ["77 of 80 real questions passed, needs 78"]), (78, 2, [])],
)
def test_the_limits_count_no_passage_as_not_accepted(monkeypatch, accepted, missing, failures):
    monkeypatch.setattr(question_gate, "_hardware_info", dict)  # it runs `uname`

    def tally(submitted, passed, rejected):
        return {"submitted": submitted, "accepted": passed, "rejected": rejected, "details": []}

    mapped = {"accepted_after_drop": True}
    out = {
        "apd": {
            "map": mapped,
            "real": tally(70, accepted - 10, {"no passage": missing}),
            "new": tally(20, 19, {}),
            "wrong": {**tally(350, 0, {}), "timed_s": 0.0},
            "wait": {"longest_s": 0.0},
        },
        "passc": {"map": mapped, "real": tally(10, 10, {})},
    }
    result, ok = question_gate._judge(out)
    assert (result["failures"], ok) == (failures, not failures)


def test_questions_go_to_the_topics_of_the_newest_map(course, monkeypatch, tmp_path):
    mcp = Mcp()
    built = course(mcp)
    client = SimpleNamespace(
        tree=lambda subject: SimpleNamespace(topics=[]), search=lambda subject, query: None
    )
    monkeypatch.setattr(question_gate, "McpClient", lambda *a, **k: mcp)
    monkeypatch.setattr(question_gate, "Client", lambda url: client)
    monkeypatch.setattr(question_gate, "REFERENCE", tmp_path)
    monkeypatch.setattr(question_gate, "QUESTIONS", tmp_path / "questions")
    for name, content in [
        ("topic-maps/apd", TOPICS),
        ("questions/apd", SIX),
        ("questions/apd-new", SIX),
    ]:
        path = tmp_path / f"{name}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(content))
    out = {"apd": {}, "decisions": {}}
    asyncio.run(question_gate._course("url", "apd", built.folder, out, frozenset()))
    for kind in ("real", "new"):
        assert (out["apd"][kind]["accepted"], out["apd"][kind]["rejected"]) == (len(SIX), {})
