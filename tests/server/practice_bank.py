"""A subject with a real question bank, for handler tests: real subject.db and progress.db, the
real reader and handlers. Only the files the passages cite are faked."""

import asyncio
import shutil
from pathlib import Path

from groundly_server.infra.progress_db import ProgressDatabase
from groundly_server.infra.subject_db import SubjectDatabase, materials_table
from groundly_server.modules.grounding import RemoveQuestions
from groundly_server.modules.grounding.adapters import SqlBankStore, SqlMapStore, SqlQuestionStore
from groundly_server.modules.grounding.application import BankReader, RemoveQuestionsHandler
from groundly_server.modules.grounding.domain import (
    Checked,
    Option,
    Passage,
    PlannedTopic,
    QuestionDraft,
)
from groundly_server.modules.practice import (
    CheckAnswer,
    DrawTest,
    GetAnswersToReview,
    GetAttempt,
    GetStandings,
    Given,
    Review,
    ReviewAnswers,
    SubmitAttempt,
)
from groundly_server.modules.practice.adapters import SqlAttemptStore
from groundly_server.modules.practice.application import (
    CheckAnswerHandler,
    DrawTestHandler,
    GetAnswersToReviewHandler,
    GetAttemptHandler,
    GetProgressHandler,
    GetStandingsHandler,
    ListAttemptsHandler,
    ReviewAnswersHandler,
    SubmitAttemptHandler,
)
from groundly_server.modules.subjects import Manifest, Source
from groundly_server.modules.subjects.adapters import FileRegistry
from groundly_server.modules.subjects.application import SubjectCatalog
from sqlalchemy import insert, text, update

KINDS = ("single", "single", "multiple", "single", "open")
OPTIONS = {
    "single": (Option("right", True), Option("wrong", False), Option("also wrong", False)),
    "multiple": (Option("a", True), Option("b", True), Option("c", False)),
    "open": (),
}


class Admissions:
    def __init__(self):
        self._locks = {}

    def admission(self, subject):
        return self._locks.setdefault(subject, asyncio.Lock())


class Files:
    """The registry's subjects, and whether each source is plugged in."""

    def __init__(self, registry):
        self._registry = registry
        self.present = {"course": True}
        self.linked = [Source("course", Path("/course"))]

    def exists(self, subject):
        return self._registry.manifest(subject) is not None

    async def source_availability(self, subject):
        return self.present

    def sources(self, subject):
        return list(self.linked)

    def names(self):
        return SubjectCatalog(self._registry, None).names()  # pyrefly: ignore

    def faults(self):
        return SubjectCatalog(self._registry, None).faults()  # pyrefly: ignore

    async def source_presence(self, sources):
        present = await self.source_availability("os")
        return {s: present.get(s.name, False) for s in sources}


def passage(handle, path="a.pdf"):
    return Passage(handle, "course", path, "s1", 1, "Intro", f"text of {handle}")


def _checked(index, kind, stem, passages):
    draft = QuestionDraft(
        kind, stem, None, OPTIONS[kind], "The reference." if kind == "open" else None, ()
    )
    return Checked(index, draft, tuple(passages), None, True)


class Bank:
    """Subject `os`: one big topic with two subtopics of five questions each."""

    def __init__(self, home, admissions=None):
        self.home = home
        self.registry = FileRegistry(home)
        self.registry.write_manifest(Manifest("os", None, "t"))
        self.files = Files(self.registry)
        self.admissions = admissions or Admissions()
        self.subject_db = SubjectDatabase(home)
        self.progress_db = ProgressDatabase(home)
        self.maps = SqlMapStore(self.subject_db)
        self.questions = SqlQuestionStore(self.subject_db)
        self.attempts = SqlAttemptStore(self.progress_db)
        self.reader = BankReader(self.files, SqlBankStore(self.subject_db))
        self.draws = DrawTestHandler(self.files, self.reader, self.attempts, self.admissions)
        self.checks = CheckAnswerHandler(self.files, self.reader, self.admissions)
        self.progress = GetProgressHandler(self.files, self.reader, self.attempts, self.admissions)
        self.standings_handler = GetStandingsHandler(self.files, self.reader, self.attempts)
        self.history = ListAttemptsHandler(self.files, self.reader, self.attempts, self.admissions)
        self.results = GetAttemptHandler(self.files, self.reader, self.attempts, self.admissions)
        self.waiting_handler = GetAnswersToReviewHandler(
            self.files, self.reader, self.attempts, self.admissions
        )
        self.big, self.subs = 0, []
        self.ids: dict[int, list[int]] = {}
        self.kinds: dict[int, str] = {}

    async def build(self):
        for path in ("a.pdf", "b.pdf"):
            with self.subject_db.engine("os").begin() as conn:
                conn.execute(
                    insert(materials_table).values(
                        source="course",
                        relative_path=path,
                        sha256="s1",
                        size=1,
                        mtime_ns=1,
                        status="indexed",
                        available=True,
                        chunks=1,
                        indexed_at="t",
                    )
                )
        subs = tuple(PlannedTopic(None, t, t, (passage(f"t-{t}"),), ()) for t in ("One", "Two"))
        await self.maps.replace("os", [PlannedTopic(None, "Big", "Big", (), subs)], ())
        (big,) = await self.maps.read("os")
        self.big = big.id
        self.subs = [t.id for t in big.subtopics]
        for topic in self.subs:
            drafts = [
                _checked(i, kind, f"{kind} {topic} {i}", [passage(f"h{topic}-{i}")])
                for i, kind in enumerate(KINDS)
            ]
            accepted, _ = await self.questions.add("os", topic, drafts)
            self.ids[topic] = [qid for _, qid in sorted(accepted)]
            self.kinds.update(zip(self.ids[topic], KINDS, strict=True))
        return self

    async def add_question(self, topic, passages, kind="single", stem="extra"):
        accepted, _ = await self.questions.add("os", topic, [_checked(0, kind, stem, passages)])
        self.kinds[accepted[0][1]] = kind
        return accepted[0][1]

    def right(self, qid):
        """The positions that make a choice question correct."""
        return (0, 1) if self.kinds[qid] == "multiple" else (0,)

    def given(self, qid, selected=None, text=None):
        if selected is None and text is None:
            selected = self.right(qid) if self.kinds[qid] != "open" else None
            text = "An answer." if self.kinds[qid] == "open" else None
        return Given(qid, selected, text)

    async def marker(self):
        return (await self.reader.overview("os")).marker

    async def standings(self):
        return await self.standings_handler.handle(GetStandings())

    async def draw(self, topic=None, n=20):
        return await self.draws.handle(DrawTest("os", topic, n))

    async def check(self, qid, selected, bank=None):
        bank = bank or await self.marker()
        return await self.checks.handle(CheckAnswer("os", qid, bank, tuple(selected)))

    def handler(self, attempts=None, admissions=None):
        return SubmitAttemptHandler(
            self.files, self.reader, attempts or self.attempts, admissions or self.admissions
        )

    async def submit(self, answers, topic=None, token="t1", bank=None, handler=None):
        bank = bank or await self.marker()
        cmd = SubmitAttempt("os", token, bank, topic, tuple(answers))
        return (await (handler or self.handler()).handle(cmd)).id

    async def result(self, attempt_id, reader=None):
        handler = (
            self.results
            if reader is None
            else GetAttemptHandler(self.files, reader, self.attempts, self.admissions)
        )
        return await handler.handle(GetAttempt("os", attempt_id))

    async def waiting(self, reader=None):
        handler = (
            self.waiting_handler
            if reader is None
            else GetAnswersToReviewHandler(self.files, reader, self.attempts, self.admissions)
        )
        return await handler.handle(GetAnswersToReview("os"))

    async def review(self, *reviews: Review):
        handler = ReviewAnswersHandler(self.files, self.reader, self.attempts, self.admissions)
        return await handler.handle(ReviewAnswers("os", reviews))

    async def stored(self):
        return await self.attempts.read("os")

    async def remove(self, *ids):
        handler = RemoveQuestionsHandler(self.files, self.questions, self.admissions)
        return await handler.handle(RemoveQuestions("os", ids))

    def change(self, path, **values):
        with self.subject_db.engine("os").begin() as conn:
            conn.execute(
                update(materials_table)
                .where(materials_table.c.relative_path == path)
                .values(**values)
            )

    def replace_bank(self):
        """The marker of a subject removed and added again."""
        with self.subject_db.engine("os").begin() as conn:
            conn.execute(text("UPDATE subject SET created_at = 'another'"))

    def progress_file(self):
        return self.home / "subjects" / "os" / "progress.db"

    def forget(self):
        shutil.rmtree(self.home / "subjects" / "os")
