"""The chores' fixed tools, skills and prompts."""

from groundly_server.modules.runs.domain import SKILLS, TOOLS, prompt

# v1's text (`git show d4cc0fb:groundly/web/runs.py`), written out so a change to it is deliberate.
_END = (
    " Finish with at most three plain sentences for the student: what was stored or graded,"
    " and what was rejected. Do not tell them to run any command, and do not call any"
    " question, answer key or verdict verified."
)
_LEAF = (
    'This is a page run. Follow the groundly-questions skill for subject "os-101", topic id 7:'
    " bring that topic to 10 questions." + _END
)
_BIG = (
    'This is a page run. Follow the groundly-questions skill for subject "os-101": for each'
    " subtopic of topic id 7 that has fewer than 10 questions (see `progress`), bring it to"
    " 10 questions." + _END
)
_GRADE = (
    'This is a page run. Follow the groundly-grade skill for subject "os-101": review every'
    " written answer awaiting review, calling `review_answers` until `remaining` is 0." + _END
)
_MAP = (
    'This is a page run. Create the first topic map for subject "os-101" using the packaged '
    'groundly-map skill. Start directly with outline for "os-101". Skip the interactive '
    "connection and subject checks, indexing, subagents, and remapping. Use only the supplied "
    "tools. If outline shows a map or submit_tree returns map_already_exists, stop." + _END
)


def test_each_flow_has_exactly_its_tools():
    assert TOOLS == {
        "map": ("outline", "search", "get_page", "submit_tree"),
        "write": ("topic", "progress", "search", "get_page", "submit_questions"),
        "grade": ("answers_to_review", "review_answers", "get_page"),
    }
    assert SKILLS == {
        "map": "groundly-map",
        "write": "groundly-questions",
        "grade": "groundly-grade",
    }


def test_no_flow_may_remove_questions_or_list_subjects():
    for tools in TOOLS.values():
        assert not {"remove_questions", "list_subjects"} & set(tools)


def test_the_prompts_are_v1s_text():
    assert prompt("write", "os-101", 7, big=False) == _LEAF
    assert prompt("write", "os-101", 7, big=True) == _BIG
    assert prompt("grade", "os-101", None, big=False) == _GRADE
    assert prompt("map", "os-101", None, big=False) == _MAP


def test_a_big_topic_gets_the_subtopic_prompt():
    assert "for each subtopic of topic id 7" in prompt("write", "os-101", 7, big=True)
    assert "for each subtopic" not in prompt("write", "os-101", 7, big=False)
