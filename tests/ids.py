"""A test that takes an ID from a tool and uses it over HTTP, or the other way round."""

from dataclasses import replace
from pathlib import Path

from groundly_contracts.ids import CourseId
from groundly_server.infra.subject_db import marker_at


def number(text: str) -> int:
    return CourseId.parse(text).number


def tagged(number: int, marker: str) -> str:
    return str(CourseId.of(number, marker))


def present(home: Path, number: int, subject: str = "os") -> CourseId:
    """The ID that the course now at the name shows for a stored number."""
    marker = marker_at(home / "subjects" / subject)
    assert marker is not None
    return CourseId.of(number, marker)


def present_tree(home: Path, topics, subject: str = "os") -> list:
    """TopicDrafts or PlannedTopics whose stored numbers become the present course's IDs."""

    def one(topic):
        kept = present(home, topic.id, subject) if isinstance(topic.id, int) else topic.id
        return replace(topic, id=kept, subtopics=tuple(map(one, topic.subtopics)))

    return [one(topic) for topic in topics]


async def own_topic(mcp, subject: str) -> str:
    """The first topic's ID in this course: another course's doesn't name it."""
    outline = await mcp.call_tool("outline", {"subject": subject})
    return outline.structured_content["topics"][0]["id"]
