"""The lookup after a run and in an import: what RAG is asked, and what is stored of its answer."""

import asyncio
import logging
from pathlib import Path

import pytest
from groundly_contracts.rag import RagCitationPlace, RagIndexedFile, RagPassage
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.infra.workers import (
    IndexNotBuilt,
    IndexRefused,
    RagFailed,
    RagTimedOut,
    RagUnavailable,
)
from groundly_server.modules.grounding import CitationNotFound
from groundly_server.modules.grounding.adapters import SqlCitationStore
from groundly_server.modules.grounding.application import CitationLookup
from groundly_server.modules.grounding.domain import (
    Found,
    LookupFile,
    Passage,
    PlannedTopic,
    Wanted,
    shape,
)
from groundly_server.modules.subjects import Manifest
from groundly_server.modules.subjects.adapters import FileRegistry

from tests.server.material_rows import change_material, insert_material
from tests.server.present_stores import PresentMaps

SHA = "a" * 64
STAGED = Path("/staged")


def _file(path, source="course"):
    return LookupFile(source, path, SHA, "t")


def _wanted(n, current=False, marked=False):
    return Wanted(n, f"key-{n}", 2, f"text {n}", current, current, marked)


class Store:
    def __init__(self, **files):
        """By the path's stem, the citations wanted of each file."""
        self.citations = {_file(f"{stem}.pdf"): wanted for stem, wanted in files.items()}
        self.stored = []
        self.homes = []

    def at(self, home):
        self.homes.append(home)
        return self

    async def files(self, subject, index):
        return list(self.citations)

    async def wanted(self, subject, index, file, after, limit):
        return [w for w in self.citations[file] if w.id > after][:limit]

    async def store(self, subject, index, file, answers):
        self.stored.append((file.relative_path, list(answers)))


class Rag:
    """Answers each citation with `answer`, and fails for the paths in `failing`."""

    def __init__(self, answer=lambda citation: None, failing=()):
        self.requests = []
        self.answer = answer
        self.failing = failing

    async def find_citations(self, request):
        self.requests.append(request)
        if request.file.relative_path in self.failing:
            raise RagFailed(f"could not read course/{request.file.relative_path}")
        return [self.answer(c) for c in request.citations]


def _passage(text):
    return RagPassage(
        handle="0" * 16,
        source="course",
        relative_path="a.pdf",
        sha256=SHA,
        page=3,
        heading_path=None,
        text=text,
    )


async def test_one_request_names_one_file_at_the_stores_revision():
    store = Store(a=[_wanted(1), _wanted(2, current=True)], b=[_wanted(3)])
    answers = {"text 1": RagCitationPlace(page=3, passage=_passage("text 1"))}
    answers["text 2"] = RagCitationPlace(page=2, passage=None)
    rag = Rag(lambda c: answers.get(c.text))
    await CitationLookup(store, rag).revalidate("os", "by-line")

    first, second = rag.requests
    assert (first.home, first.subject, first.representation) == (None, "os", "by-line")
    assert (first.file.source, first.file.relative_path, first.file.sha256) == (
        "course",
        "a.pdf",
        SHA,
    )
    assert second.file.relative_path == "b.pdf"
    # texts, pages and whether they are current there, and no key
    assert [c.model_dump() for c in first.citations] == [
        {"text": "text 1", "page": 2, "current": False},
        {"text": "text 2", "page": 2, "current": True},
    ]
    assert "key-" not in first.model_dump_json()
    assert store.stored == [
        (
            "a.pdf",
            [Found("key-1", True, 3, "0" * 16), Found("key-2", True, 2, None)],
        ),
        ("b.pdf", [Found("key-3", False, None, None)]),
    ]


async def test_more_than_500_citations_are_all_answered():
    store = Store(a=[_wanted(n) for n in range(1, 502)])
    rag = Rag()
    await CitationLookup(store, rag).revalidate("os", "default")
    assert [len(r.citations) for r in rag.requests] == [500, 1]
    assert sum(len(answers) for _, answers in store.stored) == 501


async def test_a_file_rag_fails_on_is_logged_by_type_and_the_next_is_asked(caplog):
    store = Store(secret=[_wanted(n) for n in range(1, 502)], b=[_wanted(900)])
    rag = Rag(failing=("secret.pdf",))
    with caplog.at_level(logging.WARNING):
        await CitationLookup(store, rag).revalidate("os", "default")
    assert [r.file.relative_path for r in rag.requests] == ["secret.pdf", "b.pdf"]
    assert [path for path, _ in store.stored] == ["b.pdf"]
    assert "RagFailed" in caplog.text and "secret" not in caplog.text


async def test_nothing_wanted_asks_nothing():
    rag = Rag()
    await CitationLookup(Store(), rag).revalidate("os", "default")
    assert rag.requests == []


async def test_an_import_is_checked_in_its_staged_home():
    store, rag, steps = Store(a=[_wanted(1)], b=[_wanted(2)]), Rag(), []

    def check():
        steps.append(len(rag.requests))

    await CitationLookup(store, rag).check_import(STAGED, "os", "default", check)
    assert store.homes == [STAGED]
    assert [r.home for r in rag.requests] == [str(STAGED)] * 2
    assert steps == [0, 1]  # before every request
    assert [path for path, _ in store.stored] == ["a.pdf", "b.pdf"]  # not current: not refused


async def test_an_import_with_a_current_citation_that_is_not_found_is_refused():
    store = Store(a=[_wanted(1, current=True)])
    with pytest.raises(CitationNotFound) as refused:
        await CitationLookup(store, Rag()).check_import(STAGED, "os", "default", lambda: None)
    assert (refused.value.source, refused.value.relative_path) == ("course", "a.pdf")
    assert "a.pdf" not in str(refused.value) and "course" not in str(refused.value)
    assert store.stored == []


async def test_an_import_lets_a_refused_answer_through():
    store = Store(a=[_wanted(1)])
    with pytest.raises(RagFailed):
        await CitationLookup(store, Rag(failing=("a.pdf",))).check_import(
            STAGED, "os", "default", lambda: None
        )
    assert store.stored == []


@pytest.mark.parametrize("where", ["probe", "second"])
@pytest.mark.parametrize(
    "error",
    [
        pytest.param(RagUnavailable("down"), id="unavailable"),
        pytest.param(RagFailed("secret/a.pdf failed"), id="failed"),
        pytest.param(RuntimeError("secret boom"), id="unexpected"),
    ],
)
async def test_a_switch_goes_on_when_the_lookup_fails(caplog, where, error):
    probe = RagIndexedFile(source="course", relative_path="probe.pdf", sha256=SHA)
    store = Store(a=[_wanted(1)], b=[_wanted(2)], c=[_wanted(3)])

    class FailingRag:
        def __init__(self) -> None:
            self.requests = []

        async def find_citations(self, request):
            self.requests.append(request)
            if (where == "probe" and len(self.requests) == 1) or (
                where == "second" and request.file.relative_path == "b.pdf"
            ):
                raise error
            return [None] * len(request.citations)

    rag = FailingRag()
    with caplog.at_level(logging.WARNING):
        await CitationLookup(store, rag).before_switch("os", "by-line", probe)

    expected = ["probe.pdf"] if where == "probe" else ["probe.pdf", "a.pdf", "b.pdf"]
    assert [r.file.relative_path for r in rag.requests] == expected
    assert type(error).__name__ in caplog.text
    assert "secret" not in caplog.text


@pytest.mark.parametrize("where", ["probe", "later"])
@pytest.mark.parametrize("error", [IndexNotBuilt("os"), IndexRefused("newer schema")])
async def test_a_switch_raises_when_rag_cannot_search_the_index(where, error):
    probe = RagIndexedFile(source="course", relative_path="probe.pdf", sha256=SHA)
    store = Store(a=[_wanted(1)], b=[_wanted(2)])

    class RefusingRag:
        def __init__(self) -> None:
            self.requests = []

        async def find_citations(self, request):
            self.requests.append(request)
            if (where == "probe" and len(self.requests) == 1) or (
                where == "later" and request.file.relative_path == "a.pdf"
            ):
                raise error
            return [None] * len(request.citations)

    with pytest.raises(type(error)):
        await CitationLookup(store, RefusingRag()).before_switch("os", "by-line", probe)


async def test_an_ordinary_recheck_marks_no_current_citation():
    store = Store(a=[_wanted(1, current=True)])

    await CitationLookup(store, Rag()).revalidate("os", "by-line")

    assert store.stored == [("a.pdf", [Found("key-1", False, None, None)])]


class TimingOut(Rag):
    """Every lookup runs out of its own time; `during` runs as one does."""

    def __init__(self, during=lambda: None):
        super().__init__()
        self.during = during

    async def find_citations(self, request):
        self.requests.append(request)
        self.during()
        raise RagTimedOut("no answer")


@pytest.mark.parametrize("when", ["before", "during"])
async def test_after_a_cancel_the_first_timeout_ends_the_recheck(when):
    cancel = asyncio.Event()
    if when == "before":
        cancel.set()
    rag = TimingOut(cancel.set)
    with pytest.raises(RagTimedOut):
        await CitationLookup(Store(a=[_wanted(1)], b=[_wanted(2)]), rag).revalidate(
            "os", "default", cancel
        )
    assert [r.file.relative_path for r in rag.requests] == ["a.pdf"]


@pytest.mark.parametrize("cancel", [None, "unset"])
async def test_without_a_cancel_every_file_is_asked_after_a_timeout(caplog, cancel):
    rag = TimingOut()
    with caplog.at_level(logging.WARNING):
        await CitationLookup(Store(a=[_wanted(1)], b=[_wanted(2)]), rag).revalidate(
            "os", "default", asyncio.Event() if cancel else None
        )
    assert [r.file.relative_path for r in rag.requests] == ["a.pdf", "b.pdf"]
    assert caplog.text.count("RagTimedOut") == 2


async def test_a_marked_citation_is_looked_for_on_its_own_page():
    rag = Rag()
    store = Store(a=[Wanted(1, "key-1", 2, "text 1", False, True, True)])

    await CitationLookup(store, rag).revalidate("os", "default")

    assert [c.current for c in rag.requests[0].citations] == [True]


async def test_an_import_asks_nothing_about_a_marked_citation():
    rag = Rag(answer=lambda c: RagCitationPlace(page=2, passage=None))
    store = Store(a=[_wanted(1, marked=True), _wanted(2)])

    await CitationLookup(store, rag).check_import(STAGED, "os", "default", lambda: None)

    assert [c.text for r in rag.requests for c in r.citations] == ["text 2"]
    assert [[a.key for a in answers] for _, answers in store.stored] == [["key-2"]]


async def test_an_import_of_only_marked_citations_asks_and_stores_nothing():
    rag, store = Rag(), Store(a=[_wanted(1, marked=True)])

    await CitationLookup(store, rag).check_import(STAGED, "os", "default", lambda: None)

    assert rag.requests == [] and store.stored == []


async def test_an_import_looks_past_a_batch_of_marked_citations():
    marked = [_wanted(n, marked=True) for n in range(1, 502)]
    store = Store(a=[*marked, _wanted(502, current=True)])

    with pytest.raises(CitationNotFound):
        await CitationLookup(store, Rag()).check_import(STAGED, "os", "default", lambda: None)


async def test_a_run_that_does_not_find_a_text_marks_nothing(tmp_path):
    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    database = SubjectDatabase(tmp_path)
    with database.engine("os").begin() as conn:
        insert_material(conn, "a.pdf", sha=SHA)
    passage = Passage("h1", "course", "a.pdf", SHA, 1, "Intro", "text of h1")
    maps = PresentMaps(database)
    topic = PlannedTopic(None, "One", "about", (passage,), ())
    await maps.replace("os", "default", [topic], shape(await maps.read("os")))

    await CitationLookup(SqlCitationStore(database), Rag()).revalidate("os", "default")

    with database.engine("os").connect() as conn:
        assert conn.exec_driver_sql("SELECT * FROM evidence_marks").all() == []


async def test_missing_names_only_current_citations_not_found(tmp_path):
    wanted = [
        _wanted(1, current=True),
        _wanted(2, current=True),
        _wanted(3),  # already reads as changed
        _wanted(4, marked=True),
    ]
    rag = Rag(lambda c: RagCitationPlace(page=2, passage=None) if c.text == "text 1" else None)
    store = Store(a=wanted)

    assert await CitationLookup(store, rag).missing("os", "by-line") == {"key-2": SHA}

    (request,) = rag.requests
    assert (request.home, request.representation) == (None, "by-line")
    assert [(c.text, c.current) for c in request.citations] == [("text 1", True), ("text 2", True)]
    assert store.stored == []

    rag, store = Rag(), Store(a=[_wanted(n, current=True) for n in range(1, 502)])
    assert len(await CitationLookup(store, rag).missing("os", "by-line")) == 501
    assert [len(r.citations) for r in rag.requests] == [500, 1]
    assert store.stored == []

    FileRegistry(tmp_path).write_manifest(Manifest("os", None, "t"))
    database = SubjectDatabase(tmp_path)
    with database.engine("os").begin() as conn:
        insert_material(conn, "a.pdf", sha=SHA)
        insert_material(conn, "b.pdf", sha=SHA)
    passages = [
        Passage(f"{n}" * 16, "course", path, SHA, 1, None, f"text of {path}", 1.0)
        for n, path in enumerate(("a.pdf", "b.pdf"), 1)
    ]
    topic = PlannedTopic(None, "One", "about", tuple(passages), ())
    await PresentMaps(database).replace("os", "default", [topic], ())
    with database.engine("os").begin() as conn:
        conn.exec_driver_sql("DELETE FROM evidence_handles")
        change_material(conn, "b.pdf", status="failed")

    rag = Rag()
    found = await CitationLookup(SqlCitationStore(database), rag).missing("os", "default")
    assert found == {"1" * 16: SHA}
    assert [r.file.relative_path for r in rag.requests] == ["a.pdf"]
