"""Backup and restore over HTTP, on a real index."""

import asyncio
import json
import shutil
import threading
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastmcp import Client
from groundly_rag import transfer
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.modules.sharing import BackupFolderFailed, adapters
from groundly_server.modules.sharing.adapters import FolderBackups, FolderBundles
from groundly_server.modules.sharing.application import RunImportJobHandler
from groundly_server.modules.sharing.backup import RunBackupJobHandler
from groundly_server.modules.sharing.domain import ZIP_FIRST
from groundly_server.settings import Settings

from tests.conftest import indexed, running, wait_job
from tests.ids import number
from tests.integration.test_practice_http import ORIGIN
from tests.integration.test_questions import _three
from tests.integration.test_topic_map import PDF
from tests.runs import run_core
from tests.server.bundles import sound_bundle
from tests.worker import FixedWorker, no_agents

QUERY = "circular wait deadlock"
NOTES = "# Deadlocks\n\nA circular wait deadlock needs mutual exclusion and hold and wait in {}.\n"


def _folder(tmp_path, name: str, text: str | None = None):
    folder = tmp_path / name
    folder.mkdir()
    (folder / f"{name}.md").write_text(text or NOTES.format(name))
    return folder


async def _back_up(client, folder, confirmed=None) -> dict:
    r = await client.post("/api/backup", json={"folder": str(folder), "confirmed": confirmed or {}})
    assert r.status_code == 200, r.text
    return r.json()


async def _backed_up(client, folder) -> dict:
    reply = await _back_up(client, folder)
    for course in reply["courses"]:
        assert course["state"] == "job", course
        job = await wait_job(client, course["job"]["id"])
        assert job["state"] == "succeeded", job
    return reply


async def _info(client, folder) -> dict:
    r = await client.post("/api/restore/info", json={"folder": str(folder)})
    assert r.status_code == 200, r.text
    return {c["subject"]: c for c in r.json()["courses"]}


async def _restore(client, folder, *names, replace=False) -> dict:
    """The restore request's answer by course."""
    shown = await _info(client, folder)
    courses = [{"subject": n, "digest": shown[n]["digest"], "replace": replace} for n in names]
    r = await client.post("/api/restore", json={"folder": str(folder), "courses": courses})
    assert r.status_code == 202, r.text
    return {c["subject"]: c for c in r.json()["courses"]}


async def _restored(client, folder, *names, replace=False) -> None:
    for course in (await _restore(client, folder, *names, replace=replace)).values():
        job = await wait_job(client, course["job"]["id"])
        assert job["state"] == "succeeded", job


@asynccontextmanager
async def _home(home, cached_models, **more):
    """A Core of its own on another home. `more` is for its RAG's `create_app`."""
    rag = httpx.AsyncClient(
        transport=httpx.ASGITransport(
            create_rag(
                models=cached_models,
                token="t",
                home=home,
                embedder=HashEmbedder(),
                reranker=OverlapReranker(),
                **more,
            )
        ),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    app = build_app(Settings(home=home, port=8765), FixedWorker(rag), *no_agents())
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        yield app, client


async def _json(client, path, **params):
    r = await client.get(path, params=params)
    assert r.status_code == 200, r.text
    return r.json()


async def _studied(app, client, subject) -> None:
    """A map, one question of each kind, two tests, one answer reviewed and one waiting."""
    hits = (await _json(client, f"/api/subjects/{subject}/search", q=QUERY))["hits"]
    words = hits[0]["text"].split()
    async with Client(app.state.mcp) as mcp:

        async def call(tool, **arguments):
            result = await mcp.call_tool(tool, {"subject": subject, **arguments})
            return result.structured_content

        tree = [{"title": " ".join(words[:3]), "summary": " ".join(words[:12])}]
        topic = (await call("submit_tree", tree=tree))["topics"][0]["id"]
        passage = (await call("topic", topic_id=topic))["sources"][0]
        added = await call("submit_questions", topic_id=topic, questions=_three(passage))
        assert added["rejected"] == [], added
        single, multiple, open_ = (number(a["id"]) for a in added["accepted"])
        base = f"/api/subjects/{subject}"
        for token in ("one", "two"):
            drawn = await _json(client, f"{base}/test", topic=number(topic))
            body = {
                "token": token,
                "bank": drawn["bank"],
                "topic_id": number(topic),
                "answers": [
                    {"question_id": single, "selected": [0]},
                    {"question_id": multiple, "selected": [1]},
                    {"question_id": open_, "text": f"my answer {token}"},
                ],
            }
            made = await client.post(f"{base}/attempts", json=body, headers=ORIGIN)
            assert made.status_code == 200, made.text
        waiting = (await call("answers_to_review"))["answers"]
        review = {"answer_id": waiting[0]["answer_id"], "correct": True, "comment": "well put"}
        await call("review_answers", reviews=[review])


async def _page(client, uri) -> dict:
    """A restored source has its folder even if the backup lacks its files, so what says
    whether a folder is there is left out."""
    page = await _json(client, "/api/page", uri=uri)
    return page | {"chunks": [c | {"available": None} for c in page["chunks"]]}


async def _state(app, client, subject) -> dict:
    """All a student sees of a course, and the passages search returns."""
    base = f"/api/subjects/{subject}"
    attempts = (await _json(client, f"{base}/attempts"))["attempts"]
    hits = (await _json(client, f"{base}/search", q=QUERY, k=20))["hits"]
    # Equal scores come in the order their passages were stored, which a restore may change.
    hits = sorted(hits, key=lambda h: h["uri"])
    standings = await _json(client, "/api/progress")
    async with Client(app.state.mcp) as mcp:
        outline = (await mcp.call_tool("outline", {"subject": subject})).structured_content
        topic = await mcp.call_tool(
            "topic", {"subject": subject, "topic_id": outline["topics"][0]["id"]}
        )
    # Each course tags its own IDs; the numbers are the same.
    read = topic.structured_content
    questions = [q | {"id": number(q["id"])} for q in read["questions"]]
    return {
        "tree": await _json(client, f"{base}/tree"),
        "questions": questions,
        "attempts": attempts,
        "results": [await _json(client, f"{base}/attempts/{a['id']}") for a in attempts],
        "progress": await _json(client, f"{base}/progress"),
        # `bank` marks one course's bank, so a restored course has its own.
        "standings": [s | {"bank": None} for s in standings["subjects"] if s["subject"] == subject],
        "hits": [(h["uri"], h["text"], h["score"]) for h in hits],
        "pages": [await _page(client, h["uri"]) for h in hits],
    }


async def test_a_restored_course_is_the_course_that_was_backed_up(
    core, tmp_path, cached_models, monkeypatch
):
    app, client = core
    drive = tmp_path / "drive"
    linked = _folder(tmp_path, "linked")
    shutil.copy(PDF, linked / PDF.name)
    usb = _folder(tmp_path, "usb")
    for folder, extra in ((linked, {}), (_folder(tmp_path, "copied"), {"copy": True}), (usb, {})):
        job = await indexed(client, "demo", path=str(folder), **extra)
        assert job["state"] == "succeeded", job
    assert await indexed(client, "os", path=str(_folder(tmp_path, "other")))
    for subject in ("demo", "os"):
        await _studied(app, client, subject)
    usb.rename(tmp_path / "unplugged")
    before = {s: await _state(app, client, s) for s in ("demo", "os")}
    assert {"linked", "copied", "usb"} <= {u.split("/")[3] for u, *_ in before["demo"]["hits"]}
    await _backed_up(client, drive)

    encode = HashEmbedder.encode

    def only_the_query(self, texts, *args, **kwargs):
        assert list(texts) == [QUERY], "a model was used"
        return encode(self, texts, *args, **kwargs)

    monkeypatch.setattr(HashEmbedder, "encode", only_the_query)
    monkeypatch.setattr(
        "groundly_rag.app.SubprocessExtractor", lambda **_: pytest.fail("a file was extracted")
    )
    async with _home(tmp_path / "second", cached_models) as (other_app, other):
        await _restored(other, drive, "demo", "os")
        for subject, expected in before.items():
            assert await _state(other_app, other, subject) == expected
        pdf = await other.get(f"/s/demo/materials/linked/{PDF.name}")
        assert pdf.status_code == 200 and pdf.content == PDF.read_bytes()


async def test_a_backup_beside_an_agent_run(tmp_path, cached_models):
    async with run_core(tmp_path, cached_models, script={"steps": [{"sleep": 30}]}) as rc:
        await rc.course()
        run = await rc.start()
        route = f"/api/jobs/{run}"
        async with asyncio.timeout(60):
            while (await rc.client.get(route)).json()["state"] != "running":
                await asyncio.sleep(0.02)
        await _backed_up(rc.client, tmp_path / "drive")
        assert (await rc.client.get(route)).json()["state"] == "running"
        await rc.client.post(f"{route}/cancel", json={})
        assert (await rc.finished(run))["state"] == "cancelled"


async def test_a_slow_folder_holds_nothing_up(tmp_path, cached_models, monkeypatch):
    async with run_core(tmp_path, cached_models, script={"steps": [{"sleep": 60}]}) as rc:
        folder = await rc.course()
        for n in range(30):
            (folder / f"slow-{n}.md").write_text(NOTES.format(n))
        await indexed(rc.client, "demo", path=str(folder))
        # `_studied` sends the Origin of the other tests' Core.
        monkeypatch.setitem(ORIGIN, "Origin", rc.url)
        await _studied(rc.app, rc.client, "demo")
        base = "/api/subjects/demo"
        topic = (await _json(rc.client, f"{base}/tree"))["topics"][0]["id"]
        drawn = await _json(rc.client, f"{base}/test", topic=topic)
        (single,) = [q for q in drawn["questions"] if q["kind"] == "single"]

        copying = threading.Event()
        store = FolderBackups.store

        def slowly(self, folder, subject, sha256, size, source, stop, wrote):
            def slow(count):
                copying.set()
                time.sleep(0.5)  # writing a chunk takes that long
                wrote(count)

            return store(self, folder, subject, sha256, size, source, stop, slow)

        monkeypatch.setattr(FolderBackups, "store", slowly)
        (course,) = (await _back_up(rc.client, tmp_path / "drive"))["courses"]
        assert await asyncio.to_thread(copying.wait, 60)
        backup = f"/api/jobs/{course['job']['id']}"

        other = await indexed(rc.client, "os", path=str(_folder(tmp_path, "other")))
        assert other["state"] == "succeeded", other
        run = await rc.start("write", topic_id=topic)
        async with asyncio.timeout(30):
            while (await rc.client.get(f"/api/jobs/{run}")).json()["state"] != "running":
                await asyncio.sleep(0.02)

        answer = {"question_id": single["id"], "selected": [0]}
        posts = [
            (f"{base}/questions/{single['id']}/check", {"bank": drawn["bank"], "selected": [0]}),
            (f"{base}/attempts", {"token": "slow", "bank": drawn["bank"], "answers": [answer]}),
        ]
        for route, body in posts:
            began = time.monotonic()
            r = await rc.client.post(route, json=body, headers=ORIGIN)
            assert r.status_code == 200, r.text
            assert time.monotonic() - began < 1, route

        # Still copying: nothing above waited for the backup to end.
        assert (await rc.client.get(backup)).json()["state"] == "running"
        await rc.client.post(f"{backup}/cancel", json={})
        assert (await wait_job(rc.client, course["job"]["id"]))["state"] == "cancelled"
        await rc.client.post(f"/api/jobs/{run}/cancel", json={})
        assert (await rc.finished(run))["state"] == "cancelled"


def _big() -> str:
    words = " ".join(f"word{n}" for n in range(300))
    return "".join(f"# Section {n}\n\n{QUERY} {n} {words}\n\n" for n in range(120))


def _hold(monkeypatch, phase: str) -> threading.Event:
    """Makes one phase of a backup take far longer than the test; set once it is in it. Only
    the backup's own stop ends it early."""
    started = threading.Event()
    if phase == "export":

        def slow(raw):
            started.set()
            time.sleep(0.1)
            return json.loads(raw)

        monkeypatch.setattr(
            transfer,
            "json",
            SimpleNamespace(loads=slow, dumps=json.dumps, JSONDecodeError=json.JSONDecodeError),
        )
    elif phase == "copying":
        store = FolderBackups.store

        def slowly(self, folder, subject, sha256, size, source, stop, wrote):
            def opened():
                inner = source()
                read = inner.read

                def slow_read(n=-1):
                    started.set()
                    time.sleep(0.05)
                    return read(min(n, 64))

                inner.read = slow_read
                return inner

            return store(self, folder, subject, sha256, size, opened, stop, wrote)

        monkeypatch.setattr(FolderBackups, "store", slowly)
    else:
        replace_list = FolderBackups.replace_list

        def held(self, folder, subject, raw, allowed, stop):
            started.set()
            until = time.monotonic() + 20
            while not stop() and time.monotonic() < until:
                time.sleep(0.01)
            replace_list(self, folder, subject, raw, allowed, stop)

        monkeypatch.setattr(FolderBackups, "replace_list", held)
    return started


@pytest.mark.parametrize("phase", ["export", "copying", "list"])
@pytest.mark.parametrize("action", ["remove", "replace"])
async def test_remove_and_replace_end_a_backup_within_a_second(
    core, tmp_path, monkeypatch, phase, action
):
    _app, client = core
    for name in ("apd", "twin"):
        await indexed(client, name, path=str(_folder(tmp_path, f"of-{name}", _big())))

    async def timed(name) -> float:
        bundle = sound_bundle(tmp_path, subject=name) if action == "replace" else None
        began = time.monotonic()
        if bundle is None:
            r = await client.post(f"/api/subjects/{name}/remove", json={})
            assert r.status_code == 200, r.text
        else:
            body = {"path": str(bundle), "replace": True}
            r = await client.post("/api/import", json=body)
            assert r.status_code == 202, r.text
            assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"
        return time.monotonic() - began

    without = await timed("twin")
    if action == "replace":
        await client.post("/api/subjects/twin/remove", json={})
    started = _hold(monkeypatch, phase)
    (course,) = (await _back_up(client, tmp_path / "drive"))["courses"]
    assert await asyncio.to_thread(started.wait, 60)
    route = f"/api/jobs/{course['job']['id']}"
    assert (await client.get(route)).json()["state"] == "running"

    assert await timed("apd") <= without + 1
    ended = await wait_job(client, course["job"]["id"], timeout=10)
    assert ended["state"] == "failed", ended
    # An import's index build makes an export give way first, and the course is being read.
    causes = ["was stopped so that apd"]
    if (action, phase) == ("replace", "export"):
        causes.append("apd is being replaced by an import")
    assert any(cause in ended["error"] for cause in causes), ended


async def test_backups_are_listed_only_when_asked_for(core, tmp_path):
    _app, client = core
    await indexed(client, "apd", path=str(_folder(tmp_path, "notes")))
    (course,) = (await _backed_up(client, tmp_path / "drive"))["courses"]
    assert course["job"]["kind"] == "backup"
    assert [j["kind"] for j in (await _json(client, "/api/jobs"))["jobs"]] == ["index"]
    listed = (await _json(client, "/api/jobs", backups="true"))["jobs"]
    assert [j["kind"] for j in listed] == ["backup", "index"]
    assert str(tmp_path) not in json.dumps(listed)


async def _refused_retry(client, job_id: int, said: str, tmp_path) -> None:
    r = await client.post(f"/api/jobs/{job_id}/retry", json={})
    assert r.status_code == 409 and said in r.json()["detail"], r.text
    assert str(tmp_path) not in r.json()["detail"]


async def test_a_refused_retry_names_its_command(core, tmp_path, cached_models, monkeypatch):
    _app, client = core
    drive = tmp_path / "drive"
    await indexed(client, "apd", path=str(_folder(tmp_path, "notes")))
    (course,) = (await _backed_up(client, drive))["courses"]
    await _refused_retry(client, course["job"]["id"], "groundly backup --to <folder>", tmp_path)

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    said = "groundly restore <folder> apd --replace"
    with monkeypatch.context() as patch:
        patch.setattr(FolderBundles, "extract", full)
        replacing = (await _restore(client, drive, "apd", replace=True))["apd"]["job"]
        assert (await wait_job(client, replacing["id"]))["state"] == "failed"
        await _refused_retry(client, replacing["id"], said, tmp_path)

        async with _home(tmp_path / "second", cached_models) as (_, other):
            job = (await _restore(other, drive, "apd"))["apd"]["job"]
            assert (await wait_job(other, job["id"]))["state"] == "failed"
            # A course made meanwhile whose name differs only in case, then of the name itself.
            await indexed(other, "APD", path=str(_folder(tmp_path, "upper")))
            await _refused_retry(other, job["id"], "differs from apd only in case", tmp_path)
            assert (await other.post("/api/subjects/APD/remove", json={})).status_code == 200
            await indexed(other, "apd", path=str(_folder(tmp_path, "lower")))
            await _refused_retry(other, job["id"], said, tmp_path)


async def test_each_refusal_has_its_status(core, tmp_path, monkeypatch):
    _app, client = core
    linked = _folder(tmp_path, "linked")
    await indexed(client, "apd", path=str(linked))
    plain = _folder(tmp_path, "plain")
    file = plain / "plain.md"

    async def refused(route, folder, status, said):
        body = {"folder": str(folder)}
        if route == "/api/restore":
            body["courses"] = [{"subject": "apd", "digest": "0" * 64}]
        r = await client.post(route, json=body)
        assert (r.status_code, said in r.json()["detail"]) == (status, True), r.text
        return r.json()["detail"]

    await refused("/api/backup", plain, 422, "is not empty and is not a Groundly backup")
    await refused("/api/backup", "relative", 422, "absolute path")
    inside = await refused("/api/backup", linked / "backup", 422, "a linked course folder")
    # The one path it names is the request's own.
    assert inside.startswith(str(linked / "backup")) and inside.count(str(tmp_path)) == 1
    for route in ("/api/restore/info", "/api/restore"):
        await refused(route, file, 422, ZIP_FIRST)
        await refused(route, plain, 422, "is not a Groundly backup")

    def away(*args):
        raise BackupFolderFailed("the backup folder can't be reached")

    with monkeypatch.context() as patch:
        patch.setattr(FolderBackups, "courses", away)
        for route in ("/api/backup", "/api/restore/info", "/api/restore"):
            await refused(route, tmp_path / "drive", 409, "can't be reached")

    for courses in ([], [{"subject": "apd", "digest": "0" * 64}] * 2):
        r = await client.post("/api/restore", json={"folder": str(plain), "courses": courses})
        assert r.status_code == 422, r.text
    assert (await _json(client, "/api/jobs", backups="true"))["jobs"][0]["kind"] == "index"


async def test_no_cause_of_a_course_holds_a_path(core, tmp_path, monkeypatch):
    _app, client = core
    drive = tmp_path / "drive"
    for name in ("apd", "os", "pm"):
        await indexed(client, name, path=str(_folder(tmp_path, f"of-{name}")))
    await _backed_up(client, drive)
    subjects = tmp_path / "home/subjects"

    async def clean(r) -> str:
        assert str(tmp_path) not in r.text, r.text
        return r.text

    async def gone(route, body, call, owner):
        """The folder goes after the request was answered and before its job reads it."""
        original = getattr(owner, call)
        away = asyncio.Event()

        async def late(*args):
            await away.wait()
            return await original(*args)

        with monkeypatch.context() as patch:
            patch.setattr(owner, call, late)
            r = await client.post(route, json=body)
            assert r.is_success, r.text
            (job,) = [c["job"] for c in r.json()["courses"] if c.get("job")]
            drive.rename(tmp_path / "moved")
            away.set()
            done = await wait_job(client, job["id"])
        (tmp_path / "moved").rename(drive)
        assert done["state"] == "failed", done
        await clean(await client.get(f"/api/jobs/{job['id']}"))

    shown = await _info(client, drive)
    chosen = {"subject": "apd", "digest": shown["apd"]["digest"], "replace": True}
    body = {"folder": str(drive), "courses": [chosen]}
    # Only the jobs call these; a restore's reads through `FolderBundles`, which has the path.
    await gone("/api/restore", body, "handle", RunImportJobHandler)
    r = await client.post("/api/subjects/apd/title", json={"title": "changed"})
    assert r.status_code == 200, r.text
    await gone("/api/backup", {"folder": str(drive)}, "handle", RunBackupJobHandler)

    (subjects / "os/sources.toml").write_text("broken = [\n")
    (subjects / "pm/manifest.json").write_text("{")
    text = await clean(await client.post("/api/backup", json={"folder": str(drive)}))
    states = {c["subject"]: c["state"] for c in json.loads(text)["courses"]}
    assert (states["os"], states["pm"]) == ("failed", "failed"), text
    await clean(await client.post("/api/restore/info", json={"folder": str(drive)}))
    shown = await _info(client, drive)
    for name in ("os", "pm"):
        chosen = {"subject": name, "digest": shown["apd"]["digest"], "replace": True}
        if shown[name]["digest"]:
            chosen["digest"] = shown[name]["digest"]
        body = {"folder": str(drive), "courses": [chosen]}
        await clean(await client.post("/api/restore", json=body))


async def test_a_folder_name_that_is_not_utf_8_stops_neither_route(core, tmp_path, monkeypatch):
    _, client = core
    drive = tmp_path / "drive"
    assert (await indexed(client, "demo", path=str(_folder(tmp_path, "notes"))))["state"] == (
        "succeeded"
    )
    await _backed_up(client, drive)
    # As Python reads a Latin-1 "café" on Linux. macOS disks take no such name, so the listing
    # of the backup is given it.
    odd = "caf\udce9"
    names, lookup = adapters._Folder.names, adapters._Folder.lookup

    def with_odd(self):
        found = list(names(self))
        return [*found, odd] if "demo" in found else found

    def as_a_folder(self, name):
        return lookup(self, "demo" if name == odd else name)

    monkeypatch.setattr(adapters._Folder, "names", with_odd)
    monkeypatch.setattr(adapters._Folder, "lookup", as_a_folder)
    # It holds a list, so the backup names it as left.
    child = adapters._Folder.child
    monkeypatch.setattr(
        adapters._Folder, "child", lambda self, n: child(self, "demo" if n == odd else n)
    )

    shown = await _info(client, drive)
    reply = await _back_up(client, drive)

    assert set(shown) == {"demo", "caf\\udce9"}
    assert shown["demo"]["cause"] is None
    assert reply["left"] == ["caf\\udce9"]
