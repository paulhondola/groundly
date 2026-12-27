"""What both gates and the reads of their passages share."""

from typing import Any

from groundly_contracts.rag import RelativeFile

from groundly_server.modules.grounding.domain import Evidence, Files, file_state
from groundly_server.modules.grounding.ports import CourseFiles
from groundly_server.modules.retrieval import citation_uri
from groundly_server.modules.subjects import (
    Material,
    SubjectName,
    SubjectNotFound,
    coverage,
    unread_cause,
)


def known_subject(files: CourseFiles, raw: str) -> str:
    subject = SubjectName.parse(raw)
    if not files.exists(subject):
        raise SubjectNotFound(subject)
    return subject


def file_states(subject: str, materials: list[Material]) -> Files:
    return {
        (m.source, m.relative_path): file_state(
            subject,
            sha256=m.sha256,
            available=m.available,
            status=m.status,
            # A material keeps no revision of an outdated outcome, only that there is one.
            outcome_sha256="" if m.changed else None if m.status is None else m.sha256,
            error=m.error,
            unread_cause=unread_cause,
        )
        for m in materials
    }


def outcome_times(materials: list[Material]) -> dict[tuple[str, str], str]:
    """When each searchable file's outcome was written, by (source, relative path). Read before
    RAG is asked, so a file indexed again meanwhile is told apart."""
    return {
        (m.source, m.relative_path): m.indexed_at
        for m in materials
        if m.searchable and m.indexed_at is not None
    }


def leave_out(materials: list[Material]) -> list[RelativeFile]:
    """The files a gate's search must not return."""
    return [
        RelativeFile(source=m.source, relative_path=m.relative_path)
        for m in materials
        if not m.searchable
    ]


def files_waiting(before: list[Material], after: list[Material]) -> bool:
    """Whether a file was waiting at either read, so that what a gate didn't find may be in it."""
    return any(m.waiting for m in before) or coverage(after, before).waiting > 0


def topic_source(subject: str, present: dict[str, bool], s: Evidence) -> dict[str, Any]:
    """What the map and the bank both show of a stored passage."""
    return {
        # A link only while it resolves to the stored text: current, in a file indexed in full.
        "uri": citation_uri(subject, s.source, s.relative_path, s.page)
        if s.state == "current" and s.indexed
        else None,
        "source": s.source,
        "relative_path": s.relative_path,
        "page": s.page,
        "heading_path": s.heading_path,
        "text": s.text,
        "state": s.state,
        # "removed" is exactly a file the last scan did not find.
        "available": s.state != "removed" and present.get(s.source, False),
    }
