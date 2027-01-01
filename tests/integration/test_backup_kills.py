"""A backup or a restore killed at any moment leaves a whole course behind."""

import asyncio
import contextlib
import json
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from groundly_client import Client
from groundly_contracts import runtime
from groundly_server.infra.progress_db import ProgressDatabase
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.modules.grounding.adapters import SqlBankStore, SqlTransferStore
from groundly_server.modules.grounding.application import BankTransfer
from groundly_server.modules.practice.adapters import SqlHistoryStore
from groundly_server.modules.practice.transfer import HistoryTransfer
from groundly_server.modules.sharing.adapters import FolderBackups, FolderBundles
from groundly_server.modules.sharing.domain import FILE_PART, LIST_PART
from groundly_server.modules.subjects import Manifest
from groundly_server.modules.subjects.adapters import FileRegistry

from tests.integration.backup_writer import DATA, SUBJECT, sha
from tests.integration.test_backup_http import _studied
from tests.integration.test_core_process import _core, _env, _until
from tests.integration.test_practice_http import ORIGIN

pytestmark = pytest.mark.slow

ROOT = Path(__file__).parents[2]
WRITER = Path(__file__).with_name("backup_writer.py")
KILLS = 200


def _held(drive: Path):
    held = FolderBackups().held(drive, SUBJECT)
    assert held.digest is not None, "the folder has no list"
    return held


def _course_in(drive: Path, work: Path) -> dict:
    """The course as a restore takes it from the folder: every file checked against the list,
    the map and the history read by their own readers."""
    shutil.rmtree(work, ignore_errors=True)
    data, materials, staged = work / "data", work / "materials", work / "home"
    bundles = FolderBundles(FolderBackups())
    manifest = bundles.manifest(drive / SUBJECT, _held(drive).digest)
    bundles.extract(drive / SUBJECT, manifest, data, materials, lambda: False, lambda *_: None)

    FileRegistry(staged).write_manifest(Manifest(SUBJECT, manifest.title, "t"))

    async def load() -> None:
        database = SubjectDatabase(staged)
        maps = BankTransfer(SqlTransferStore(database), SqlBankStore(database))
        counts = await maps.load(staged, SUBJECT, data, ("map", "questions"), "default")
        history = HistoryTransfer(SqlHistoryStore(ProgressDatabase(staged)))
        tests = await history.load(
            staged, SUBJECT, data, counts.highest_question, counts.highest_topic
        )
        assert tests == manifest.tests

    asyncio.run(load())
    return {
        "title": manifest.title,
        "files": {f.relative_path: sha((materials / "course" / f.relative_path).read_bytes())
                  for f in manifest.files},
        "data": {name: sha((data / name).read_bytes()) for name in DATA},
        "generation": int((data / "index/passages.jsonl").read_text().split("\n")[0]),
    }  # fmt: skip


def _named(drive: Path) -> set[str]:
    listed = _held(drive).listed
    assert listed is not None
    return {f.sha256 for f in listed.files} | {e.sha256 for e in listed.entries}


def _kill_backups(tmp_path: Path, drive: Path) -> None:
    seed = random.randrange(2**32)
    print(f"seed {seed}")
    work = tmp_path / "work"
    work.mkdir()
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    writer = subprocess.Popen(
        [sys.executable, str(WRITER), str(work), str(drive), str(seed)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env=env,
    )

    def round_(command: str) -> dict:
        assert writer.stdin is not None and writer.stdout is not None
        print(command, file=writer.stdin, flush=True)
        reply = writer.stdout.readline()
        assert reply, "the writer ended"
        return json.loads(reply)

    try:
        # The first round has a change to back up, so its time is that of a typical one.
        assert round_("whole")["ended"] == "done"
        in_folder = _course_in(drive, tmp_path / "read")
        kills = before = after = rounds = 0
        # Never under 200 kills; on a machine where few fall in the cleanup, more.
        while kills < KILLS or min(before, after) < 10:
            rounds += 1
            assert rounds < 3 * KILLS, (
                f"{rounds} rounds gave {kills} kills, {before} before the list, {after} in cleanup"
            )
            # A run grows with what the kills before it left undone, so one is timed again.
            command = "whole" if rounds % 10 == 0 else "kill"
            digest = _held(drive).digest
            reply = round_(command)
            assert reply["ended"] != "failed", f"round {rounds}: the backup failed"
            new = _held(drive).digest != digest
            found = _course_in(drive, tmp_path / "read")
            expected = reply["state"] if new else in_folder
            differs = {k: (found[k], expected[k]) for k in found if found[k] != expected[k]}
            if "files" in differs:
                only = set(found["files"].items()) ^ set(expected["files"].items())
                differs["files"] = sorted(p for p, _ in only)
            assert not differs, f"round {rounds} ({reply['ended']}, new {new}): {differs}"
            in_folder = found
            if command == "kill" and reply["ended"] == "killed":
                kills += 1
                before += not new
                after += new and not reply["cleaned"]
        print(f"{kills} kills in {rounds} rounds: {before} before the list, {after} in cleanup")

        earlier = _named(drive)
        last = round_("whole")
        assert last["ended"] == "done"
        assert _course_in(drive, tmp_path / "read") == last["state"]
        names = {p.name for p in (drive / SUBJECT / "files").iterdir()}
        names = {n for n in names if not n.startswith("._")}  # macOS's own, on exFAT
        assert _named(drive) <= names <= _named(drive) | earlier
        for path in (drive / SUBJECT).rglob("*"):
            assert not FILE_PART.fullmatch(path.name) and not LIST_PART.fullmatch(path.name), path
    finally:
        writer.kill()
        writer.wait(20)


@contextlib.contextmanager
def _exfat(tmp_path: Path):
    """An exFAT disk of its own, as an image."""
    image, mount = tmp_path / "exfat.dmg", tmp_path / "mount"
    mount.mkdir()
    create = ["hdiutil", "create", "-size", "200m", "-fs", "ExFAT", "-volname", "GROUNDLY"]
    subprocess.run([*create, str(image)], check=True, capture_output=True)
    attach = ["hdiutil", "attach", str(image), "-nobrowse", "-mountpoint", str(mount)]
    subprocess.run(attach, check=True, capture_output=True)
    try:
        yield mount
    finally:
        subprocess.run(["hdiutil", "detach", str(mount), "-force"], check=True, capture_output=True)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="the writer forks")
@pytest.mark.parametrize(
    "disk",
    [
        "local",
        pytest.param(
            "exfat",
            marks=pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil is macOS's"),
        ),
    ],
)
def test_a_backup_killed_at_any_moment_restores(tmp_path, disk):
    if disk == "local":
        _kill_backups(tmp_path, tmp_path / "backup")
        return
    with _exfat(tmp_path) as mount:
        _kill_backups(tmp_path, mount / "backup")


# A replacing restore in a real Core.

QUERY = "circular wait deadlock"
NOTE = "A circular wait deadlock needs hold and wait.\n"
NOTES = 150  # enough that a restore takes long enough to be killed inside


def _write_course(folder: Path, marker: str, heading: str) -> None:
    """Each marker is a source of its own: the restored course's sources are copies, and the
    questions keep their passages, so tests can still be drawn."""
    folder.mkdir(exist_ok=True)
    for n in range(NOTES):
        (folder / f"{marker}-{n}.md").write_text(f"# {heading} {marker} {n}\n\n{NOTE}" * 20)


def _client() -> Client:
    info = runtime.read_start()
    assert info is not None, "Core is not running"
    return Client(info.url)


def _finished(job_id: int):
    def done():
        job = _client().job(job_id)
        return job if job.state not in ("queued", "running", "cancelling") else None

    return _until(done, f"job {job_id}", timeout=300)


def _get(path: str, **params):
    r = httpx.get(f"{_client().base_url}{path}", params=params, timeout=120)
    assert r.status_code == 200, r.text
    return r.json()


def _files(folder: Path) -> dict[str, str]:
    return {
        p.relative_to(folder).as_posix(): sha(p.read_bytes())
        for p in folder.rglob("*")
        if p.is_file()
    }


def _shown() -> tuple:
    """Title, map, tests, progress, search and the course's copied files: one course or the
    other, never a mix."""
    base = f"/api/subjects/{SUBJECT}"
    (subject,) = [s for s in _get("/api/subjects")["subjects"] if s["name"] == SUBJECT]
    hits = _get(f"{base}/search", q=QUERY, k=20)["hits"]
    return (
        subject["title"],
        _get(f"{base}/tree"),
        _get(f"{base}/attempts")["attempts"],
        _get(f"{base}/progress"),
        sorted((hit["uri"], hit["text"]) for hit in hits),
        _files(Path(os.environ["GROUNDLY_HOME"]) / "subjects" / SUBJECT / "materials"),
    )


def _study() -> None:
    """A map, questions and two tests, made in the running Core as a student would."""
    url = _client().base_url

    async def study() -> None:
        async with httpx.AsyncClient(base_url=url, timeout=120) as client:
            app = SimpleNamespace(state=SimpleNamespace(mcp=f"{url}/mcp"))
            await _studied(app, client, SUBJECT)

    asyncio.run(study())


def _another_test(token: str) -> None:
    base = f"/api/subjects/{SUBJECT}"
    topic = _get(f"{base}/tree")["topics"][0]["id"]
    drawn = _get(f"{base}/test", topic=topic)
    first = drawn["questions"][0]
    answer = {"question_id": first["id"]}
    answer |= {"text": "again"} if first["kind"] == "open" else {"selected": [0]}
    body = {"token": token, "bank": drawn["bank"], "topic_id": topic, "answers": [answer]}
    url = _client().base_url
    r = httpx.post(f"{url}{base}/attempts", json=body, headers={"origin": url}, timeout=120)
    assert r.status_code == 200, r.text


def test_a_restore_killed_in_a_real_core(tmp_path, monkeypatch):
    home, drive = tmp_path / "home", tmp_path / "drive"
    env = _env(home, monkeypatch)
    seed = random.randrange(2**32)
    print(f"seed {seed}")
    chance = random.Random(seed)

    def post(path: str, body: dict, status: int = 200) -> dict:
        r = httpx.post(f"{_client().base_url}{path}", json=body, timeout=120)
        assert r.status_code == status, r.text
        return r.json()

    def index(marker: str, heading: str = "Deadlocks") -> None:
        _write_course(tmp_path / marker, marker, heading)
        job = _finished(_client().index(SUBJECT, tmp_path / marker).id)
        assert job.state == "succeeded", job.error
        post(f"/api/subjects/{SUBJECT}/title", {"title": f"The {marker} course"})

    def restore() -> tuple[int, float]:
        shown = post("/api/restore/info", {"folder": str(drive)})["courses"]
        (digest,) = [c["digest"] for c in shown]
        chosen = {"subject": SUBJECT, "digest": digest, "replace": True}
        body = {"folder": str(drive), "courses": [chosen]}
        began = time.monotonic()
        (answer,) = post("/api/restore", body, 202)["courses"]
        return answer["job"]["id"], began

    def start():
        _until(lambda: runtime.read_start(), "Core to start")

    with _core(env):
        start()
        index("backedup")
        # The page's own Origin, on this Core's port.
        monkeypatch.setitem(ORIGIN, "Origin", _client().base_url)
        _study()
        backed = _shown()
        (answer,) = post("/api/backup", {"folder": str(drive), "confirmed": {}})["courses"]
        assert _finished(answer["job"]["id"]).state == "succeeded"
        index("older", "Circular wait deadlock")
        _another_test("older")
        old = _shown()
        assert all(old[part] != backed[part] for part in (0, 2, 4))  # title, tests, search
        job, began = restore()
        assert _finished(job).state == "succeeded"
        whole = time.monotonic() - began
        # The restored course is the backed-up one, with copies where its folder was linked.
        restored = _shown()
        assert restored[:-1] == backed[:-1]
        assert restored[-1] == {
            f"backedup/{k}": v for k, v in _files(tmp_path / "backedup").items()
        }
        backed = restored

    old_left = False
    kills = 0
    attempts = 0
    while kills < 5:
        attempts += 1
        assert attempts <= 40, f"only {kills} of {attempts} restores were killed while running"
        with _core(env) as core:
            start()
            if _shown() == backed:
                index("older", "Circular wait deadlock")
                _another_test(f"older-{kills}-{chance.random()}")
                old = _shown()
            job, began = restore()
            time.sleep(chance.uniform(0, whole))
            running = _client().job(job).state == "running"
            core.kill()
            core.wait(20)
        with _core(env):
            start()
            after = _shown()
            assert after in (old, backed), f"kill {kills}: neither the old course nor the restored"
        # Only a kill that landed inside the restore counts.
        kills += running
        old_left |= running and after == old
    print(f"{kills} restores killed in {attempts} attempts; one whole restore takes {whole:.1f} s")
    assert old_left, "no kill came before the restore's commit"
