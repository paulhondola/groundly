"""The chores' fixed tools, skills and prompts."""

import re

import pytest
from groundly_contracts.skills import skill_text
from groundly_server.modules.runs.domain import SKILLS, TOOLS, prompt

# Written out so that a change to a prompt is deliberate.
_END = (
    " Finish with at most three plain sentences for the student: what was stored or graded,"
    " and what was rejected. Do not tell them to run any command, and do not call any"
    " question, answer key or verdict verified."
)
_SCOPED = (
    " Skip the skill's connection, subject and map checks. Use only the supplied tools, and use"
    " `progress` where the skill or a tool says `outline`."
)
_LEAVE_OUT = (
    " If `submit_questions` refuses a question with `index_incomplete`, call `topic` again,"
    " submit it once more with the handles it gives, and leave it out if it is refused again,"
    " submit the rest, and tell the student what is missing."
)
_LEAF = (
    'This is a page run. Follow the groundly-questions skill for subject "os-101", topic id 7-k7f3:'
    " bring that topic to 10 usable questions. Usable questions are `question_count` minus"
    " `changed_question_count`." + _SCOPED + _LEAVE_OUT + _END
)
_BIG = (
    'This is a page run. Follow the groundly-questions skill for subject "os-101": for each'
    " subtopic of topic id 7-k7f3 that has fewer than 10 usable questions (see `progress`), bring it"
    " to 10 usable questions. Usable questions are `question_count` minus"
    " `changed_question_count`." + _SCOPED + _LEAVE_OUT + _END
)
_GRADE = (
    'This is a page run. Follow the groundly-grade skill for subject "os-101": review every'
    " written answer awaiting review. Get them with `answers_to_review`, record your verdicts"
    " with `review_answers`, and repeat until `answers_to_review` returns no answers. Skip the"
    " skill's connection and subject checks. Use only the supplied tools." + _END
)
_MAP = (
    'This is a page run. Create the first topic map for subject "os-101" using the packaged '
    'groundly-map skill. Start directly with outline for "os-101". Skip the interactive '
    "connection and subject checks, indexing, subagents, and remapping. Use only the supplied "
    "tools. Files may still be waiting to be indexed, and this run can't index them. If "
    "submit_tree refuses topics with `index_incomplete`, leave those topics out, submit the "
    "rest, and tell the student which topics are missing. If no topic is left, stop and say so. "
    "If outline shows a map or submit_tree returns map_already_exists, stop." + _END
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


def test_each_prompt_is_fixed_text():
    assert prompt("write", "os-101", "7-k7f3", big=False) == _LEAF
    assert prompt("write", "os-101", "7-k7f3", big=True) == _BIG
    assert prompt("grade", "os-101", None, big=False) == _GRADE
    assert prompt("map", "os-101", None, big=False) == _MAP


# What each skill's connection check asks for and its flow does not have.
_WAIVED = {
    "map": {"list_subjects"},
    "write": {"list_subjects", "outline"},
    "grade": {"list_subjects"},
}


@pytest.mark.parametrize("flow", list(TOOLS))
def test_every_tool_a_skill_checks_for_is_granted_or_waived(flow):
    text = skill_text(SKILLS[flow])
    (check,) = re.findall(r"If the (.*?) tools are not available", text)
    required = set(re.findall(r"`(\w+)`", check))
    assert required
    assert required - set(TOOLS[flow]) == _WAIVED[flow]
    said = prompt(flow, "os-101", "7-k7f3" if flow == "write" else None, big=False)
    assert "connection" in said and "subject checks" in said.replace("subject and map", "subject")
    assert "Use only the supplied tools" in said


@pytest.mark.parametrize("big", [False, True], ids=["leaf", "big"])
def test_a_write_run_is_told_what_to_use_for_outline(big):
    said = prompt("write", "os-101", "7-k7f3", big)
    assert "use `progress` where the skill or a tool says `outline`" in said


def test_a_big_topic_gets_the_subtopic_prompt():
    assert "for each subtopic of topic id 7-k7f3" in prompt("write", "os-101", "7-k7f3", big=True)
    assert "for each subtopic" not in prompt("write", "os-101", "7-k7f3", big=False)
