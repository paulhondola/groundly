import logging
import sqlite3
import zipfile

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from groundly_server.modules.sharing.adapters import FolderBackups, FolderBundles
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.conftest import indexed, until_jobs_traced, wait_job
from tests.ids import number


async def test_a_failed_mcp_call_leaves_no_query_or_message_in_traces(core, tmp_path):
    app, _client = core
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    async with Client(app.state.mcp) as mcp:
        with pytest.raises(ToolError):
            await mcp.call_tool("search", {"subject": "nosuch", "query": "SECRETQ4"})
        with pytest.raises(ToolError):
            await mcp.call_tool("search", {"subject": "nosuch", "query": ["SECRETQ5"]})
    shutdown_tracing()
    with sqlite3.connect(db) as c:
        dump = repr(c.execute("select * from spans").fetchall())
    assert "SECRETQ" not in dump and "nosuch" not in dump
    assert "mcp.session.id" not in dump


async def test_no_private_string_reaches_a_trace(core, tmp_path):
    _app, client = core
    db = tmp_path / "traces.db"
    folder = tmp_path / "SECRET_folder"
    folder.mkdir()
    (folder / "SECRET_notes.md").write_text("# SECRET_heading\n\nSECRET_text for retrieval.\n")
    (folder / "SECRET_fail.txt").write_text("")

    setup_tracing("groundly-server", db)
    try:
        job1 = await indexed(client, "course", path=str(folder))
        assert job1["state"] == "succeeded"

        hit_search = await client.get("/api/subjects/course/search", params={"q": "SECRET_text"})
        assert hit_search.status_code == 200 and hit_search.json()["hits"]
        miss_search = await client.get("/api/subjects/course/search", params={"q": "SECRET_query"})
        assert miss_search.status_code == 200

        sources_toml = tmp_path / "home/subjects/course/sources.toml"
        saved_toml = sources_toml.read_text(encoding="utf-8")
        sources_toml.write_text("SECRET_bad_toml = [\n", encoding="utf-8")
        r_fail = await client.post("/api/subjects/course/index", json={})
        assert r_fail.status_code == 202
        failed_job = await wait_job(client, r_fail.json()["id"])
        assert failed_job["state"] == "failed"

        sources_toml.write_text(saved_toml, encoding="utf-8")
        r_retry = await client.post(f"/api/jobs/{failed_job['id']}/retry", json={})
        assert r_retry.status_code == 200
        retried_job = await wait_job(client, r_retry.json()["id"])
        assert retried_job["state"] == "succeeded"
        await until_jobs_traced(db, job1["id"], failed_job["id"], retried_job["id"])
    finally:
        shutdown_tracing()

    with sqlite3.connect(db) as c:
        rows = c.execute("select * from spans").fetchall()
    assert len(rows) > 0
    names = {row[3] for row in rows}
    assert {
        "job",
        "RunIndexJob",
        "file",
        "extract",
        "embed",
        "store",
        "encode query",
        "channel dense",
        "channel sparse",
        "channel bm25",
        "fuse",
        "rerank",
        "RetryJob",
    } <= names
    assert "SECRET" not in repr(rows)


async def test_pipeline_traces_never_leak_headings_or_parser_failures(core, tmp_path):
    _app, client = core
    db = tmp_path / "traces-pipeline.db"
    folder = tmp_path / "SECRET_course"
    folder.mkdir()
    (folder / "SECRET_doc.md").write_text(
        "# SECRET_h1\n\n## SECRET_h2\n\nSECRET_evidence_word appears in body.\n",
        encoding="utf-8",
    )
    (folder / "SECRET_empty.txt").write_text("", encoding="utf-8")

    setup_tracing("groundly-server", db)
    try:
        job = await indexed(client, "course2", path=str(folder))
        assert job["state"] == "succeeded"
        r = await client.get("/api/subjects/course2/search", params={"q": "SECRET_evidence_word"})
        assert r.status_code == 200 and r.json()["hits"]
        await until_jobs_traced(db, job["id"])
    finally:
        shutdown_tracing()

    with sqlite3.connect(db) as c:
        rows = c.execute("select * from spans").fetchall()
    assert rows
    assert {"file", "extract", "embed", "store"} <= {row[3] for row in rows}
    assert "SECRET" not in repr(rows)


async def test_no_map_or_outline_path_reaches_a_trace(core, tmp_path):
    app, client = core
    db = tmp_path / "traces-map.db"
    folder = tmp_path / "SECRET_course"
    (folder / "SECRET_folder").mkdir(parents=True)
    (folder / "SECRET_folder" / "SECRET_notes.md").write_text(
        "# SECRET_heading\n\nSECRET_title SECRET_summary\n", encoding="utf-8"
    )

    setup_tracing("groundly-server", db)
    try:
        job = await indexed(client, "course", path=str(folder))
        await until_jobs_traced(db, job["id"])
        async with Client(app.state.mcp) as mcp:

            async def call(tool, **arguments):
                result = await mcp.call_tool(tool, {"subject": "course", **arguments})
                return result.structured_content

            assert (await call("outline", path="SECRET_course/SECRET_folder"))["headings"]
            topic = {"title": "SECRET_title", "summary": "SECRET_summary"}
            assert (await call("submit_tree", tree=[topic]))["accepted"]
            assert (await call("outline"))["topics"]
            absent = {"title": "SECRET_title", "summary": "SECRET_absent"}
            assert not (await call("submit_tree", tree=[absent]))["accepted"]
            with pytest.raises(ToolError):
                await call("outline", path="SECRET_nowhere")
            for name, arguments in (
                ("topic", {"topic_id": "SECRET_id"}),
                ("submit_tree", {"tree": [{**topic, "id": "SECRET_id"}]}),
                ("submit_questions", {"topic_id": "SECRET_id", "questions": []}),
            ):
                with pytest.raises(ToolError, match="SECRET_id"):
                    await call(name, **arguments)
    finally:
        shutdown_tracing()

    with sqlite3.connect(db) as c:
        rows = c.execute("select * from spans").fetchall()
    assert {"SubmitTree", "GetHeadings", "GetTopics"} <= {row[3] for row in rows}
    assert "SECRET" not in repr(rows)


async def test_no_question_text_reaches_a_trace(core, tmp_path):
    app, client = core
    db = tmp_path / "traces-questions.db"
    folder = tmp_path / "course"
    folder.mkdir()
    (folder / "notes.md").write_text("# Heading\n\nzebrafish quorum ledger harmonica lantern\n")

    setup_tracing("groundly-server", db)
    try:
        job = await indexed(client, "course", path=str(folder))
        await until_jobs_traced(db, job["id"])
        async with Client(app.state.mcp) as mcp:

            async def call(tool, **arguments):
                result = await mcp.call_tool(tool, {"subject": "course", **arguments})
                return result.structured_content

            tree = [{"title": "zebrafish quorum ledger", "summary": "harmonica lantern"}]
            topic_id = (await call("submit_tree", tree=tree))["topics"][0]["id"]
            handle = (await call("topic", topic_id=topic_id))["sources"][0]["handle"]

            def question(stem, handles):
                return {
                    "kind": "single",
                    "stem": stem,
                    "code": "SECRET_code = 1",
                    "options": [
                        {"text": "SECRET_right", "correct": True},
                        {"text": "SECRET_wrong", "correct": False},
                    ],
                    "handles": handles,
                }

            stem = "SECRET_stem zebrafish quorum ledger harmonica lantern"
            result = await call(
                "submit_questions",
                topic_id=topic_id,
                questions=[question(stem, [handle]), question("SECRET_other", ["SECRET_handle"])],
            )
            assert [a["index"] for a in result["accepted"]] == [0]
            assert [r["index"] for r in result["rejected"]] == [1]
            (read,) = (await call("topic", topic_id=topic_id))["questions"]
            await call("remove_questions", question_ids=[read["id"]])
    finally:
        shutdown_tracing()

    with sqlite3.connect(db) as c:
        rows = c.execute("select * from spans").fetchall()
    assert {"SubmitQuestions", "GetTopic", "RemoveQuestions"} <= {row[3] for row in rows}
    assert "SECRET" not in repr(rows)


async def test_no_answer_or_review_reaches_a_trace(core, tmp_path, caplog):
    app, client = core
    db = tmp_path / "traces-practice.db"
    folder = tmp_path / "course"
    folder.mkdir()
    (folder / "notes.md").write_text(
        "# Heading\n\nzebrafish quorum ledger SECRET_title harmonica lantern\n"
    )
    origin = {"Origin": "http://127.0.0.1:8765"}
    base = "/api/subjects/course"

    setup_tracing("groundly-server", db)
    try:
        job = await indexed(client, "course", path=str(folder))
        await until_jobs_traced(db, job["id"])
        async with Client(app.state.mcp) as mcp:

            async def call(tool, **arguments):
                result = await mcp.call_tool(tool, {"subject": "course", **arguments})
                return result.structured_content

            tree = [
                {
                    "title": "zebrafish quorum ledger SECRET_title",
                    "summary": "zebrafish quorum ledger harmonica lantern",
                }
            ]
            stored = await call("submit_tree", tree=tree)
            assert stored["accepted"], stored["rejections"]
            topic_id = stored["topics"][0]["id"]
            handle = (await call("topic", topic_id=topic_id))["sources"][0]["handle"]
            words = "zebrafish quorum ledger SECRET_title harmonica lantern"
            options = [
                {"text": "SECRET_right", "correct": True},
                {"text": "SECRET_wrong", "correct": False},
            ]
            questions = [
                {
                    "kind": "single",
                    "stem": f"SECRET_stem {words}",
                    "code": "SECRET_code = 1",
                    "options": options,
                    "handles": [handle],
                },
                {
                    "kind": "open",
                    "stem": f"SECRET_open {words}",
                    "reference_answer": "SECRET_reference",
                    "handles": [handle],
                },
            ]
            added = await call("submit_questions", topic_id=topic_id, questions=questions)
            single, open_ = (number(a["id"]) for a in added["accepted"])

            drawn = (await client.get(f"{base}/test", params={"topic": number(topic_id)})).json()
            checked = await client.post(
                f"{base}/questions/{single}/check",
                json={"bank": drawn["bank"], "selected": [0]},
                headers=origin,
            )
            assert checked.status_code == 200
            answers = [
                {"question_id": single, "selected": [0]},
                {"question_id": open_, "text": "SECRET_written"},
            ]
            made = await client.post(
                f"{base}/attempts",
                json={"token": "SECRET_token", "bank": drawn["bank"], "answers": answers},
                headers=origin,
            )
            assert made.status_code == 200
            refused = await client.post(
                f"{base}/attempts",
                json={"token": "SECRET_token2", "bank": "SECRET_bank", "answers": answers},
                headers=origin,
            )
            assert refused.status_code == 409
            assert (await client.get(f"{base}/attempts/{made.json()['id']}")).status_code == 200
            assert (await client.get(f"{base}/attempts")).status_code == 200

            await call("progress")
            (waiting,) = (await call("answers_to_review"))["answers"]
            review = {"answer_id": waiting["answer_id"], "correct": True, "comment": "SECRET_note"}
            progress_db = tmp_path / "home/subjects/course/progress.db"
            for table, action in (("attempts", "INSERT"), ("answers", "INSERT")):
                with sqlite3.connect(progress_db) as conn:
                    conn.execute(
                        f"CREATE TRIGGER broken BEFORE {action} ON {table} "
                        "BEGIN SELECT RAISE(FAIL, 'storage fault'); END"
                    )
                failed = await client.post(
                    f"{base}/attempts",
                    json={"token": "SECRET_failed", "bank": drawn["bank"], "answers": answers},
                    headers=origin,
                )
                assert failed.status_code == 409 and "SECRET" not in failed.text
                with sqlite3.connect(progress_db) as conn:
                    conn.execute("DROP TRIGGER broken")
            with sqlite3.connect(progress_db) as conn:
                conn.execute(
                    "CREATE TRIGGER broken BEFORE UPDATE ON answers "
                    "BEGIN SELECT RAISE(FAIL, 'storage fault'); END"
                )
            with pytest.raises(ToolError, match="progress.db") as fault:
                await call("review_answers", reviews=[review])
            assert "SECRET" not in str(fault.value)
            with sqlite3.connect(progress_db) as conn:
                conn.execute("DROP TRIGGER broken")
            assert "SECRET" not in caplog.text
            await call("review_answers", reviews=[review])
            with pytest.raises(ToolError):
                await call("review_answers", reviews=[review])
    finally:
        shutdown_tracing()

    with sqlite3.connect(db) as c:
        rows = c.execute("select * from spans").fetchall()
    assert {
        "DrawTest",
        "CheckAnswer",
        "SubmitAttempt",
        "GetAttempt",
        "ListAttempts",
        "GetProgress",
        "GetAnswersToReview",
        "ReviewAnswers",
    } <= {row[3] for row in rows}
    assert "SECRET" not in repr(rows)


async def test_export_and_import_spans_carry_no_path_name_or_text(core, tmp_path):
    _app, client = core
    db = tmp_path / "traces-bundles.db"
    folder = tmp_path / "SECRET_folder"
    folder.mkdir()
    (folder / "SECRET_notes.md").write_text("# SECRET_heading\n\nSECRET_text for retrieval.\n")
    bundle = tmp_path / "SECRET_bundle.groundly"
    hostile = tmp_path / "SECRET_hostile.groundly"

    setup_tracing("groundly-server", db)
    try:
        copied = await indexed(client, "course", path=str(folder), copy=True)
        assert copied["state"] == "succeeded", copied
        r = await client.post("/api/subjects/course/title", json={"title": "SECRET_title"})
        assert r.status_code == 200, r.text
        r = await client.get("/api/subjects/course/export/info")
        assert r.status_code == 200, r.text
        r = await client.get("/api/subjects/course/export")
        assert r.status_code == 200, r.text
        bundle.write_bytes(r.content)

        body = {"path": str(bundle), "name": "again"}
        assert (await client.post("/api/import/info", json=body)).status_code == 200
        r = await client.post("/api/import", json=body)
        assert r.status_code == 202, r.text
        assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"

        # Failures are where a message slips into a span: each of these quotes a marker.
        hostile.write_bytes(bundle.read_bytes())
        with zipfile.ZipFile(hostile, "a") as z:
            z.writestr("SECRET_entry", "x")
        r = await client.post("/api/import", json={"path": str(hostile), "name": "third"})
        failed = await wait_job(client, r.json()["id"])
        assert failed["state"] == "failed" and "SECRET_entry" in failed["error"], failed
        r = await client.post("/api/import", json={"path": str(tmp_path / "SECRET_gone")})
        assert r.status_code == 404 and "SECRET_gone" in r.text
        # A file that cannot be read fails the mirror. Once it is gone the folder is refused,
        # and a retry then finds the folder gone.
        (folder / "SECRET_notes.md").chmod(0)
        unread = await indexed(client, "course", path=str(folder), copy=True)
        assert unread["state"] == "failed" and "SECRET_folder" in unread["error"], unread
        (folder / "SECRET_notes.md").unlink()
        r = await client.post(
            "/api/subjects/course/index", json={"path": str(folder), "copy": True}
        )
        assert r.status_code == 422 and "SECRET_folder" in r.text, r.text
        folder.rmdir()
        r = await client.post(f"/api/jobs/{unread['id']}/retry", json={})
        assert r.status_code == 200, r.text
        gone = await wait_job(client, r.json()["id"])
        assert gone["state"] == "failed" and "SECRET_folder" in gone["error"], gone
        await until_jobs_traced(db, copied["id"], failed["id"], unread["id"], gone["id"])
    finally:
        shutdown_tracing()

    with sqlite3.connect(db) as c:
        rows = c.execute("select * from spans").fetchall()
    assert {
        "RunIndexJob",
        "GetExportInfo",
        "ExportBundle",
        "GetImportInfo",
        "EnqueueImport",
        "RunImportJob",
        "RetryJob",
    } <= {row[3] for row in rows}
    dump = repr(rows)
    assert "SECRET" not in dump
    assert str(tmp_path) not in dump


async def test_a_backup_leaves_no_private_text(core, tmp_path, caplog, monkeypatch):
    app, client = core
    db = tmp_path / "traces-backup.db"
    folder = tmp_path / "SECRET_folder"
    folder.mkdir()
    (folder / "SECRET_notes.md").write_text(
        "# SECRET_heading\n\nzebrafish quorum ledger SECRET_title harmonica lantern\n"
    )
    drive = tmp_path / "SECRET_drive"
    caplog.set_level(logging.INFO)

    async def back_up():
        r = await client.post("/api/backup", json={"folder": str(drive)})
        assert r.status_code == 200, r.text
        return await wait_job(client, r.json()["courses"][0]["job"]["id"])

    async def restore(digest):
        chosen = {"subject": "course", "digest": digest, "replace": True}
        r = await client.post("/api/restore", json={"folder": str(drive), "courses": [chosen]})
        assert r.status_code == 202, r.text
        return r.json()["courses"][0]

    def broken(*args, **kwargs):
        raise OSError(5, "SECRET_message", str(folder))

    setup_tracing("groundly-server", db)
    try:
        job = await indexed(client, "course", path=str(folder))
        await until_jobs_traced(db, job["id"])
        async with Client(app.state.mcp) as mcp:

            async def call(tool, **arguments):
                result = await mcp.call_tool(tool, {"subject": "course", **arguments})
                return result.structured_content

            words = "zebrafish quorum ledger SECRET_title harmonica lantern"
            tree = [{"title": words, "summary": words}]
            topic = (await call("submit_tree", tree=tree))["topics"][0]["id"]
            handle = (await call("topic", topic_id=topic))["sources"][0]["handle"]
            question = {
                "kind": "open",
                "stem": f"SECRET_stem {words}",
                "reference_answer": "SECRET_reference",
                "handles": [handle],
            }
            added = await call("submit_questions", topic_id=topic, questions=[question])
            assert added["accepted"], added
            answered = number(added["accepted"][0]["id"])
            drawn = await client.get("/api/subjects/course/test", params={"topic": number(topic)})
            attempt = {
                "token": "t",
                "bank": drawn.json()["bank"],
                "answers": [{"question_id": answered, "text": "SECRET_written"}],
            }
            origin = {"Origin": "http://127.0.0.1:8765"}
            made = await client.post("/api/subjects/course/attempts", json=attempt, headers=origin)
            assert made.status_code == 200, made.text
            (waiting,) = (await call("answers_to_review"))["answers"]
            review = {"answer_id": waiting["answer_id"], "correct": True}
            await call("review_answers", reviews=[review | {"comment": "SECRET_comment"}])

        caplog.clear()
        done = await back_up()
        assert done["state"] == "succeeded", done
        assert (
            await client.post("/api/subjects/course/title", json={"title": "SECRET_new"})
        ).is_success
        with monkeypatch.context() as patch:
            patch.setattr(FolderBackups, "replace_list", broken)
            failed = await back_up()
        assert failed["state"] == "failed", failed
        info = await client.post("/api/restore/info", json={"folder": str(drive)})
        assert info.json()["courses"][0]["tests"] == 1
        digest = info.json()["courses"][0]["digest"]
        restored = await wait_job(client, (await restore(digest))["job"]["id"])
        assert restored["state"] == "succeeded", restored
        assert (await restore("0" * 64))["cause"]
        with monkeypatch.context() as patch:
            patch.setattr(FolderBundles, "extract", broken)
            unrestored = await wait_job(client, (await restore(digest))["job"]["id"])
        assert unrestored["state"] == "failed", unrestored
        gone = await client.post("/api/restore/info", json={"folder": str(folder)})
        assert gone.status_code == 422
        ids = [done["id"], failed["id"], restored["id"], unrestored["id"]]
        await until_jobs_traced(db, *ids)
    finally:
        shutdown_tracing()

    with sqlite3.connect(db) as c:
        rows = c.execute("select * from spans").fetchall()
    assert {"BackUp", "RunBackupJob", "GetRestoreInfo", "Restore", "RunImportJob"} <= {
        row[3] for row in rows
    }
    assert "a backup failed" in caplog.text and "an import failed" in caplog.text
    for text in (repr(rows), caplog.text):
        assert "SECRET" not in text and str(tmp_path) not in text
