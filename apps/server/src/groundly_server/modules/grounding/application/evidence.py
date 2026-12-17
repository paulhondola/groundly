"""What both gates share: keeping stored passages current as their files are indexed again."""

import logging

from groundly_contracts.rag import RagPageRequest

from groundly_server.infra.workers import RagFailed
from groundly_server.modules.grounding.domain import REPRESENTATION, Confirmation, Unconfirmed
from groundly_server.modules.grounding.ports import MapStore, PassagePages

log = logging.getLogger(__name__)


class Revalidator:
    """Confirms stored passages whose exact text survives in their file's new revision."""

    def __init__(self, store: MapStore, pages: PassagePages) -> None:
        self._store = store
        self._pages = pages

    async def revalidate(self, subject: str) -> None:
        by_file: dict[tuple[str, str], list[Unconfirmed]] = {}
        for waiting in await self._store.unconfirmed(subject):
            by_file.setdefault((waiting.source, waiting.relative_path), []).append(waiting)
        for (source, relative_path), snapshots in by_file.items():
            try:
                response = await self._pages.page(
                    RagPageRequest(
                        subject=subject,
                        representation=REPRESENTATION,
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
                pages = [
                    c.page for c in response.chunks if (c.sha256, c.text) == (s.sha256, s.text)
                ]
                if pages:
                    page = s.page if s.page in pages else pages[0]
                    confirmations.append(Confirmation(s.handle, s.sha256, page))
            await self._store.confirm(subject, confirmations)
