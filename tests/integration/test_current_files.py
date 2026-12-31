"""Every file state on every host: real files, the real RAG app, and only what a student would do
to reach each state."""

import asyncio
import json
import shutil
import sqlite3
import threading
from contextlib import asynccontextmanager, closing
from pathlib import Path

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import FastMCPTransport
from fastmcp.exceptions import ResourceError, ToolError
from groundly_client import Client as CliClient
from groundly_client import GroundlyError
from groundly_mcp import build_relay
from groundly_rag.embedder import HashEmbedder
from groundly_server.infra.rag import HttpRag
from groundly_server.modules.subjects.adapters import FileRegistry
from mcp.shared.exceptions import MCPError

from tests.conftest import indexed, wait_job
from tests.ids import number, tagged
from tests.integration.test_topic_map import _insert_blank_first_page

PDF = Path(__file__).parents[1] / "fixtures/corpus/Lectures/01-processes.pdf"
QUERY = "circular wait deadlock conditions"
SLIDES = "corpus/slides.pdf"
# None of these words is in the PDF.
KEPT = "zebrafish quorum ledger harmonica lantern"
HELD = "pelican abacus marigold tundra"
OLD, NEW = "quokka marmalade", "wombat chutney"
BASE = "/api/subjects/demo"


class Gate:
    """An index run waits at the embedder while closed. Queries embed too, so open it before any
    search."""

    def __init__(self) -> None:
        self.reached = threading.Event()
        self.opened = threading.Event()
        self.opened.set()

    def close(self) -> None:
        self.reached.clear()
        self.opened.clear()


@pytest.fixture(autouse=True)
async def index_runs_end():
    """RAG runs on the test's own loop, so an index run that outlives its test would report to a
    closed loop. Set up first, this waits after Core has stopped."""
    yield
    for thread in threading.enumerate():
        if thread.name == "rag-index":
            await asyncio.to_thread(thread.join, 60)
            assert not thread.is_alive(), "an index run did not end"


@pytest.fixture
def gate(monkeypatch):
    held = Gate()
    encode = HashEmbedder.encode

    def wait(self, texts):
        if not held.opened.is_set():
            held.reached.set()
            assert held.opened.wait(60), "the test never opened the gate"
        return encode(self, texts)

    monkeypatch.setattr(HashEmbedder, "encode", wait)
    yield held
    held.opened.set()


@pytest.fixture
def stops(monkeypatch) -> asyncio.Event:
    """Set once the RAG service has been told to stop a run."""
    received = asyncio.Event()
    cancel, index = HttpRag.cancel, HttpRag.index

    def streamed(self, request, accepted=None):
        """In process, `ASGITransport` holds the response back until the run has ended, so Core
        would never learn the run was accepted and never forward the stop."""
        if accepted is not None:
            accepted.set()
        return index(self, request, accepted)

    async def told(self, operation):
        await cancel(self, operation)
        received.set()

    monkeypatch.setattr(HttpRag, "index", streamed)
    monkeypatch.setattr(HttpRag, "cancel", told)
    return received


@asynccontextmanager
async def held_run(client, gate: Gate):
    """A run held at its first file, after its scan was recorded. The body says what happens
    meanwhile; the yielded dict holds the finished job afterwards."""
    gate.close()
    r = await client.post(f"{BASE}/index", json={})
    assert r.status_code == 202, r.text
    done: dict = {"id": r.json()["id"]}
    assert await asyncio.to_thread(gate.reached.wait, 60), "the run never reached the embedder"
    try:
        yield done
    finally:
        gate.opened.set()
    done.update(await wait_job(client, done["id"]))


async def stopped_run(client, gate: Gate, stops: asyncio.Event) -> None:
    """A run cancelled after its scan. The file it was held at is still indexed, so the tests give
    it a changed file whose name sorts first."""
    stops.clear()
    async with held_run(client, gate) as job:
        r = await client.post(f"/api/jobs/{job['id']}/cancel", json={})
        assert r.status_code == 200, r.text
        async with asyncio.timeout(30):
            await stops.wait()
    assert job["state"] == "cancelled", job


async def index(client) -> dict:
    job = await indexed(client, "demo")
    assert job["state"] == "succeeded", job
    return job


def write(path: Path, *sections: str) -> None:
    """A Markdown file of one section for each pair of words: a heading, then the words."""
    path.write_text("".join(f"# {' '.join(s.split()[:2])}\n\n{s}\n\n" for s in sections))


def course(tmp_path: Path) -> Path:
    """`corpus` holding the file the held run stops at."""
    folder = tmp_path / "corpus"
    folder.mkdir()
    write(folder / "00-first.md", HELD)
    return folder


def touch_first(folder: Path) -> None:
    """Give the next run a changed file to be held at. Its cited section stays."""
    with (folder / "00-first.md").open("a") as out:
        out.write("# added later\n\nplain filler line\n")


async def link(client, folder: Path) -> None:
    job = await indexed(client, "demo", path=str(folder))
    assert job["state"] == "succeeded", job


async def search(client, query: str) -> dict:
    r = await client.get(f"{BASE}/search", params={"q": query, "k": 50})
    assert r.status_code == 200, r.text
    return r.json()


def hits_of(found: dict, file: str) -> list[dict]:
    return [h for h in found["hits"] if f"{h['source']}/{h['relative_path']}" == file]


async def call(mcp, tool: str, **arguments):
    return (await mcp.call_tool(tool, {"subject": "demo", **arguments})).structured_content


async def cite(mcp, words: str) -> str:
    """A stored topic made of `words`, so it cites the passages that hold all of them."""
    split = words.split()
    stored = await call(mcp, "submit_tree", tree=await tree_with(mcp, split))
    assert stored["accepted"], stored
    (found,) = [t for t in stored["topics"] if t["title"] == " ".join(split[:3])]
    return found["id"]


async def tree_with(mcp, words: list[str]) -> list[dict]:
    """The stored map as `outline` gives it, plus one topic: a submit replaces the whole tree."""
    stored = (await call(mcp, "outline"))["topics"]
    return [*stored, {"title": " ".join(words[:3]), "summary": " ".join(words[:12])}]


async def pdf_words(client) -> str:
    return " ".join((await search(client, QUERY))["hits"][0]["text"].split()[:12])


async def shown(client, topic: str) -> str:
    """The same topic as the course now at the name shows it, which a round trip replaces."""
    bank = (await client.get(f"{BASE}/test")).json()["bank"]
    return tagged(number(topic), bank)


async def stored(client, mcp, topic: str) -> list[tuple[dict, str | None]]:
    """A topic's passages as the page shows them, each with the handle an agent gets."""
    tree = (await client.get(f"{BASE}/tree")).json()["topics"]
    detail = await call(mcp, "topic", topic_id=await shown(client, topic))
    (node,) = [t for t in tree if t["id"] == number(topic)]
    handles = [s.pop("handle") for s in detail["sources"]]
    assert detail["sources"] == node["sources"]
    assert node["sources"]
    return list(zip(node["sources"], handles, strict=True))


async def assert_evidence(client, mcp, topic, state, *, link: bool, available=True) -> None:
    for source, handle in await stored(client, mcp, topic):
        assert (source["state"], source["available"]) == (state, available), source
        assert source["text"]
        assert (handle is not None, source["uri"] is not None) == (link, link), source


def nodes(outline: dict) -> dict[str, dict]:
    """The outline's files by `<source>/<path>`."""
    found: dict[str, dict] = {}

    def walk(node: dict, prefix: str) -> None:
        name = f"{prefix}{node['name']}"
        if node["kind"] == "file":
            found[name] = node
        for child in node["children"]:
            walk(child, f"{name}/")

    for source in outline["sources"]:
        walk(source, "")
    return found


async def assert_outline(client, mcp, file: str, status: str | None, available=True) -> None:
    """`file` in the tree with `status`, on both hosts; None: left out."""
    for outline in ((await client.get(f"{BASE}/outline")).json(), await call(mcp, "outline")):
        node = nodes(outline).get(file)
        if status is None:
            assert node is None
        else:
            assert node is not None
            assert (node["status"], node["available"]) == (status, available)


async def assert_headings(mcp, file: str, *, listed: bool) -> None:
    """Listed, or named in `not_indexed`: under the file's source and under the file itself."""
    for path in (file.partition("/")[0], file):
        found = await call(mcp, "outline", path=path)
        assert (file in [f["path"] for f in found["headings"]]) is listed, found
        assert (file in found["not_indexed"]) is not listed, found


async def assert_counts(client, mcp, query: str, waiting: int, failed: int) -> None:
    (subject,) = (await client.get("/api/subjects")).json()["subjects"]
    (listed,) = (await mcp.call_tool("list_subjects", {})).structured_content["subjects"]
    for found in (await search(client, query), await call(mcp, "search", query=query), subject):
        assert (found["waiting"], found["failed"]) == (waiting, failed), found
    assert (listed["waiting"], listed["failed"]) == (waiting, failed)


async def get_page(client, file: str) -> httpx.Response:
    return await client.get("/api/page", params={"uri": f"groundly://demo/{file}"})


async def pdf_link(client, file: str) -> int:
    source, _, path = file.partition("/")
    return (await client.get(f"/s/demo/materials/{source}/{path}")).status_code


def lock(path: Path) -> None:
    """Edit, then lock: locking alone changes neither size nor time, so no scan would open it."""
    _insert_blank_first_page(path)
    path.chmod(0)


# One entry for each row of the spec's state table. `state` is the cited topic's, `linked` its
# handle and link, `outline` the file's status, `refusal` the cause of a refused page.
STATES = {
    "indexed": {"state": "current", "linked": True, "outline": "indexed", "pdf": 200},
    "new": {"state": None, "outline": "waiting", "pdf": 200, "waiting": 1, "at": 409}
    | {"refusal": "isn't indexed yet"},
    "changed": {"state": "changed", "outline": "waiting", "pdf": 200, "waiting": 1, "at": 409}
    | {"refusal": "changed since it was indexed"},
    "lost": {"state": "current", "outline": "waiting", "pdf": 200, "waiting": 1, "at": 409}
    | {"refusal": "isn't indexed yet"},
    "failed": {"state": "changed", "outline": "failed", "pdf": 200, "failed": 1, "at": 409}
    | {"refusal": "couldn't be read"},
    "unreadable": {"state": "current", "outline": "failed", "pdf": 404, "failed": 1, "at": 409}
    | {"refusal": "couldn't be read"},
    "skipped": {"state": "changed", "outline": "skipped", "refusal": "isn't read", "at": 409},
    "deleted": {"state": "removed", "available": False, "pdf": 404, "at": 404},
    "ignored": {"state": "removed", "available": False, "pdf": 404, "at": 404},
    "unlisted": {"state": "removed", "available": False, "pdf": 404, "at": 404},
    "unplugged": {"state": "current", "linked": True, "available": False}
    | {"outline": "indexed", "pdf": 404},
}


@pytest.mark.parametrize("case", STATES)
async def test_each_state_reads_as_the_spec_says(core, tmp_path, gate, stops, case):
    expected = STATES[case]
    app, client = core
    folder = course(tmp_path)
    name = "notes.txt" if case == "skipped" else "slides.pdf"
    path, file = folder / name, f"corpus/{name}"
    if case == "skipped":
        path.write_text(f"{KEPT}\n")
    elif case != "new":
        shutil.copy(PDF, path)
    await link(client, folder)
    query = KEPT if case == "skipped" else QUERY
    async with Client(app.state.mcp) as mcp:
        topic = None
        if case != "new":
            topic = await cite(mcp, KEPT if case == "skipped" else await pdf_words(client))
            assert hits_of(await search(client, query), file)

        match case:
            case "new":
                shutil.copy(PDF, path)
                touch_first(folder)
                await stopped_run(client, gate, stops)
            case "changed":
                _insert_blank_first_page(path)
                touch_first(folder)
                await stopped_run(client, gate, stops)
            case "lost":
                for part in (tmp_path / "home/subjects/demo/representations/default").glob(
                    "index.db*"
                ):
                    part.unlink()
                touch_first(folder)
                await stopped_run(client, gate, stops)
            case "failed":
                path.write_bytes(b"%PDF-1.7\nnot a document")
                await index(client)
            case "unreadable":
                lock(path)
                try:
                    await index(client)
                except BaseException:
                    path.chmod(0o600)
                    raise
            case "skipped":
                path.write_bytes(b"binary\x00bytes")
                await index(client)
            case "deleted":
                path.unlink()
                await index(client)
            case "ignored":
                (folder / ".groundly").mkdir()
                (folder / ".groundly/ignore").write_text(f"{name}\n")
                await index(client)
            case "unlisted":
                labs = tmp_path / "labs"
                labs.mkdir()
                write(labs / "l.md", "plain lab line")
                await link(client, labs)
                registry = FileRegistry(tmp_path / "home")
                registry.write_sources(
                    "demo", [s for s in registry.sources("demo") if s.name != "corpus"]
                )
                await index(client)
            case "unplugged":
                folder.rename(tmp_path / "away")
                await index(client)

        try:
            found = await search(client, query)
            searchable = case in ("indexed", "unplugged")
            assert bool(hits_of(found, file)) is searchable
            assert all(h["available"] is (case != "unplugged") for h in hits_of(found, file))
            await assert_counts(
                client, mcp, query, expected.get("waiting", 0), expected.get("failed", 0)
            )

            page = await get_page(client, file)
            assert page.status_code == expected.get("at", 200), page.text
            if searchable:
                assert page.json()["chunks"]
            elif "refusal" in expected:
                assert expected["refusal"] in page.json()["detail"]

            await assert_outline(
                client, mcp, file, expected.get("outline"), available=case != "unplugged"
            )
            if expected["state"] == "removed":
                with pytest.raises(ToolError):
                    await call(mcp, "outline", path=file)
                if case != "unlisted":
                    rest = await call(mcp, "outline", path="corpus")
                    named = [f["path"] for f in rest["headings"]] + rest["not_indexed"]
                    assert file not in named
            else:
                await assert_headings(mcp, file, listed=searchable)

            if topic is not None:
                await assert_evidence(
                    client,
                    mcp,
                    topic,
                    expected["state"],
                    link=expected.get("linked", False),
                    available=expected.get("available", True),
                )
            if "pdf" in expected:
                assert await pdf_link(client, file) == expected["pdf"]
            if case == "unreadable":
                path.chmod(0o600)
                assert await pdf_link(client, file) == 200  # "opens if it can", with no run
        finally:
            if case == "unreadable":
                path.chmod(0o600)


async def assert_no_old_text(client, mcp, *files: str) -> None:
    """Nothing of the changed and new files under `corpus` is read by search, page or heading."""
    for query in (OLD, KEPT):
        for found in (await search(client, query), await call(mcp, "search", query=query)):
            assert OLD not in json.dumps(found["hits"])
            assert not [h for f in files for h in hits_of(found, f)]
    for file in files:
        assert (await get_page(client, file)).status_code == 409
    headings = await call(mcp, "outline", path="corpus")
    assert OLD not in json.dumps(headings["headings"])
    assert set(files) <= set(headings["not_indexed"])


@pytest.mark.parametrize("stop", ["cancelled", "unplugged, cancelled", "unplugged"])
async def test_a_stopped_run_never_serves_old_text(core, tmp_path, gate, stops, stop):
    app, client = core
    folder = course(tmp_path)
    write(folder / "a.md", KEPT, OLD)
    await link(client, folder)
    async with Client(app.state.mcp) as mcp:
        topic = await cite(mcp, KEPT)
        held = await cite(mcp, HELD)
        assert OLD in json.dumps((await search(client, OLD))["hits"])
        assert OLD in json.dumps(await call(mcp, "outline", path="corpus"))

        write(folder / "a.md", KEPT, NEW)
        write(folder / "b.md", "narwhal thimble saffron")
        touch_first(folder)
        files = ("corpus/a.md", "corpus/b.md")
        if stop == "unplugged":
            # The run goes on: what it reaches after the drive left fails, and is tried again.
            async with held_run(client, gate) as job:
                folder.rename(tmp_path / "away")
            assert job["state"] == "succeeded", job
            (tmp_path / "away").rename(folder)
            await assert_no_old_text(client, mcp, *files)
        else:
            await stopped_run(client, gate, stops)
            # Indexed at its present revision, and changed until a completed run finds its text.
            assert (await get_page(client, "corpus/00-first.md")).status_code == 200
            await assert_evidence(client, mcp, held, "changed", link=False)
            if stop == "unplugged, cancelled":
                folder.rename(tmp_path / "away")
                await index(client)
                assert OLD not in json.dumps((await search(client, OLD))["hits"])
                (tmp_path / "away").rename(folder)
            await assert_no_old_text(client, mcp, *files)
            await assert_evidence(client, mcp, topic, "changed", link=False)

        await index(client)  # nothing changed on disk since the stopped run
        found = await search(client, NEW)
        assert NEW in json.dumps(hits_of(found, "corpus/a.md"))
        assert (found["waiting"], found["failed"]) == (0, 0)
        for file in files:
            assert (await get_page(client, file)).status_code == 200
        await assert_evidence(client, mcp, topic, "current", link=True)
        await assert_evidence(client, mcp, held, "current", link=True)


async def test_a_rebuilt_index_counts_its_files_as_waiting(core, tmp_path, gate, stops):
    app, client = core
    folder = course(tmp_path)
    write(folder / "keep.md", KEPT)
    (folder / "zz-broken.pdf").write_bytes(b"%PDF-1.7\nnot a document")
    (folder / "zz-binary.txt").write_bytes(b"binary\x00bytes")
    labs = tmp_path / "labs"
    labs.mkdir()
    write(labs / "l.md", OLD)
    await link(client, folder)
    await link(client, labs)
    async with Client(app.state.mcp) as mcp:
        await assert_counts(client, mcp, KEPT, 0, 1)

        labs.rename(tmp_path / "away")
        for part in (tmp_path / "home/subjects/demo/representations/default").glob("index.db*"):
            part.unlink()
        touch_first(folder)
        await stopped_run(client, gate, stops)
        await assert_counts(client, mcp, KEPT, 2, 1)  # keep.md, and l.md on the unplugged source
        await assert_outline(client, mcp, "corpus/keep.md", "waiting")
        await assert_outline(client, mcp, "labs/l.md", "waiting", available=False)
        assert (await get_page(client, "labs/l.md")).status_code == 409
        await assert_outline(client, mcp, "corpus/zz-broken.pdf", "failed")
        await assert_outline(client, mcp, "corpus/zz-binary.txt", "skipped")

        await index(client)
        await assert_counts(client, mcp, KEPT, 1, 1)  # l.md still can't be reached
        assert hits_of(await search(client, KEPT), "corpus/keep.md")

        (tmp_path / "away").rename(labs)
        await index(client)
        await assert_counts(client, mcp, KEPT, 0, 1)
        assert hits_of(await search(client, OLD), "labs/l.md")


class _Bridge(httpx.BaseTransport):
    """The CLI's synchronous client, on a thread, served by the in-process Core."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client
        self._loop = asyncio.get_running_loop()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        sent = self._client.request(
            request.method, str(request.url), content=request.read(), headers=request.headers
        )
        r = asyncio.run_coroutine_threadsafe(sent, self._loop).result(60)
        return httpx.Response(r.status_code, content=r.content)


async def everything_read(client, mcp, relay, cli: CliClient, uri: str) -> dict[str, str]:
    """What each read of each host returns of the course's text. Only a page or resource read may
    be refused, which reads as ""."""
    found: dict[str, str] = {}

    async def read(name: str, what) -> None:
        try:
            found[name] = json.dumps(await what, default=str)
        except (ToolError, ResourceError, MCPError, GroundlyError):
            if not name.endswith(("page", "resource")):
                raise
            found[name] = ""

    async def http_search():
        return (await search(client, QUERY))["hits"]

    async def http_page():
        r = await client.get("/api/page", params={"uri": uri})
        assert r.status_code in (200, 404, 409), r.text
        return r.json()["chunks"] if r.status_code == 200 else ""

    async def cli_search():
        result = await asyncio.to_thread(cli.search, "demo", QUERY, 50)
        return [h.model_dump() for h in result.hits]

    async def cli_page():
        result = await asyncio.to_thread(cli.page, uri)
        return [c.model_dump() for c in result.chunks]

    async def cli_outline():
        return (await asyncio.to_thread(cli.outline, "demo")).model_dump()["sources"]

    await read("http search", http_search())
    await read("http page", http_page())
    await read("cli search", cli_search())
    await read("cli page", cli_page())
    await read("cli outline", cli_outline())
    for host, agent in (("mcp", mcp), ("relay", relay)):

        async def hits(agent=agent):
            return (await call(agent, "search", query=QUERY, k=50))["hits"]

        async def page(agent=agent):
            return (await agent.call_tool("get_page", {"uri": uri})).structured_content

        async def resource(agent=agent):
            return [c.text for c in await agent.read_resource(uri)]

        async def outline(agent=agent):
            return (await call(agent, "outline"))["sources"]

        async def headings(agent=agent):
            found = await call(agent, "outline", path="corpus")
            return [found["headings"], found["not_indexed"]]

        await read(f"{host} search", hits())
        await read(f"{host} page", page())
        await read(f"{host} resource", resource())
        await read(f"{host} outline", outline())
        await read(f"{host} headings", headings())
    return found


async def test_an_ignored_file_is_gone_everywhere(core, tmp_path, gate, stops):
    app, client = core
    folder = course(tmp_path)
    shutil.copy(PDF, folder / "slides.pdf")
    await link(client, folder)
    uri, saved = f"groundly://demo/{SLIDES}", f"/s/demo/materials/{SLIDES}"
    cli = CliClient(base_url="http://127.0.0.1:8765", transport=_Bridge(client))
    async with (
        Client(app.state.mcp) as mcp,
        Client(build_relay(lambda: FastMCPTransport(app.state.mcp))) as relay,
    ):
        topic = await cite(mcp, await pdf_words(client))
        texts = [s["text"] for s, _ in await stored(client, mcp, topic)]
        assert (await client.get(saved)).status_code == 200
        before = await everything_read(client, mcp, relay, cli, uri)
        for name, text in before.items():
            # The trees carry names, not text: they list the file until it is ignored.
            marker = "slides.pdf" if name.endswith(("outline", "headings")) else "deadlock"
            assert marker in text.lower(), name

        (folder / ".groundly").mkdir()
        (folder / ".groundly/ignore").write_text("slides.pdf\n")
        touch_first(folder)
        write(folder / "z-new.md", KEPT)  # a file still to reach, so the run can stop

        async def assert_gone() -> None:
            assert (await client.get(saved)).status_code == 404
            read = await everything_read(client, mcp, relay, cli, uri)
            leaked = [n for n, t in read.items() if "deadlock" in t.lower() or "slides.pdf" in t]
            assert not leaked, leaked
            passages = await stored(client, mcp, topic)
            assert [s["text"] for s, _ in passages] == texts
            await assert_evidence(client, mcp, topic, "removed", link=False, available=False)

        # The scan alone is enough: the index still holds the passages.
        await stopped_run(client, gate, stops)
        await assert_gone()
        await index(client)  # and they are deleted
        await assert_gone()


async def test_every_refused_page_names_its_cause(core, tmp_path, gate, stops):
    app, client = core
    folder = course(tmp_path)
    write(folder / "a-changed.md", OLD)
    shutil.copy(PDF, folder / "kept.pdf")
    (folder / "z-broken.pdf").write_bytes(b"%PDF-1.7\nnot a document")
    (folder / "z-binary.txt").write_bytes(b"binary\x00bytes")
    await link(client, folder)
    write(folder / "a-changed.md", NEW)
    write(folder / "b-new.md", KEPT)
    touch_first(folder)
    await stopped_run(client, gate, stops)
    causes = {
        "a-changed.md": "changed since it was indexed",
        "b-new.md": "isn't indexed yet",
        "z-broken.pdf": "couldn't be read: ",
        "z-binary.txt": "isn't read: ",
    }
    async with Client(app.state.mcp) as mcp:
        for name, cause in causes.items():
            uri = f"groundly://demo/corpus/{name}"
            told = f"corpus/{name} {cause}"
            r = await client.get("/api/page", params={"uri": uri})
            assert r.status_code == 409 and told in r.json()["detail"], r.text
            with pytest.raises(ToolError) as tool:
                await mcp.call_tool("get_page", {"uri": uri})
            assert str(tool.value) == r.json()["detail"]
            with pytest.raises(MCPError) as resource:
                await mcp.read_resource(uri)
            assert str(resource.value) == r.json()["detail"]

        past = "groundly://demo/corpus/kept.pdf#page=999"
        r = await client.get("/api/page", params={"uri": past})
        assert r.status_code == 200 and r.json()["chunks"] == [], r.text
        assert (await mcp.call_tool("get_page", {"uri": past})).structured_content["result"] == []


async def test_a_cancel_during_the_last_file_still_cleans_up(core, tmp_path, gate, stops):
    app, client = core
    folder = course(tmp_path)
    shutil.copy(PDF, folder / "slides.pdf")
    await link(client, folder)
    async with Client(app.state.mcp) as mcp:
        topic = await cite(mcp, HELD)
        words = await pdf_words(client)
        (folder / ".groundly").mkdir()
        (folder / ".groundly/ignore").write_text("slides.pdf\n")
        touch_first(folder)  # the only file sent, and it keeps the cited section
        stops.clear()
        async with held_run(client, gate) as job:
            r = await client.post(f"/api/jobs/{job['id']}/cancel", json={})
            assert r.status_code == 200, r.text
            async with asyncio.timeout(30):
                await stops.wait()
        assert job["state"] == "succeeded", job
        assert [s["state"] for s, _ in await stored(client, mcp, topic)] == ["current"]
    path = tmp_path / "home/subjects/demo/representations/default/index.db"
    with closing(sqlite3.connect(path)) as db:
        held = " ".join(text for (text,) in db.execute("SELECT text FROM chunks"))
    assert words not in " ".join(held.split())
