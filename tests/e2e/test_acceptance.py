import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import time
import zipfile

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from groundly_client import Client as GroundlyClient
from groundly_contracts import runtime

pytestmark = [pytest.mark.slow, pytest.mark.models]
QUERY = "circular wait deadlock conditions"
FINISHED = ("succeeded", "failed", "interrupted", "cancelled")


def snapshot(*folders):
    """Every file's relative path and content hash: equal snapshots mean byte-identical folders."""
    return {
        str(p): hashlib.sha256(p.read_bytes()).hexdigest()
        for f in folders
        for p in sorted(f.rglob("*"))
        if p.is_file()
    }


@pytest.fixture(scope="module")
def notes(tmp_path_factory):
    folder = tmp_path_factory.mktemp("notes") / "notes"
    folder.mkdir()
    (folder / "README.md").write_text("# Notes\n\nPomegranate orchard irrigation schedule.\n")
    return folder


@pytest.fixture(scope="module")
def started(tmp_path_factory, cached_models):
    home = tmp_path_factory.mktemp("home")
    required = [name for name, spec in cached_models.specs.items() if not spec.engine_title]
    cached_models.ensure(required)
    for name in required:
        folder = cached_models.path(name)
        shutil.copytree(folder, home / "models" / name / folder.name)
    env = {**os.environ, "GROUNDLY_HOME": str(home)}
    env.pop("GROUNDLY_RAG_EMBEDDER", None)  # the real bge-m3, never the hash stub

    def groundly(*argv):
        return subprocess.run(
            ["groundly", *argv], check=False, env=env, capture_output=True, text=True
        )

    started = groundly("start")
    assert started.returncode == 0, started.stderr
    yield home, env, groundly
    groundly("stop")


async def relay_outline(env):
    transport = StdioTransport(command="groundly", args=["mcp"], env=env)
    async with Client(transport) as relay:
        return (await relay.call_tool("outline", {"subject": "demo"})).structured_content


def test_0_start_leaves_rag_stopped(started, monkeypatch):
    home, _env, _groundly = started
    monkeypatch.setenv("GROUNDLY_HOME", str(home))
    info = runtime.read_start()
    assert info is not None
    status = GroundlyClient(info.url).status()
    assert status.rag.state == "stopped"
    assert status.rag.cause is None


async def test_1_index_links_the_tree_and_cites_the_source(started, corpus):
    _home, env, groundly = started
    indexed = groundly("index", "demo", str(corpus))
    assert indexed.returncode == 0, indexed.stdout + indexed.stderr
    assert "linked corpus" in indexed.stdout
    searched = groundly("search", "demo", QUERY)
    assert searched.returncode == 0, searched.stdout + searched.stderr
    assert searched.stdout.splitlines()[0].startswith(
        "1. groundly://demo/corpus/Lectures/01-processes.pdf#page=3"
    )
    outline = await relay_outline(env)
    assert {
        s["name"]: sorted(c["name"] for c in s["children"] if c["kind"] == "folder")
        for s in outline["sources"]
    } == {"corpus": ["Labs", "Lectures"]}


def test_2_a_second_readme_gets_its_own_uri(started, notes):
    _home, _env, groundly = started
    indexed = groundly("index", "demo", str(notes))
    assert indexed.returncode == 0, indexed.stdout + indexed.stderr
    first = groundly("search", "demo", "Write a minimal shell that forks a child")
    assert first.returncode == 0, first.stdout + first.stderr
    second = groundly("search", "demo", "Pomegranate orchard irrigation schedule")
    assert second.returncode == 0, second.stdout + second.stderr
    assert "groundly://demo/corpus/Labs/README.md" in first.stdout
    assert second.stdout.splitlines()[0].startswith("1. groundly://demo/notes/README.md")


async def test_11_an_agent_maps_the_course_through_the_relay(started, corpus):
    # Runs before test_4 deletes the lecture whose passages the first topic is chosen from.
    _home, env, _groundly = started
    deadlock = {
        "title": "Deadlock",
        "summary": "The conditions for deadlock, such as circular wait.",
    }
    revolution = {
        "title": "The French Revolution",
        "summary": "The causes of the 1789 revolution and the fall of the monarchy in France.",
    }
    transport = StdioTransport(command="groundly", args=["mcp"], env=env)
    async with Client(transport) as relay:
        both = (
            await relay.call_tool(
                "submit_tree", {"subject": "demo", "tree": [deadlock, revolution]}
            )
        ).structured_content
        assert not both["accepted"] and both["topics"] is None
        assert [r["path"] for r in both["rejections"]] == [[revolution["title"]]]
        assert both["rejections"][0]["reason"] == "below_relevance_cutoff"
        accepted = (
            await relay.call_tool("submit_tree", {"subject": "demo", "tree": [deadlock]})
        ).structured_content
        assert accepted["accepted"], accepted["rejections"]

    port = json.loads((_home / "start.json").read_text())["port"]
    client = GroundlyClient(f"http://127.0.0.1:{port}")
    topics = client.tree("demo").topics
    assert [t.title for t in topics] == ["Deadlock"]
    source = topics[0].sources[0]
    assert source.available
    assert source.text in [c.text for c in client.page(source.uri).chunks]


async def test_12_an_agent_writes_questions_through_the_relay(started):
    # Runs before test_4 deletes the lecture whose passage the topic cites.
    home, env, _groundly = started
    transport = StdioTransport(command="groundly", args=["mcp"], env=env)
    async with Client(transport) as relay:
        topics = (await relay.call_tool("outline", {"subject": "demo"})).structured_content[
            "topics"
        ]
        (deadlock,) = [t for t in topics if t["title"] == "Deadlock"]
        read = (
            await relay.call_tool("topic", {"subject": "demo", "topic_id": deadlock["id"]})
        ).structured_content
        passage = read["sources"][0]
        assert passage["handle"]
        options = [
            {"text": passage["text"][:250], "correct": True},
            {"text": "Deadlock is not part of this course.", "correct": False},
        ]
        stem = "What does the course say about the conditions for deadlock, such as circular wait?"
        result = (
            await relay.call_tool(
                "submit_questions",
                {
                    "subject": "demo",
                    "topic_id": deadlock["id"],
                    "questions": [
                        {
                            "kind": "single",
                            "stem": stem,
                            "options": options,
                            "handles": [passage["handle"]],
                        },
                        {
                            "kind": "single",
                            "stem": f"{stem} (a second wording)",
                            "options": options,
                            "handles": ["0000000000000000"],
                        },
                    ],
                },
            )
        ).structured_content
    assert [a["index"] for a in result["accepted"]] == [0]
    assert [(r["index"], r["reason"]) for r in result["rejected"]] == [(1, "unknown_passage")]

    port = json.loads((home / "start.json").read_text())["port"]
    (tree,) = GroundlyClient(f"http://127.0.0.1:{port}").tree("demo").topics
    assert (tree.title, tree.question_count) == ("Deadlock", 1)


def test_3_editing_one_file_reprocesses_only_it(started, corpus):
    _home, _env, groundly = started
    with (corpus / "Labs/README.md").open("a") as f:
        f.write("\nAlso handle the exit status of the child.\n")
    reindexed = groundly("index", "demo")
    assert reindexed.returncode == 0, reindexed.stdout + reindexed.stderr
    out = reindexed.stdout
    indexed = [line for line in out.splitlines() if line.startswith("indexed")]
    assert len(indexed) == 1
    assert indexed[0].startswith("indexed  corpus/Labs/README.md")
    unchanged = re.search(r"(\d+) unchanged", out)
    assert unchanged and int(unchanged[1]) > 0, out


def test_4_a_deleted_file_leaves_search(started, corpus):
    _home, _env, groundly = started
    (corpus / "Lectures/01-processes.pdf").unlink()
    reindexed = groundly("index", "demo")
    assert reindexed.returncode == 0, reindexed.stdout + reindexed.stderr
    assert "missing  corpus/Lectures/01-processes.pdf" in reindexed.stdout
    searched = groundly("search", "demo", QUERY)
    assert searched.returncode == 0, searched.stdout + searched.stderr
    assert "01-processes.pdf" not in searched.stdout


# Enough notes that a cancel or a kill lands while the real model is still working, with
# margin for a slow CLI start before the cancel.
MANY = 300


def _until(check, what: str, timeout: float = 600):
    """Poll `check` until it returns something truthy; fail naming `what` after `timeout`."""
    deadline = time.monotonic() + timeout
    while not (value := check()):
        assert time.monotonic() < deadline, f"timed out after {timeout} s waiting for {what}"
        time.sleep(0.1)
    return value


def test_5_a_job_survives_refresh_cancel_and_kill_9(started, tmp_path, monkeypatch):
    home, _env, groundly = started
    monkeypatch.setenv("GROUNDLY_HOME", str(home))
    many = tmp_path / "many"
    many.mkdir()
    for n in range(MANY):
        (many / f"note-{n:03}.md").write_text(f"# Note {n}\n\nLecture note number {n}.\n")

    def url() -> str:
        info = runtime.read_start()
        assert info is not None, "Core is not running"
        return info.url

    def job(job_id: int) -> dict:
        """What the page reads on every poll, from a fresh connection as after a refresh."""
        r = httpx.get(f"{url()}/api/jobs/{job_id}")
        assert r.status_code == 200, r.text
        return r.json()

    def has_indexed(job_id: int) -> dict | None:
        j = job(job_id)
        return j if any(f["status"] == "indexed" for f in j["items"]) else None

    first_id = GroundlyClient(url()).index("crash", many).id
    seen = _until(lambda: has_indexed(first_id), f"job {first_id} to commit a file")
    refreshed = job(first_id)
    assert refreshed["state"] == "running" and len(refreshed["items"]) >= len(seen["items"])

    running = job(first_id)
    assert running["state"] == "running" and len(running["items"]) < MANY, "no margin to cancel"
    cancelled = groundly("jobs", "cancel", str(first_id))
    assert cancelled.stdout.strip() == f"job {first_id} cancelling", cancelled.stderr
    done = _until(lambda: (j := job(first_id))["state"] in FINISHED and j, "the cancel")
    assert done["state"] == "cancelled" and len(done["items"]) < MANY

    second_id = GroundlyClient(url()).index("crash").id
    _until(lambda: has_indexed(second_id), f"job {second_id} to commit a file")
    core = runtime.read_start()
    assert core is not None
    os.kill(core.pid, signal.SIGKILL)
    _until(lambda: runtime.read_start() is None, "the killed Core to stop answering")

    restarted = groundly("start")
    assert restarted.returncode == 0, restarted.stderr
    killed = job(second_id)
    assert (killed["state"], killed["reason"]) == ("interrupted", "Core exited unexpectedly")
    retried = groundly("jobs", "retry", str(second_id))
    assert retried.returncode == 0, retried.stdout + retried.stderr
    assert retried.stdout.splitlines()[-1].endswith("succeeded")
    files = httpx.get(f"{url()}/api/subjects/crash/outline").json()["sources"][0]["children"]
    assert len(files) == MANY


def test_6_remove_leaves_the_folders_identical(started, corpus, notes):
    _home, _env, groundly = started
    folders = (corpus, notes)
    before = snapshot(*folders)
    removed = groundly("remove", "demo", "-y")
    assert removed.returncode == 0, removed.stdout + removed.stderr
    assert snapshot(*folders) == before
    subjects = groundly("subjects")
    assert subjects.returncode == 0, subjects.stdout + subjects.stderr
    listed = subjects.stdout.splitlines()
    assert not any(line.split()[0] == "demo" for line in listed if line.strip()), listed


def test_7_one_trace_spans_core_and_rag(started):
    home, _env, groundly = started
    stopped = groundly("stop")
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    restarted = groundly("start")  # stopping flushes both processes' span batches
    assert restarted.returncode == 0, restarted.stdout + restarted.stderr
    rows = (
        sqlite3.connect(home / "traces.db")
        .execute("select trace_id, service, name from spans")
        .fetchall()
    )
    by_trace: dict[str, set[tuple[str, str]]] = {}
    for trace_id, service, name in rows:
        by_trace.setdefault(trace_id, set()).add((service, name))
    wanted = {
        ("groundly-server", "GET /api/subjects/{subject}/search"),
        ("groundly-server", "Search"),
        ("groundly-rag", "POST /search"),
    }
    assert any(wanted <= spans for spans in by_trace.values())
    assert "circular wait" not in json.dumps(rows)


MEMORY_QUERY = "page fault not resident"


async def test_8_get_page_opens_the_cited_page_through_the_relay(started, corpus):
    _home, env, groundly = started
    indexed = groundly("index", "demo", str(corpus))
    assert indexed.returncode == 0, indexed.stdout + indexed.stderr
    transport = StdioTransport(command="groundly", args=["mcp"], env=env)
    async with Client(transport) as relay:
        hits = (
            await relay.call_tool("search", {"subject": "demo", "query": MEMORY_QUERY})
        ).structured_content["hits"]
        assert hits
        hit = hits[0]
        assert hit["uri"] == "groundly://demo/corpus/Lectures/02-memory.pdf#page=1"
        page = (await relay.call_tool("get_page", {"uri": hit["uri"]})).structured_content["result"]
        assert hit["text"] in [c["text"] for c in page]
        assert all(c["page"] == hit["page"] for c in page)
        past_end = (
            await relay.call_tool(
                "get_page",
                {"uri": "groundly://demo/corpus/Lectures/02-memory.pdf#page=99"},
            )
        ).structured_content["result"]
        assert past_end == []


def test_9_search_explain_shows_three_channels_and_the_rerank(started, corpus):
    _home, _env, groundly = started
    explained = groundly("search", "demo", MEMORY_QUERY, "--explain")
    assert explained.returncode == 0, explained.stdout + explained.stderr
    assert any(
        re.search(
            r"dense #\d+\s+sparse #\d+\s+bm25 #\d+\s+rrf \d\.\d{4} \(#\d+\)\s+rerank -?\d+\.\d{2}",
            line,
        )
        for line in explained.stdout.splitlines()
    ), explained.stdout

    unreranked = groundly("search", "demo", MEMORY_QUERY, "--no-rerank", "--explain")
    assert unreranked.returncode == 0, unreranked.stdout + unreranked.stderr
    assert any(
        re.search(r"dense #\d+\s+sparse #\d+\s+bm25 #\d+\s+rrf \d\.\d{4} \(#\d+\)", line)
        for line in unreranked.stdout.splitlines()
    ), unreranked.stdout
    assert "rerank" not in unreranked.stdout


def test_10_the_material_route_serves_the_cited_pdf(started, corpus):
    home, _env, _groundly = started
    port = json.loads((home / "start.json").read_text())["port"]
    url = f"http://127.0.0.1:{port}"
    search = httpx.get(f"{url}/api/subjects/demo/search", params={"q": MEMORY_QUERY})
    assert search.status_code == 200, search.text
    hit = search.json()["hits"][0]
    assert (hit["source"], hit["relative_path"], hit["page"]) == (
        "corpus",
        "Lectures/02-memory.pdf",
        1,
    )
    material = httpx.get(f"{url}/s/demo/materials/{hit['source']}/{hit['relative_path']}")
    assert material.status_code == 200
    assert material.headers["content-type"] == "application/pdf"
    assert material.headers["content-disposition"] == "inline"
    assert material.headers["x-content-type-options"] == "nosniff"
    assert material.content == (corpus / hit["relative_path"]).read_bytes()
    assert httpx.get(f"{url}/s/demo/materials/corpus/Lectures/missing.pdf").status_code == 404


async def test_cache_clear_preserves_search_and_page(started, monkeypatch):
    home, env, groundly = started
    monkeypatch.setenv("GROUNDLY_HOME", str(home))
    info = runtime.read_start()
    assert info is not None
    client = GroundlyClient(info.url)

    listing_before = client.cache("demo")
    assert listing_before.items and listing_before.items[0].entries > 0

    transport = StdioTransport(command="groundly", args=["mcp"], env=env)

    async def snapshot_evidence() -> tuple[dict, dict, dict, dict]:
        search_http = client.search("demo", MEMORY_QUERY).model_dump()
        assert search_http["hits"]
        uri = search_http["hits"][0]["uri"]
        page_http = client.page(uri).model_dump()
        async with Client(transport) as relay:
            search_mcp = (
                await relay.call_tool("search", {"subject": "demo", "query": MEMORY_QUERY})
            ).structured_content
            page_mcp = (await relay.call_tool("get_page", {"uri": uri})).structured_content
        return search_http, page_http, search_mcp, page_mcp

    before = await snapshot_evidence()

    cleared = groundly("cache", "clear", "demo", "-y")
    assert cleared.returncode == 0, cleared.stdout + cleared.stderr
    listing_after = client.cache("demo").items
    assert [(item.subject, item.entries, item.bytes) for item in listing_after] == [("demo", 0, 0)]

    after = await snapshot_evidence()
    assert after == before


def test_a_subject_round_trips_through_a_bundle(started, corpus, tmp_path, monkeypatch):
    home, _env, groundly = started
    monkeypatch.setenv("GROUNDLY_HOME", str(home))
    info = runtime.read_start()
    assert info is not None
    client = GroundlyClient(info.url)

    def hits(subject):
        searched = groundly("search", subject, MEMORY_QUERY)
        assert searched.returncode == 0, searched.stdout + searched.stderr
        return re.findall(rf"groundly://{subject}/(\S+)", searched.stdout)

    indexed = groundly("index", "demo", str(corpus))
    assert indexed.returncode == 0, indexed.stdout + indexed.stderr
    original = hits("demo")
    assert original[0] == "corpus/Lectures/02-memory.pdf#page=1"
    bundle = tmp_path / "demo.groundly"
    exported = groundly("export", "demo", "--to", str(bundle))
    assert exported.returncode == 0, exported.stdout + exported.stderr

    assert client.status().rag.models
    unloaded = groundly("models", "unload")
    assert unloaded.returncode == 0, unloaded.stdout + unloaded.stderr
    assert "RAG stopped" in unloaded.stdout

    imported = groundly("import", str(bundle), "--as", "demo2")
    assert imported.returncode == 0, imported.stdout + imported.stderr
    rag = client.status().rag
    # Running, so the empty list is RAG's own answer and not that of a stopped service.
    assert (rag.state, rag.models) == ("running", [])

    assert hits("demo2") == original

    # An outcome that is missing leaves its file waiting.
    with contextlib.closing(sqlite3.connect(home / "subjects/demo/subject.db")) as db, db:
        db.execute(
            "DELETE FROM index_outcomes WHERE material_id = "
            "(SELECT id FROM materials WHERE relative_path = 'Lectures/02-memory.pdf')"
        )
    exported = groundly("export", "demo", "--to", str(bundle), "-y")
    assert exported.returncode == 0, exported.stdout + exported.stderr
    assert (
        "1 file is waiting to be indexed. They are not in this bundle. Run `groundly index demo`."
        in exported.stdout
    )
    with zipfile.ZipFile(bundle) as packed:
        names = packed.namelist()
    assert any(n.startswith("materials/") for n in names)
    assert not any(n.endswith("Lectures/02-memory.pdf") for n in names)
