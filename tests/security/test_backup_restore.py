"""A backup comes from a stranger: a hostile one changes nothing that is here."""

import asyncio
import contextlib
import copy
import hashlib
import json
import os
import shutil
import sqlite3
import zipfile
from dataclasses import replace
from pathlib import Path

from groundly_server.modules.jobs.ports import JobStore
from groundly_server.modules.sharing import (
    BackUp,
    GetRestoreInfo,
    Restore,
    manifest_bytes,
    read_list,
)
from groundly_server.modules.sharing.domain import BundleFile, BundleManifest, Chosen, Entry
from mediary import Mediator

from tests.integration.test_practice_http import ORIGIN, _course, _draw
from tests.security.test_bundle_import import FAULTS, _existing
from tests.server.bundles import write_bundle
from tests.server.test_history_transfer import HOSTILE, SECRET, _good

BUNDLE_ONLY = {"escaping entry"}  # a folder has no entry names of its own
EXPECTED = {"wrong digest": "missing or incomplete"}  # a backup counts such a file
# An import refuses these; a restore brings the course back and marks the citation changed.
MARKED = {"citation differs", "citation on another page", "confirmed on another page"}
HISTORY = "progress/tests.jsonl"


def _files(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


async def _send(app, message):
    async with app.state.dishka_container() as scope:
        return await (await scope.get(Mediator)).send(message)


async def _ended(app, job_id: int):
    jobs = await app.state.dishka_container.get(JobStore)
    async with asyncio.timeout(60):
        while (job := await jobs.get(job_id)).state in ("queued", "running", "cancelling"):
            await asyncio.sleep(0.02)
    return job


async def _backed_up(app, drive: Path) -> None:
    report = await _send(app, BackUp(str(drive), {}))
    for course in report.courses:
        assert course.job is not None, course
        job = await _ended(app, course.job.id)
        assert job.state == "succeeded", job.error


async def _restored(app, drive: Path, *names: str, replacing: bool = True) -> dict:
    """Each course's end: its job's state and error, or the request's cause."""
    info = {c.subject: c for c in (await _send(app, GetRestoreInfo(str(drive)))).courses}
    chosen, answers = [], {}
    for name in names:
        if info[name].cause is not None:
            answers[name] = ("refused", info[name].cause)
        else:
            chosen.append(Chosen(name, info[name].digest, replacing))
    for course in (await _send(app, Restore(str(drive), chosen))).courses:
        if course.job is None:
            answers[course.subject] = ("refused", course.cause)
        else:
            job = await _ended(app, course.job.id)
            answers[course.subject] = (job.state, job.error)
    return answers


def _read(drive: Path, name: str = "apd"):
    listed = read_list((drive / name / "bundle.json").read_bytes())
    data = {e.path: (drive / name / "files" / e.sha256).read_bytes() for e in listed.entries}
    return listed, data


def _write(drive: Path, listed, data: dict[str, bytes], name: str = "apd") -> None:
    """The backup with its data entries as `data` has them now, sizes and digests following."""
    entries = []
    for entry in listed.entries:
        content = data[entry.path]
        digest = hashlib.sha256(content).hexdigest()
        (drive / name / "files" / digest).write_bytes(content)
        entries.append(Entry(entry.path, digest, len(content)))
    (drive / name / "bundle.json").write_bytes(
        manifest_bytes(replace(listed, entries=tuple(entries)))
    )


def _as_bundle_fault(fault: str, drive: Path, tmp: Path) -> None:
    """A fault of `test_bundle_import` done to the backup: through a zip of its data."""
    listed, data = _read(drive)
    history = data.pop(HISTORY)
    keys = {f: getattr(listed, f) for f in BundleManifest.__dataclass_fields__}
    keys["parts"] = tuple(p for p in listed.parts if p not in ("materials", "progress"))
    keys["files"] = tuple(
        BundleFile(**{k: getattr(f, k) for k in BundleFile.__dataclass_fields__})
        for f in listed.files
    )
    keys["entries"] = tuple(e for e in listed.entries if e.path != HISTORY)
    path = write_bundle(tmp / "fault.groundly", BundleManifest(**keys), data)
    FAULTS[fault][0](path)
    with zipfile.ZipFile(path) as bundle:
        spoiled = json.loads(bundle.read("bundle.json"))
        data = {n: bundle.read(n) for n in bundle.namelist() if n != "bundle.json"}
    entries = tuple(Entry(**e) for e in spoiled["entries"])
    entries += tuple(e for e in listed.entries if e.path == HISTORY)
    changed = replace(
        listed,
        entries=entries,
        pin=type(listed.pin)(**spoiled["pin"]),
        topics=spoiled["topics"],
        questions=spoiled["questions"],
        passages=spoiled["passages"],
    )
    data[HISTORY] = history
    if fault == "wrong digest":  # the list keeps the digest the entry had before
        for entry in entries:
            (drive / "apd" / "files" / entry.sha256).write_bytes(data[entry.path])
        (drive / "apd" / "bundle.json").write_bytes(manifest_bytes(changed))
    else:
        _write(drive, changed, data)


def _hostile_history(case: str | None, drive: Path) -> None:
    """The hand-written history of `test_history_transfer`, spoiled by `case`, over a bank
    raised to the ids it names. Without a case it is sound."""
    listed, data = _read(drive)
    lines = copy.deepcopy(_good())
    if case is not None:
        HOSTILE[case][0](lines)
    data[HISTORY] = "".join(json.dumps(line) + "\n" for line in lines).encode()
    for name in ("map/topics.jsonl", "questions/questions.jsonl"):
        header, _, rows = data[name].partition(b"\n")
        raised = json.loads(header) | {"highest_id": 100}
        data[name] = json.dumps(raised).encode() + b"\n" + rows
    _write(drive, replace(listed, tests=2), data)


def _pipe_as_list(drive: Path) -> None:
    (drive / "apd" / "bundle.json").unlink()
    os.mkfifo(drive / "apd" / "bundle.json")


def _pipe_as_file(drive: Path) -> None:
    listed, _ = _read(drive)
    stored = drive / "apd" / "files" / listed.files[0].sha256
    stored.unlink()
    os.mkfifo(stored)


def _link_as_course(drive: Path) -> None:
    (drive / "apd").rename(drive / ".elsewhere")
    (drive / "apd").symlink_to(drive / ".elsewhere", target_is_directory=True)


PIPES = [_pipe_as_list, _pipe_as_file] if hasattr(os, "mkfifo") else []


async def test_a_hostile_backup_changes_nothing(core, tmp_path):
    app, client = core
    drive, sound = tmp_path / "backup", tmp_path / "sound"
    course = await _existing(client, tmp_path)  # apd, with a test history
    await _backed_up(app, drive)
    shutil.copytree(drive, sound)
    shutil.copytree(sound / "apd", sound / "other")
    listed, _ = _read(sound, "other")
    (sound / "other" / "bundle.json").write_bytes(manifest_bytes(replace(listed, subject="other")))
    before = _files(course)

    # The history the cases spoil restores as it is, so each refusal is its case's own.
    shutil.copytree(sound, tmp_path / "control")
    _hostile_history(None, tmp_path / "control")
    async with asyncio.timeout(60):
        ends = await _restored(app, tmp_path / "control", "apd", replacing=True)
    assert ends["apd"] == ("succeeded", None), ends
    before = _files(course)

    cases = [f for f in FAULTS if f not in BUNDLE_ONLY | MARKED]
    cases += list(HOSTILE) + PIPES + [_link_as_course]
    for case in cases:
        shutil.rmtree(drive)
        shutil.copytree(sound, drive, symlinks=True)
        if case in FAULTS:
            _as_bundle_fault(case, drive, tmp_path)
        elif case in HOSTILE:
            _hostile_history(case, drive)
        else:
            case(drive)
        async with asyncio.timeout(60):
            ends = await _restored(app, drive, "apd", "other")

        state, cause = ends["apd"]
        assert state in ("failed", "refused"), (case, cause)
        assert cause and SECRET not in cause and len(cause) < 600, (case, cause)
        if case in HOSTILE:
            assert cause.startswith(f"{HISTORY}, line {HOSTILE[case][1]}: "), (case, cause)
        if case in FAULTS:
            assert EXPECTED.get(case, FAULTS[case][1]) in cause, (case, cause)
        assert ends["other"] == ("succeeded", None), (case, ends["other"])
        assert _files(course) == before, case
        assert sorted(p.name for p in course.parent.iterdir()) == ["apd", "other"]
        with contextlib.suppress(FileNotFoundError):
            assert not list((tmp_path / "home" / "transfers").glob("import-*/*")), case

    for case in sorted(MARKED):
        shutil.rmtree(drive)
        shutil.copytree(sound, drive, symlinks=True)
        _as_bundle_fault(case, drive, tmp_path)
        async with asyncio.timeout(60):
            ends = await _restored(app, drive, "apd")

        assert ends["apd"] == ("succeeded", None), (case, ends["apd"])
        with contextlib.closing(sqlite3.connect(course / "subject.db")) as db:
            marked = db.execute("SELECT count(*) FROM evidence_confirmations WHERE sha256 = ''")
            assert marked.fetchone()[0] > 0, case


async def test_a_file_swapped_for_a_link_after_the_list_was_shown_is_not_followed(core, tmp_path):
    app, _client = core
    drive = tmp_path / "backup"
    async with _course(core, tmp_path):
        await _backed_up(app, drive)
        listed, _ = _read(drive, "demo")
        shown = (await _send(app, GetRestoreInfo(str(drive)))).courses[0]
        stored = drive / "demo" / "files" / listed.files[0].sha256
        outside = tmp_path / "outside"
        outside.write_bytes(stored.read_bytes())
        stored.unlink()
        stored.symlink_to(outside)
        course = tmp_path / "home" / "subjects" / "demo"
        before = _files(course)

        (answer,) = (
            await _send(app, Restore(str(drive), [Chosen("demo", shown.digest, True)]))
        ).courses
        job = await _ended(app, answer.job.id)

        assert job.state == "failed" and job.error.startswith("1 file of this backup is missing")
        assert _files(course) == before


async def test_no_cause_holds_text_of_a_backup_uncut(core, tmp_path):
    app, _client = core
    drive = tmp_path / "backup"
    long = "x" * 100_000
    async with _course(core, tmp_path):
        await _backed_up(app, drive)
        sound = (drive / "demo" / "bundle.json").read_bytes()
        d = json.loads(sound)
        file = d["files"][0]
        spoiled = [
            d | {long: 1},
            d | {"parts": [*d["parts"], long]},
            d | {"subject": long},
            d | {"files": [file | {"relative_path": f"../{long}"}]},
            d | {"files": [file | {"missing": long}]},
            d | {"written_at": long},
            d | {"representation": long},
            d | {"entries": [d["entries"][0] | {"path": long}]},
        ]
        for value in spoiled:
            (drive / "demo" / "bundle.json").write_text(json.dumps(value))
            (course,) = (await _send(app, GetRestoreInfo(str(drive)))).courses
            assert course.cause is not None and len(course.cause) < 600, course.cause

        (drive / "demo" / "bundle.json").write_bytes(sound)
        (drive / ("y" * 200)).mkdir()
        (drive / ("y" * 200) / "bundle.json").write_text("{}")
        (drive / ("z " * 100)).mkdir()
        (drive / ("z " * 100) / "bundle.json").write_text("{}")
        for course in (await _send(app, GetRestoreInfo(str(drive)))).courses:
            assert course.cause is None or len(course.cause) < 600, course.cause


async def test_a_test_drawn_before_a_restore_is_refused(core, tmp_path):
    app, client = core
    drive = tmp_path / "backup"

    async with _course(core, tmp_path):
        drawn = await _draw(client, n=5)
        question = drawn["questions"][0]["id"]
        (backed,) = (await _send(app, BackUp(str(drive), {}))).courses
        await _ended(app, backed.job.id)
        (shown,) = (await _send(app, GetRestoreInfo(str(drive)))).courses
        (restored,) = (
            await _send(app, Restore(str(drive), [Chosen("demo", shown.digest, True)]))
        ).courses
        assert (await _ended(app, restored.job.id)).state == "succeeded"

        check = await client.post(
            f"/api/subjects/demo/questions/{question}/check",
            json={"bank": drawn["bank"], "selected": [0]},
            headers=ORIGIN,
        )
        made = await client.post(
            "/api/subjects/demo/attempts",
            json={
                "token": "before",
                "bank": drawn["bank"],
                "answers": [{"question_id": question, "selected": [0]}],
            },
            headers=ORIGIN,
        )

    assert (check.status_code, made.status_code) == (409, 409), (check.text, made.text)
