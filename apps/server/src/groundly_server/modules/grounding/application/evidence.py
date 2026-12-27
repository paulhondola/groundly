"""What both gates share: keeping stored passages current as their files are indexed again."""

import logging
from typing import Any

from groundly_contracts.rag import RagPageRequest, RelativeFile

from groundly_server.infra.workers import RagFailed
from groundly_server.modules.grounding.domain import (
    Confirmation,
    Evidence,
    Files,
    Unconfirmed,
    file_state,
)
from groundly_server.modules.grounding.ports import CourseFiles, MapStore, PassagePages
from groundly_server.modules.retrieval import citation_uri
from groundly_server.modules.subjects import (
    Material,
    SubjectName,
    SubjectNotFound,
    coverage,
    unread_cause,
)

log = logging.getLogger(__name__)


def known_subject(files: CourseFiles, raw: str) -> str:
    subject = SubjectName.parse(raw)
    if not files.exists(subject):
        raise SubjectNotFound(subject)
    return subject


class Revalidator:
    """Confirms stored passages whose exact text survives in their file's new revision."""

    def __init__(self, store: MapStore, pages: PassagePages) -> None:
        self._store = store
        self._pages = pages

    async def revalidate(self, subject: str) -> None:
        by_file: dict[tuple[str, str], list[Unconfirmed]] = {}
        index, unconfirmed = await self._store.unconfirmed(subject)
        for waiting in unconfirmed:
            by_file.setdefault((waiting.source, waiting.relative_path), []).append(waiting)
        for (source, relative_path), snapshots in by_file.items():
            try:
                response = await self._pages.page(
                    RagPageRequest(
                        subject=subject,
                        representation=index,
                        source=source,
                        relative_path=relative_path,
                    )
                )
            except RagFailed as exc:
                # The type only: the message can name the file.
                log.warning("could not recheck evidence in %s: %s", subject, type(exc).__name__)
                continue
            confirmations = []
            for s in snapshots:
                found = [c for c in response.chunks if (c.sha256, c.text) == (s.sha256, s.text)]
                if found:
                    chosen = next((c for c in found if c.page == s.page), found[0])
                    confirmations.append(
                        Confirmation(s.handle, s.sha256, chosen.page, chosen.handle)
                    )
            await self._store.confirm(subject, confirmations)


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
