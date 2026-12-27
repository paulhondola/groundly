"""Stored passages are looked for again in the revision their file has now."""

import logging

import pytest
from groundly_contracts.rag import RagChunk, RagPageRequest, RagPageResponse
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import RagFailed
from groundly_server.modules.grounding.adapters import SqlMapStore
from groundly_server.modules.grounding.application import Revalidator
from groundly_server.modules.grounding.domain import (
    Confirmation,
    Passage,
    PlannedTopic,
    Unconfirmed,
)
from groundly_server.modules.subjects import Manifest
from groundly_server.modules.subjects.adapters import FileRegistry

from tests.server.material_rows import change_material, insert_material, use_by_line

NOW = "b" * 64


def _pending(handle, path="a.pdf", text="circular wait", page=2):
    return Unconfirmed(handle, "course", path, NOW, page, text)


def _chunk(text="circular wait", page=2, sha=NOW):
    return RagChunk(page=page, heading_path=None, text=text, sha256=sha, handle=_handle(page, text))


def _handle(page, text="circular wait"):
    """The handle the text has on that page of the new revision."""
    return f"{page:02d}{len(text):02d}".ljust(16, "0")


class Store:
    def __init__(self, *pending):
        self.pending = list(pending)
        self.confirmed = []

    async def unconfirmed(self, subject):
        return "default", self.pending

    async def confirm(self, subject, confirmations):
        self.confirmed += confirmations


class Pages:
    def __init__(self, **files):
        self.files = files  # by the path's stem: its chunks, or the failure to read it
        self.requests = []

    async def page(self, request):
        self.requests.append(request)
        chunks = self.files[request.relative_path.removesuffix(".pdf")]
        if isinstance(chunks, Exception):
            raise chunks
        return RagPageResponse(chunks=chunks)


async def _revalidate(store, pages):
    await Revalidator(store, pages).revalidate("os")
    return store.confirmed


async def test_each_changed_file_is_read_once_and_whole():
    store = Store(_pending("h1"), _pending("h2", text="fork"), _pending("h3", "b.pdf"))
    pages = Pages(a=[_chunk(), _chunk("fork", 3)], b=[_chunk(page=1)])
    assert await _revalidate(store, pages) == [
        Confirmation("h1", NOW, 2, _handle(2)),
        Confirmation("h2", NOW, 3, _handle(3, "fork")),
        Confirmation("h3", NOW, 1, _handle(1)),
    ]
    assert pages.requests == [
        RagPageRequest(representation="default", subject="os", source="course", relative_path=path)
        for path in ("a.pdf", "b.pdf")
    ]


async def test_nothing_unconfirmed_reads_nothing():
    pages = Pages()
    assert await _revalidate(Store(), pages) == []
    assert pages.requests == []


@pytest.mark.parametrize("text", ["circular wait ", "Circular wait", "circular"])
async def test_only_identical_text_confirms(text):
    assert await _revalidate(Store(_pending("h1")), Pages(a=[_chunk(text)])) == []


@pytest.mark.parametrize("pages, expected", [((1, 2, 3), 2), ((3, 4), 3)])
async def test_the_original_page_wins_then_the_first_match(pages, expected):
    found = await _revalidate(Store(_pending("h1")), Pages(a=[_chunk(page=p) for p in pages]))
    # the handle is the one of the passage on the page it chose
    assert [(c.page, c.new_handle) for c in found] == [(expected, _handle(expected))]


@pytest.mark.parametrize("chunks", [[_chunk(sha="c" * 64)], []])
async def test_a_reply_at_another_revision_confirms_nothing(chunks):
    assert await _revalidate(Store(_pending("h1")), Pages(a=chunks)) == []


async def test_a_file_that_cannot_be_read_is_logged_by_type_and_the_next_is_checked(caplog):
    store = Store(_pending("h1", "secret.pdf"), _pending("h2", "b.pdf"))
    pages = Pages(secret=RagFailed("could not read course/secret.pdf"), b=[_chunk()])
    with caplog.at_level(logging.WARNING):
        assert await _revalidate(store, pages) == [Confirmation("h2", NOW, 2, _handle(2))]
    assert "RagFailed" in caplog.text and "secret" not in caplog.text


async def test_revalidation_reads_the_courses_index(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    database = SubjectDatabase(tmp_path)
    with database.engine("os").begin() as conn:
        insert_material(conn, "a.pdf")
        use_by_line(conn)
    store = SqlMapStore(database)
    passage = Passage("h1", "course", "a.pdf", "s1", 2, None, "circular wait")
    await store.replace("os", "by-line", [PlannedTopic(None, "One", "s", (passage,), ())], ())
    with database.engine("os").begin() as conn:
        change_material(conn, "a.pdf", index="by-line", sha256=NOW)
    pages = Pages(a=[_chunk()])

    await Revalidator(store, pages).revalidate("os")

    (request,) = pages.requests
    assert request.representation == "by-line"
