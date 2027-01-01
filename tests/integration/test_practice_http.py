"""A student takes a test over HTTP on a real index: draw, check, submit, read back."""

import json
import logging
import shutil
import sqlite3
from contextlib import asynccontextmanager

import pytest
from groundly_server.infra.workers import RagUnavailable
from groundly_server.modules.practice.adapters import SqlAttemptStore
from groundly_server.modules.subjects import UNREADABLE

from tests.ids import number
from tests.integration.test_questions import ANSWER, OPTIONS, _call, _mapping, _read, _three
from tests.worker import FixedWorker

ORIGIN = {"Origin": "http://127.0.0.1:8765"}
BIG = 2**63


@asynccontextmanager
async def _course(core, tmp_path):
    """An indexed, mapped course with one question of each kind: single, multiple, open."""
    async with _mapping(core, tmp_path) as (mcp, client, (topic, *_)):
        topic_id, read = await _read(mcp, topic)
        added = await _call(
            mcp, "submit_questions", topic_id=topic_id, questions=_three(read["sources"][0])
        )
        ids = [number(a["id"]) for a in added["accepted"]]
        assert len(ids) == 3, added
        yield mcp, client, number(topic_id), ids


async def _shown(mcp) -> str:
    """The course's one topic, as the tools take it."""
    return (await _call(mcp, "outline"))["topics"][0]["id"]


async def _shown_questions(mcp) -> list[str]:
    """The course's question IDs, as the tools take them."""
    read = await _call(mcp, "topic", topic_id=await _shown(mcp))
    return [q["id"] for q in read["questions"]]


async def _draw(client, **params):
    r = await client.get("/api/subjects/demo/test", params=params)
    assert r.status_code == 200, r.text
    return r.json()


async def test_a_test_is_taken_over_http(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, topic_id, ids):
        drawn = await _draw(client, topic=topic_id, n=5)
        by_id = {q["id"]: q for q in drawn["questions"]}
        assert sorted(by_id) == sorted(ids)
        single, multiple, open_ = (by_id[i] for i in ids)

        checked = await client.post(
            f"/api/subjects/demo/questions/{ids[0]}/check",
            json={"bank": drawn["bank"], "selected": [0]},
            headers=ORIGIN,
        )
        assert checked.status_code == 200, checked.text
        assert checked.json()["correct"] is True and checked.json()["key"] == [0]

        body = {
            "token": "tab-1",
            "bank": drawn["bank"],
            "topic_id": topic_id,
            "answers": [
                {"question_id": single["id"], "selected": [0]},
                {"question_id": multiple["id"], "selected": [1]},
                {"question_id": open_["id"], "text": "my answer"},
            ],
        }
        made = await client.post("/api/subjects/demo/attempts", json=body, headers=ORIGIN)
        assert made.status_code == 200, made.text
        result = (await client.get(f"/api/subjects/demo/attempts/{made.json()['id']}")).json()
        assert result["score"] == {"correct": 1, "graded": 2, "awaiting": 1}
        assert [a["state"] for a in result["answers"]] == ["correct", "wrong", "awaiting"]

        (listed,) = (await client.get("/api/subjects/demo/attempts")).json()["attempts"]
        assert listed["id"] == made.json()["id"] and listed["scope_topic_id"] == topic_id
        progress = (await client.get("/api/subjects/demo/progress")).json()
        assert progress["awaiting_review"] == 1

        whole = await client.post(
            "/api/subjects/demo/attempts",
            json={
                "token": "tab-2",
                "bank": drawn["bank"],
                "answers": [{"question_id": single["id"], "selected": [0]}],
            },
            headers=ORIGIN,
        )
        assert whole.status_code == 200, whole.text
        listed = (await client.get("/api/subjects/demo/attempts")).json()["attempts"]
        assert listed[0]["scope_topic_id"] is None


async def test_no_reply_gives_a_key_away(core, tmp_path):
    async with _course(core, tmp_path) as (mcp, client, topic_id, _ids):
        replies = {
            "draw": await _draw(client, topic=topic_id),
            "tree": (await client.get("/api/subjects/demo/tree")).json(),
            "progress": (await client.get("/api/subjects/demo/progress")).json(),
            "topic": await _call(mcp, "topic", topic_id=await _shown(mcp)),
            "outline": await _call(mcp, "outline"),
        }
    for name, reply in replies.items():
        text = json.dumps(reply)
        assert '"correct"' not in text and "reference_answer" not in text, name
        assert ANSWER not in text, name
    assert all(o in json.dumps(replies["draw"]) for o in OPTIONS)
    for name in ("tree", "progress", "outline"):
        assert not any(o in json.dumps(replies[name]) for o in OPTIONS), name


async def test_each_refusal_has_its_status_and_cause(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, topic_id, ids):
        bank = (await _draw(client))["bank"]
        base = "/api/subjects/demo"

        def attempt(**over):
            body = {
                "token": "t",
                "bank": bank,
                "answers": [{"question_id": ids[0], "selected": [0]}],
            }
            return client.post(f"{base}/attempts", json={**body, **over}, headers=ORIGIN)

        def check(question_id=ids[0], **over):
            return client.post(
                f"{base}/questions/{question_id}/check",
                json={"bank": bank, "selected": [0], **over},
                headers=ORIGIN,
            )

        responses = {
            "unknown subject": (await client.get("/api/subjects/nope/test"), 404),
            "n=7": (await client.get(f"{base}/test", params={"n": 7}), 422),
            "unknown topic": (
                await client.get(f"{base}/test", params={"topic": topic_id + 50}),
                404,
            ),
            "huge topic": (await client.get(f"{base}/test", params={"topic": BIG}), 422),
            "gone question": (await check(question_id=ids[-1] + 50), 404),
            "huge question": (await check(question_id=BIG), 422),
            "huge option": (await check(selected=[BIG]), 422),
            "check on open": (await check(question_id=ids[2]), 422),
            "huge topic id": (await attempt(topic_id=BIG), 422),
            "huge attempt question": (
                await attempt(answers=[{"question_id": BIG, "selected": [0]}]),
                422,
            ),
            "huge attempt option": (
                await attempt(answers=[{"question_id": ids[0], "selected": [BIG]}]),
                422,
            ),
            "no answers": (await attempt(answers=[]), 422),
            "unknown attempt": (await client.get(f"{base}/attempts/999"), 404),
            "huge attempt": (await client.get(f"{base}/attempts/{BIG}"), 422),
            "unknown attempt subject": (await client.get("/api/subjects/nope/attempts/1"), 404),
            "unknown progress subject": (await client.get("/api/subjects/nope/progress"), 404),
        }
        for name, (r, status) in responses.items():
            assert r.status_code == status, (name, r.text)
            detail = r.json()["detail"]
            assert isinstance(detail, str) and "code" not in r.json(), name
            assert not any(t in detail for t in ("submit_", "outline", "topic tool")), name
        wrong_type = await attempt(token=3)
        assert wrong_type.status_code == 422

        # Every question is removed after the draw: nothing is left to grade.
        await _call(_mcp, "remove_questions", question_ids=await _shown_questions(_mcp))
        gone = await attempt()
        assert gone.status_code == 409 and gone.json()["code"] == "nothing_left", gone.text


async def test_a_subject_added_again_refuses_an_old_test(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, topic_id, ids):
        old = await _draw(client, topic=topic_id)
        body = {
            "token": "t",
            "bank": old["bank"],
            "answers": [{"question_id": ids[0], "selected": [0]}],
        }
        made = await client.post("/api/subjects/demo/attempts", json=body, headers=ORIGIN)
        assert made.status_code == 200, made.text
        await client.post("/api/subjects/demo/remove", json={}, headers=ORIGIN)

    async with _course(core, tmp_path / "again") as (_mcp, client, _topic, new_ids):
        submit = await client.post(
            "/api/subjects/demo/attempts", json={**body, "token": "u"}, headers=ORIGIN
        )
        check = await client.post(
            f"/api/subjects/demo/questions/{new_ids[0]}/check",
            json={"bank": old["bank"], "selected": [0]},
            headers=ORIGIN,
        )
        for r in (submit, check):
            assert (r.status_code, r.json()["code"]) == (409, "bank_replaced"), r.text
        assert (await client.get("/api/subjects/demo/attempts")).json() == {"attempts": []}


@pytest.mark.parametrize("damage", ["newer", "bytes"])
async def test_a_broken_progress_file_costs_only_the_practice_routes(core, tmp_path, damage):
    async with _course(core, tmp_path) as (mcp, client, topic_id, _ids):
        file = tmp_path / "home" / "subjects" / "demo" / "progress.db"
        if damage == "newer":
            with sqlite3.connect(file) as conn:
                conn.execute("PRAGMA user_version = 99")
        else:
            file.write_bytes(b"not a database " * 100)
        for path in ("progress", "attempts", f"test?topic={topic_id}"):
            r = await client.get(f"/api/subjects/demo/{path}")
            assert r.status_code == 409, (path, r.text)
            assert "progress.db" in r.json()["detail"] and "code" not in r.json()
        assert (await client.get("/api/subjects/demo/tree")).status_code == 200
        assert (await _call(mcp, "outline"))["topics"]
        assert (await _call(mcp, "topic", topic_id=await _shown(mcp)))["title"]


async def test_the_practice_routes_never_need_rag(core, tmp_path, monkeypatch):
    async with _course(core, tmp_path) as (_mcp, client, topic_id, ids):

        def unreachable(self, work):
            raise RagUnavailable()

        with monkeypatch.context() as patch:
            patch.setattr(FixedWorker, "use", unreachable)
            drawn = await _draw(client, topic=topic_id)
            body = {
                "token": "t",
                "bank": drawn["bank"],
                "answers": [{"question_id": ids[0], "selected": [0]}],
            }
            made = await client.post("/api/subjects/demo/attempts", json=body, headers=ORIGIN)
            assert made.status_code == 200, made.text
            for path in ("progress", "attempts", f"attempts/{made.json()['id']}"):
                assert (await client.get(f"/api/subjects/demo/{path}")).status_code == 200, path


def _second(tmp_path):
    """A copy of the course under another name, never yet opened."""
    subjects = tmp_path / "home" / "subjects"
    other = shutil.copytree(subjects / "demo", subjects / "other")
    manifest = json.loads((other / "manifest.json").read_text())
    (other / "manifest.json").write_text(json.dumps({**manifest, "name": "other"}))
    return other


async def _standings(client):
    r = await client.get("/api/progress")
    assert r.status_code == 200, r.text
    reply = r.json()
    return {s["subject"]: s for s in reply["subjects"]}, {
        b["name"]: b["error"] for b in reply["broken"]
    }


@pytest.mark.parametrize("damage", ["newer", "bytes"])
async def test_a_broken_progress_file_costs_only_its_own_standing(core, tmp_path, damage):
    async with _course(core, tmp_path) as (_mcp, client, _topic_id, _ids):
        file = _second(tmp_path) / "progress.db"
        if damage == "newer":
            with sqlite3.connect(file) as conn:
                conn.execute("PRAGMA user_version = 99")
        else:
            file.write_bytes(b"not a database " * 100)
        subjects, broken = await _standings(client)
        assert list(subjects) == ["demo"] and subjects["demo"]["topics"] > 0
        assert list(broken) == ["other"] and "progress.db" in broken["other"]
        own = await client.get("/api/subjects/other/progress")
        assert own.json()["detail"] == broken["other"]


@pytest.mark.parametrize("fault", ["subject.db", "sources.toml", "manifest.json"])
async def test_a_damaged_subject_costs_only_its_own_standing(core, tmp_path, caplog, fault):
    async with _course(core, tmp_path) as (_mcp, client, _topic_id, _ids):
        other = _second(tmp_path)
        if fault == "subject.db":
            for extra in ("-wal", "-shm"):
                (other / f"subject.db{extra}").unlink(missing_ok=True)
            (other / "subject.db").write_bytes(b"not a database " * 100)
        elif fault == "sources.toml":
            (other / "sources.toml").write_text("[[sources")
        else:  # a manifest that names another course
            shutil.copy(other.parent / "demo" / "manifest.json", other / "manifest.json")
        with caplog.at_level(logging.DEBUG):
            subjects, broken = await _standings(client)
        assert list(subjects) == ["demo"] and subjects["demo"]["topics"] > 0
        listed = (await client.get("/api/subjects")).json()["broken"]
        assert broken == {b["name"]: b["error"] for b in listed} and list(broken) == ["other"]
        if fault == "subject.db":
            assert broken["other"] == UNREADABLE
        for text in (broken["other"] if fault == "subject.db" else "", caplog.text):
            assert "SELECT" not in text and "PRAGMA" not in text and "[SQL" not in text
        assert str(tmp_path) not in caplog.text


async def test_the_standings_list_the_broken_courses_the_course_list_does(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, _topic_id, _ids):
        other = _second(tmp_path)
        other.rename(other.parent / "bad name")
        subjects, broken = await _standings(client)
        listed = (await client.get("/api/subjects")).json()["broken"]
        assert list(subjects) == ["demo"] and list(broken) == ["bad name"]
        assert broken == {b["name"]: b["error"] for b in listed}


async def test_a_damaged_answer_keeps_its_error_text_out_of_the_reply(core, tmp_path, caplog):
    async with _course(core, tmp_path) as (_mcp, client, _topic_id, ids):
        body = {
            "token": "t",
            "bank": (await _draw(client))["bank"],
            "answers": [{"question_id": ids[0], "selected": [0]}],
        }
        made = await client.post("/api/subjects/demo/attempts", json=body, headers=ORIGIN)
        assert made.status_code == 200, made.text
        with sqlite3.connect(_second(tmp_path) / "progress.db") as conn:
            conn.execute("UPDATE answers SET response = 'PRIVATE_ANSWER'")
        with caplog.at_level(logging.DEBUG):
            r = await client.get("/api/progress")
        assert r.status_code == 200, r.text
        assert r.json()["broken"] == [{"name": "other", "error": UNREADABLE}]
        assert [s["subject"] for s in r.json()["subjects"]] == ["demo"]
        assert "PRIVATE_ANSWER" not in r.text + caplog.text


async def test_a_course_removed_during_the_standings_is_left_out(core, tmp_path, monkeypatch):
    async with _course(core, tmp_path) as (_mcp, client, _topic_id, _ids):
        other = _second(tmp_path)
        read, removed = SqlAttemptStore.read, []

        async def remove_then_read(self, subject):
            if subject == "other":
                shutil.rmtree(other)
                removed.append(subject)
            return await read(self, subject)

        monkeypatch.setattr(SqlAttemptStore, "read", remove_then_read)
        subjects, broken = await _standings(client)
        assert removed == ["other"]
        assert list(subjects) == ["demo"] and broken == {}


async def test_submit_refuses_a_topic_the_map_never_gave(core, tmp_path):
    async with _mapping(core, tmp_path) as (mcp, client, (first, second, *_)):
        stored = (await _call(mcp, "submit_tree", tree=[first, second]))["topics"]
        topic_id, removed = (number(t["id"]) for t in stored)
        read = await _call(mcp, "topic", topic_id=stored[0]["id"])
        added = await _call(
            mcp, "submit_questions", topic_id=stored[0]["id"], questions=_three(read["sources"][0])
        )
        single = number(added["accepted"][0]["id"])
        await _call(mcp, "submit_tree", tree=[first])
        bank = (await _draw(client, topic=topic_id))["bank"]

        async def submit(token, topic):
            body = {
                "token": token,
                "bank": bank,
                "topic_id": topic,
                "answers": [{"question_id": single, "selected": [0]}],
            }
            return await client.post("/api/subjects/demo/attempts", json=body, headers=ORIGIN)

        refused = await submit("never", removed + 1)
        assert refused.status_code == 404, refused.text
        assert refused.json()["detail"] == f"no topic has id {removed + 1} in this subject"
        assert (await client.get("/api/subjects/demo/attempts")).json()["attempts"] == []

        kept = await submit("gone", removed)
        assert kept.status_code == 200, kept.text
        assert (await submit("whole", None)).status_code == 200
        again = await submit("gone", removed + 1)
        assert again.status_code == 200 and again.json() == kept.json()
