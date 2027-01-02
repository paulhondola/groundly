"""Looks each citation without a handle that counts up by its text, after a run and in an
import."""

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path

from groundly_contracts.rag import RagCitation, RagCitationsRequest, RagIndexedFile

from groundly_server.infra.workers import IndexNotBuilt, IndexRefused, RagFailed, RagTimedOut
from groundly_server.modules.grounding.domain import Found, LookupFile, Wanted
from groundly_server.modules.grounding.ports import CitationSearch, CitationStore

log = logging.getLogger(__name__)
_BATCH = 500  # the most citations one request takes


class CitationNotFound(ValueError):
    """A current citation whose text isn't on its page. The message names no file."""

    def __init__(self, source: str, relative_path: str) -> None:
        super().__init__("a current citation's text isn't on its page")
        self.source = source
        self.relative_path = relative_path


class CitationLookup:
    def __init__(self, store: CitationStore, rag: CitationSearch) -> None:
        self._store = store
        self._rag = rag

    async def revalidate(
        self, subject: str, index: str, cancel: asyncio.Event | None = None
    ) -> None:
        """After a run of `index`. A file RAG fails on waits for the next run. Once `cancel` is
        set, the first lookup that runs out of time ends the recheck and is raised."""
        for file in await self._store.files(subject, index):
            try:
                await self._look_up(self._store, subject, index, file)
            except RagFailed as exc:
                # The type only: the message can name the file.
                log.warning("could not recheck evidence in %s: %s", subject, type(exc).__name__)
                if isinstance(exc, RagTimedOut) and cancel is not None and cancel.is_set():
                    raise

    async def before_switch(self, subject: str, index: str, file: RagIndexedFile) -> None:
        """Probes `index` even without citations, then looks up citations without a handle that
        counts there. Raises IndexNotBuilt or IndexRefused when RAG can't search the index; any
        other failure stops the lookup with a warning so the switch still happens."""
        try:
            await self._rag.find_citations(
                RagCitationsRequest(subject=subject, representation=index, file=file, citations=[])
            )
            for wanted_file in await self._store.files(subject, index):
                await self._look_up(self._store, subject, index, wanted_file)
        except (IndexNotBuilt, IndexRefused):
            raise
        except Exception as exc:  # noqa: BLE001 - the switch still happens; the next run retries
            log.warning("could not recheck evidence in %s: %s", subject, type(exc).__name__)

    async def missing(self, subject: str, index: str) -> dict[str, str]:
        """The current citations without a handle that `index` doesn't hold, by key, each with
        its file's revision. Stores nothing and lets every error through."""
        missing: dict[str, str] = {}
        for file in await self._store.files(subject, index):
            after = 0
            while wanted := await self._store.wanted(subject, index, file, after, _BATCH):
                after = wanted[-1].id
                if current := [w for w in wanted if w.current]:
                    places = await self._rag.find_citations(_request(subject, index, file, current))
                    for citation, place in zip(current, places, strict=True):
                        if place is None:
                            missing[citation.key] = file.sha256
        return missing

    async def check_import(
        self,
        staged_home: Path,
        subject: str,
        index: str,
        check: Callable[[], None],
        mark_missing: bool = False,
    ) -> None:
        """In a staged home, where every current citation must be found on the page it names.
        With `mark_missing`, a restore's, one that isn't is marked instead of refused.
        `check` is called before each request, and stops the lookup by raising."""
        store = self._store.at(staged_home)
        for file in await store.files(subject, index):
            await self._look_up(store, subject, index, file, str(staged_home), check, mark_missing)

    async def _look_up(
        self,
        store: CitationStore,
        subject: str,
        index: str,
        file: LookupFile,
        home: str | None = None,
        check: Callable[[], None] | None = None,
        mark_missing: bool = False,
    ) -> None:
        after = 0
        while wanted := await store.wanted(subject, index, file, after, _BATCH):
            after = wanted[-1].id
            if home is not None:  # an import check leaves a marked citation as it is
                wanted = [w for w in wanted if not w.marked]
                if not wanted:
                    continue
            if check is not None:
                check()
            places = await self._rag.find_citations(_request(subject, index, file, wanted, home))
            answers = []
            for citation, place in zip(wanted, places, strict=True):
                if place is None:
                    required = home is not None and citation.current
                    if required and not mark_missing:
                        raise CitationNotFound(file.source, file.relative_path)
                    answers.append(Found(citation.key, False, None, None, required))
                else:
                    handle = None if place.passage is None else place.passage.handle
                    answers.append(Found(citation.key, True, place.page, handle))
            await store.store(subject, index, file, answers)


def _request(
    subject: str, index: str, file: LookupFile, wanted: list[Wanted], home: str | None = None
) -> RagCitationsRequest:
    return RagCitationsRequest(
        home=home,
        subject=subject,
        representation=index,
        file=RagIndexedFile(
            source=file.source, relative_path=file.relative_path, sha256=file.sha256
        ),
        citations=[RagCitation(text=w.text, page=w.page, current=w.own_page) for w in wanted],
    )
