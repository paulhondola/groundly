import hashlib
import json
import os
import shutil
import sqlite3
import subprocess

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

pytestmark = pytest.mark.slow
CORPUS = "tests/fixtures/corpus"
QUERY = "circular wait deadlock conditions"


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    return shutil.copytree(CORPUS, tmp_path_factory.mktemp("copy") / "corpus")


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
def started(tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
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


async def test_1_index_links_the_tree_and_cites_the_source(started, corpus):
    _home, env, groundly = started
    indexed = groundly("index", "demo", str(corpus))
    assert indexed.returncode == 0, indexed.stdout + indexed.stderr
    assert "linked corpus" in indexed.stdout
    out = groundly("search", "demo", QUERY).stdout
    assert out.splitlines()[0].startswith(
        "1. groundly://demo/corpus/Lectures/01-processes.pdf#page=3"
    )
    outline = await relay_outline(env)
    assert {
        s["name"]: sorted(c["name"] for c in s["children"] if c["kind"] == "folder")
        for s in outline["sources"]
    } == {"corpus": ["Labs", "Lectures"]}


def test_2_a_second_readme_gets_its_own_uri(started, notes):
    _home, _env, groundly = started
    assert groundly("index", "demo", str(notes)).returncode == 0
    first = groundly("search", "demo", "Write a minimal shell that forks a child").stdout
    second = groundly("search", "demo", "Pomegranate orchard irrigation schedule").stdout
    assert "groundly://demo/corpus/Labs/README.md" in first
    assert second.splitlines()[0].startswith("1. groundly://demo/notes/README.md")


def test_3_editing_one_file_reprocesses_only_it(started, corpus):
    _home, _env, groundly = started
    with (corpus / "Labs/README.md").open("a") as f:
        f.write("\nAlso handle the exit status of the child.\n")
    out = groundly("index", "demo").stdout
    indexed = [line for line in out.splitlines() if line.startswith("indexed")]
    assert len(indexed) == 1
    assert indexed[0].startswith("indexed  corpus/Labs/README.md")


def test_4_a_deleted_file_is_unavailable_but_searchable(started, corpus):
    _home, _env, groundly = started
    (corpus / "Lectures/01-processes.pdf").unlink()
    out = groundly("index", "demo").stdout
    assert "missing  corpus/Lectures/01-processes.pdf" in out
    hit = groundly("search", "demo", QUERY).stdout.splitlines()[0]
    assert "groundly://demo/corpus/Lectures/01-processes.pdf#page=3" in hit
    assert hit.endswith("[unavailable]")


def test_6_remove_leaves_the_folders_identical(started, corpus, notes):
    _home, _env, groundly = started
    folders = (corpus, notes)
    before = snapshot(*folders)
    removed = groundly("remove", "demo", "-y")
    assert removed.returncode == 0, removed.stdout + removed.stderr
    assert snapshot(*folders) == before


def test_7_one_trace_spans_core_and_rag(started):
    home, _env, groundly = started
    groundly("stop")
    groundly("start")  # stopping flushes both processes' span batches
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
