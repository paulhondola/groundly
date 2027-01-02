"""The process the kill test drives, one round per line on stdin.

It has imported everything, runs a single thread and opens no database, because neither threads
nor SQLite connections survive a fork. Each round forks one child that changes the course and
writes down its new state, then one that backs it up and is killed at a random moment.

    python backup_writer.py <work folder> <backup folder> <seed>
"""

import asyncio
import hashlib
import json
import os
import random
import shutil
import signal
import statistics
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from groundly_contracts.rag import RagTransferExport
from groundly_rag.pins import EMBEDDING_DIM, EMBEDDING_MODEL, HF_REVISION
from groundly_server.infra.progress_db import ProgressDatabase
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.modules.grounding.adapters import SqlBankStore, SqlTransferStore
from groundly_server.modules.grounding.application import BankTransfer
from groundly_server.modules.grounding.domain import PlannedTopic
from groundly_server.modules.jobs.application import JobRunner
from groundly_server.modules.practice.adapters import SqlAttemptStore, SqlHistoryStore
from groundly_server.modules.practice.domain import NewAnswer
from groundly_server.modules.practice.transfer import HistoryTransfer
from groundly_server.modules.sharing.adapters import FolderBackups
from groundly_server.modules.sharing.backup import RunBackupJob, RunBackupJobHandler
from groundly_server.modules.subjects import Manifest, Material, Source
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from groundly_server.modules.subjects.application import SubjectCatalog
from sqlalchemy import text

from tests.server.practice_bank import _checked, passage
from tests.server.present_stores import PresentMaps, PresentQuestions

SUBJECT = "apd"
CREATED = "2027-01-01T00:00:00+00:00"
TITLE = "Algorithms"
INDEXED = 12  # searchable files, which stay; the index changes under them
WAITING = 40  # files no index holds, of which each round removes the oldest and adds one
LEFTOVERS = 50  # stored files no list names, so that the cleanup lasts long enough to be hit
DATA = (
    "map/topics.jsonl",
    "map/evidence.jsonl",
    "questions/questions.jsonl",
    "questions/evidence.jsonl",
    "progress/tests.jsonl",
)


def content(path: str) -> bytes:
    return f"%PDF {path}\n".encode()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def material(path: str, indexed: bool) -> Material:
    return Material(
        source="course",
        relative_path=path,
        sha256=sha(content(path)),
        size=len(content(path)),
        mtime_ns=1,
        status="indexed" if indexed else None,
        available=True,
        pages=1 if indexed else None,
        chunks=1 if indexed else 0,
        error=None,
        indexed_at="t" if indexed else None,
    )


class Course:
    """The course on this computer. Only a forked child makes one."""

    def __init__(self, work: Path) -> None:
        self.work = work
        self.home = work / "home"
        self.folder = work / "course"
        self.registry = FileRegistry(self.home)
        self.database = SubjectDatabase(self.home)
        self.store = SqlSubjectStore(self.database)
        self.catalog = SubjectCatalog(self.registry, self.store)
        self.progress = ProgressDatabase(self.home)
        self.maps = BankTransfer(SqlTransferStore(self.database), SqlBankStore(self.database))
        self.history = HistoryTransfer(SqlHistoryStore(self.progress))

    async def scan(self, new: list[str], gone: list[str] | None = None) -> None:
        """Record what a scan finds: the folder's files, `new` among them, and `gone`."""
        paths = sorted(p.name for p in self.folder.iterdir())
        held = [("course", p, sha(content(p))) for p in paths]
        rows = [material(p, p.startswith("i")) for p in new]
        rows += [replace(material(p, False), available=False) for p in gone or []]
        await self.store.record_scan(SUBJECT, "default", "Default", rows, held)
        await self.store.save(SUBJECT, "default", rows)

    def add_file(self, path: str) -> None:
        (self.folder / path).write_bytes(content(path))

    async def add_test(self, token: str) -> None:
        answer = NewAnswer(1, 1, "open", f"An answer of {token}.", None)
        await SqlAttemptStore(self.progress).add(SUBJECT, token, None, 1, [answer])

    async def create(self) -> None:
        self.folder.mkdir()
        self.registry.write_manifest(Manifest(SUBJECT, TITLE, CREATED))
        self.registry.write_sources(SUBJECT, [Source("course", self.folder)])
        new = [f"i{n:03}.pdf" for n in range(INDEXED)] + [f"w{n:03}.pdf" for n in range(WAITING)]
        for path in new:
            self.add_file(path)
        await self.scan(new)
        cited = replace(passage("a" * 16, "i000.pdf"), sha256=sha(content("i000.pdf")))
        maps = PresentMaps(self.database)
        topic = PlannedTopic(None, "Big", "Big", (cited,), ())
        await maps.replace(SUBJECT, "default", [topic], ())
        topic_id = (await maps.read(SUBJECT))[0].id
        draft = _checked(0, "open", "q", [replace(cited, handle="b" * 16)])
        await PresentQuestions(self.database).add(SUBJECT, "default", topic_id, [draft])
        await self.add_test("t0")

    async def change(self, number: int) -> None:
        removed = min(p.name for p in self.folder.glob("w*"))
        (self.folder / removed).unlink()
        added = f"w{WAITING + number:03}.pdf"
        self.add_file(added)
        await self.scan([added], [removed])
        await self.add_test(f"t{number}")
        if number % 5 == 0:  # the index changes: the same files, read again
            (self.work / "generation").write_text(str(number))
            with self.database.engine(SUBJECT).begin() as conn:
                conn.execute(
                    text("UPDATE index_outcomes SET indexed_at = :at"), {"at": str(number)}
                )

    async def state(self) -> dict:
        """What a backup of the course as it is now must give back, taken from the course."""
        dumped = self.work / "dumped"
        shutil.rmtree(dumped, ignore_errors=True)
        dumped.mkdir()
        counts = await self.maps.dump(SUBJECT, dumped, ("map", "questions"))
        await self.history.dump(SUBJECT, dumped, counts.highest_topic)
        return {
            "title": TITLE,
            "files": {p.name: sha(p.read_bytes()) for p in self.folder.iterdir()},
            "data": {name: sha((dumped / name).read_bytes()) for name in DATA},
            "generation": int((self.work / "generation").read_text()),
        }


class Rag:
    """Writes passages that name the files asked for and the index they were read from."""

    def __init__(self, work: Path) -> None:
        self.work = work

    async def export_passages(self, request) -> RagTransferExport:
        index = Path(request.folder) / "index"
        index.mkdir()
        lines = [(self.work / "generation").read_text()]
        lines += [f"{f.relative_path} {f.sha256}" for f in request.files]
        (index / "passages.jsonl").write_text("\n".join(lines))
        (index / "vectors.f32").write_bytes(b"\0" * 8)
        return RagTransferExport(
            passages=len(request.files),
            cancelled=False,
            stale=[],
            model=EMBEDDING_MODEL,
            revision=HF_REVISION,
            dimensions=EMBEDDING_DIM,
            representation=request.representation,
            kind="classic-rag",
        )

    async def cancel(self, operation: str) -> None:
        raise AssertionError("nothing is cancelled here")

    async def stop_now(self) -> bool:
        raise AssertionError("nothing is cancelled here")


class Folders(FolderBackups):
    """The real backup folder, which says when a backup's cleanup started and ended."""

    def __init__(self, work: Path) -> None:
        self.work = work

    def replace_list(self, *args) -> None:
        # A delete before the list, of what a kill left, is not the cleanup.
        (self.work / "cleaned").unlink(missing_ok=True)
        super().replace_list(*args)
        (self.work / "listed").write_text(str(time.monotonic()))

    def delete(self, *args) -> None:
        super().delete(*args)
        (self.work / "cleaned").write_text(str(time.monotonic()))


async def change(work: Path, number: int) -> None:
    shutil.rmtree(work / "home/transfers", ignore_errors=True)  # as a start does
    course = Course(work)
    if number:
        await course.change(number)
    else:
        (work / "generation").write_text("0")
        await course.create()
    (work / "state.json").write_text(json.dumps(await course.state()))


async def back_up(work: Path, drive: Path) -> None:
    course = Course(work)

    async def no_outcomes(outcomes) -> None:
        raise AssertionError(f"every file can be copied: {outcomes}")

    handler = RunBackupJobHandler(
        course.catalog,
        course.maps,
        course.history,
        Rag(work),
        JobRunner(None, None),  # type: ignore[arg-type]  # no job is read or run
        Folders(work),
    )
    job = RunBackupJob(
        SUBJECT, str(drive), CREATED, None, no_outcomes, asyncio.Event(), lambda *_: None
    )
    await handler.handle(job)


def fork(work: Callable[[], object]) -> int:
    assert threading.active_count() == 1, threading.enumerate()
    sys.stdout.flush()
    if pid := os.fork():
        return pid
    code = 1
    try:
        asyncio.run(work())
        code = 0
    except Exception:  # noqa: BLE001 - printed, and the exit code says it failed
        traceback.print_exc()
    finally:
        os._exit(code)


def wait(pid: int) -> str:
    _, status = os.waitpid(pid, 0)
    if os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL:
        return "killed"
    return "done" if os.waitstatus_to_exitcode(status) == 0 else "failed"


def main() -> None:
    work, drive = Path(sys.argv[1]), Path(sys.argv[2])
    chance = random.Random(int(sys.argv[3]))
    FolderBackups().prepare(drive)  # the request's step, which marks the folder
    number = 0
    # How long the last finished runs took, from the start to the end of the cleanup.
    took: deque[float] = deque(maxlen=10)
    cleanups: deque[float] = deque(maxlen=10)  # of the same runs, from the new list to the end
    kills = 0

    def changed() -> None:
        assert wait(fork(lambda: change(work, number))) == "done", "the course didn't change"
        files = drive / SUBJECT / "files"
        if number:  # the first backup makes the folder
            for n in range(LEFTOVERS):
                (files / sha(f"leftover {n}".encode())).write_bytes(b"left")

    def backed_up(kill: bool = False) -> str:
        nonlocal kills
        (work / "cleaned").unlink(missing_ok=True)
        (work / "listed").unlink(missing_ok=True)
        began = time.monotonic()
        child = fork(lambda: back_up(work, drive))
        if kill:
            kills += 1
            if kills % 5:
                # Anywhere in a run, a bit past the median so that longer runs are killed near
                # their end too; the median, so one stalled run does not stretch the draws.
                time.sleep(chance.uniform(0, 1.2 * statistics.median(took)))
            else:
                # Aimed at the cleanup, which is too short a part of a run to be hit often enough
                # by chance. It spins, since a sleep that wakes late would miss it.
                give_up = time.monotonic() + 10  # a run may never replace its list
                while not (work / "listed").exists() and time.monotonic() < give_up:
                    pass
                until = time.monotonic() + chance.uniform(0, statistics.median(cleanups))
                while time.monotonic() < until:
                    pass
            os.kill(child, signal.SIGKILL)  # a child that has ended is still there to name
        ended = wait(child)
        if ended == "done":
            cleaned = float((work / "cleaned").read_text())
            took.append(cleaned - began)
            cleanups.append(cleaned - float((work / "listed").read_text()))
        return ended

    changed()
    assert backed_up() == "done", "the first backup failed"
    took.clear()
    cleanups.clear()
    for line in sys.stdin:
        number += 1
        changed()
        ended = backed_up(kill=line.strip() == "kill")
        state = json.loads((work / "state.json").read_text())
        cleaned = (work / "cleaned").exists()
        print(json.dumps({"ended": ended, "cleaned": cleaned, "state": state}), flush=True)


if __name__ == "__main__":
    main()
