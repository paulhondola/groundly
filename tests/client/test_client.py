import errno
import json
import os
from pathlib import Path

import httpx
import pytest
from groundly_client import SEARCH_TIMEOUT, Client, GroundlyError, NotRunning
from groundly_contracts.api import RestoreChoice
from groundly_contracts.runtime import NOT_RUNNING


def test_no_start_json_means_not_running(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    with pytest.raises(NotRunning, match=NOT_RUNNING.replace("`", ".")):
        Client().status()


def test_a_slow_server_is_named_slow_not_missing():
    def timeout(request):
        raise httpx.ReadTimeout("slow", request=request)

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(timeout))
    with pytest.raises(GroundlyError, match="did not answer within 60 s") as info:
        client.status()
    assert not isinstance(info.value, NotRunning)


def test_search_uses_search_timeout_and_reports_timeout_as_slow_not_missing():
    seen_timeouts: list[dict] = []

    def timeout(request):
        seen_timeouts.append(request.extensions["timeout"])
        raise httpx.ReadTimeout("slow", request=request)

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(timeout))
    with pytest.raises(GroundlyError, match=f"did not answer within {SEARCH_TIMEOUT} s") as info:
        client.search("demo", "q")
    assert not isinstance(info.value, NotRunning)
    assert seen_timeouts == [
        {
            "connect": SEARCH_TIMEOUT,
            "pool": SEARCH_TIMEOUT,
            "read": SEARCH_TIMEOUT,
            "write": SEARCH_TIMEOUT,
        }
    ]


JOB = {
    "id": 3,
    "kind": "index",
    "subject": "os",
    "sources": ["labs"],
    "state": "queued",
    "created_at": "t",
    "started_at": None,
    "finished_at": None,
    "retry_of": None,
    "error": None,
    "reason": None,
}


def test_index_sends_the_resolved_folder_and_name_and_takes_202_as_success(tmp_path):
    sent = []

    def answer(request):
        sent.append(json.loads(request.content))
        return httpx.Response(202, json={**JOB, "linked": "labs"})

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    (tmp_path / "corpus").mkdir()
    job = client.index("os", tmp_path / "corpus" / ".." / "corpus", name="labs")
    assert (job.id, job.state, job.linked) == (3, "queued", "labs")
    client.index("os")
    client.index("os", tmp_path / "corpus", copy=True)
    client.index("os", index="by-line")
    folder = str((tmp_path / "corpus").resolve())
    assert sent == [
        {"path": folder, "name": "labs", "copy": False, "index": None},
        {"path": None, "name": None, "copy": False, "index": None},
        {"path": folder, "name": None, "copy": True, "index": None},
        {"path": None, "name": None, "copy": False, "index": "by-line"},
    ]


def test_job_calls_use_their_routes():
    sent = []
    replies = {
        "/api/jobs": {"jobs": [JOB]},
        "/api/jobs/3": {**JOB, "items": []},
        "/api/jobs/3/cancel": {**JOB, "state": "cancelled"},
        "/api/jobs/3/retry": {**JOB, "id": 4, "retry_of": 3},
    }

    def answer(request):
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.path, body))
        return httpx.Response(200, json=replies[request.url.path])

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    assert [j.id for j in client.jobs().jobs] == [3]
    assert client.job(3).items == []
    assert client.cancel_job(3).state == "cancelled"
    assert client.retry_job(3).retry_of == 3
    assert sent == [
        ("GET", "/api/jobs", None),
        ("GET", "/api/jobs/3", None),
        ("POST", "/api/jobs/3/cancel", {}),
        ("POST", "/api/jobs/3/retry", {}),
    ]


def test_a_run_job_round_trips():
    run = {"flow": "write", "topic_id": 3, "agent": "claude", "isolation": "held"}
    run |= {"model": "opus", "model_label": "Opus", "effort": "high"}
    run["gate_writes"] = {"maps": 0, "questions": 8, "rejected": 2, "reviews": 0}
    listed = {**JOB, "kind": "run", "run": run}
    detail = {**listed, "items": []}
    detail["run"] = {**run, "steps": [{"tool": "topic", "state": "started"}], "summary": "Done."}

    def answer(request):
        body = {"jobs": [listed]} if request.url.path == "/api/jobs" else detail
        return httpx.Response(200, json=body)

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    [job] = client.jobs().jobs
    assert job.run is not None and job.run.model_dump() == run
    found = client.job(3)
    assert found.run is not None and found.run.model_dump() == detail["run"]


def test_subject_calls_use_their_routes():
    sent = []
    info = {"name": "os", "title": "OS", "materials": 0, "sources": []}
    info |= {"indexed": False, "mapped": False, "created_at": "t", "waiting": 0, "failed": 0}
    replies = {
        "/api/subjects": {"subjects": [info], "broken": []},
        "/api/subjects/os/title": info,
        "/api/subjects/os/remove": {"subject": "os"},
        "/api/subjects/os/outline": {"subject": "os", "title": "OS", "sources": []},
        "/api/subjects/os/indexes": {"items": []},
    }

    def answer(request):
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.path, body))
        return httpx.Response(200, json=replies[request.url.path])

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    assert client.subjects().subjects[0].title == "OS"
    assert client.title("os", "OS").name == "os"
    assert client.remove("os").subject == "os"
    assert client.outline("os").subject == "os"
    assert client.indexes("os").items == []
    assert sent == [
        ("GET", "/api/subjects", None),
        ("POST", "/api/subjects/os/title", {"title": "OS"}),
        ("POST", "/api/subjects/os/remove", {}),
        ("GET", "/api/subjects/os/outline", None),
        ("GET", "/api/subjects/os/indexes", None),
    ]


@pytest.mark.parametrize(("title", "cause"), [("  ", "empty"), ("x" * 201, "over 200")])
def test_a_title_the_server_would_refuse_is_named_before_sending(title, cause):
    def answer(request):
        raise AssertionError("nothing is sent")

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    with pytest.raises(GroundlyError, match=f"the title is {cause}"):
        client.title("os", title)


def test_page_calls_the_page_route_with_uri_query():
    sent = []
    uri = "groundly://demo/corpus/Lectures/01%20intro.pdf#page=2"
    chunk = {
        "uri": uri,
        "handle": "c" * 16,
        "page": 2,
        "heading_path": "1.1",
        "text": "round robin",
        "available": True,
    }

    def answer(request):
        sent.append((request.method, request.url.path, dict(request.url.params)))
        return httpx.Response(200, json={"uri": uri, "chunks": [chunk]})

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    res = client.page(uri)
    assert res.uri == uri and len(res.chunks) == 1 and res.chunks[0].text == "round robin"
    assert sent == [("GET", "/api/page", {"uri": uri})]


def test_search_sends_explain_only_when_requested():
    sent = []

    def answer(request):
        sent.append((request.method, request.url.path, dict(request.url.params)))
        explain = (
            [
                {
                    "channels": {"dense": 1},
                    "fused_score": 0.016,
                    "fused_rank": 1,
                    "other_methods": {},
                    "rerank_score": None,
                }
            ]
            if request.url.params.get("explain") == "true"
            else None
        )
        settings = {
            "profile": "rrf",
            "channels": ["dense", "sparse", "bm25"],
            "depth": 50,
            "fusion": "rrf",
            "rerank_pool": 12,
        }
        found = {"subject": "demo", "query": "q", "hits": [], "waiting": 0, "failed": 0}
        found["settings"] = settings
        return httpx.Response(200, json=found | {"explain": explain})

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    plain = client.search("demo", "q")
    assert plain.explain is None
    explained = client.search("demo", "q", k=3, explain=True)
    assert explained.explain is not None and explained.explain[0].fused_rank == 1
    no_rerank = client.search("demo", "q", k=4, rerank=False)
    assert no_rerank.explain is None
    client.search("demo", "q", profile="x")
    client.search("demo", "q", profile="")
    assert sent == [
        ("GET", "/api/subjects/demo/search", {"q": "q", "k": "8"}),
        ("GET", "/api/subjects/demo/search", {"q": "q", "k": "3", "explain": "true"}),
        ("GET", "/api/subjects/demo/search", {"q": "q", "k": "4", "rerank": "false"}),
        ("GET", "/api/subjects/demo/search", {"q": "q", "k": "8", "profile": "x"}),
        ("GET", "/api/subjects/demo/search", {"q": "q", "k": "8", "profile": ""}),
    ]


def test_unload_models_calls_its_route():
    sent = []

    def answer(request):
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.path, body))
        return httpx.Response(200, json={"stopped": True})

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    assert client.unload_models().stopped is True
    assert sent == [("POST", "/api/models/unload", {})]


def test_model_admin_calls_use_their_routes_and_install_has_no_timeout():
    sent = []
    sample = {"models": [], "disk": 0}
    replies = {
        "/api/models": sample,
        "/api/models/install": sample,
        "/api/models/uninstall": {"freed": 123},
    }

    def answer(request):
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.path, body, request.extensions["timeout"]))
        return httpx.Response(200, json=replies[request.url.path])

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    assert client.models().disk == 0
    assert client.install_models().disk == 0
    assert client.uninstall_models().freed == 123
    assert sent[0][:3] == ("GET", "/api/models", None)
    assert sent[1] == (
        "POST",
        "/api/models/install",
        {},
        {"connect": None, "pool": None, "read": None, "write": None},
    )
    assert sent[2][:3] == ("POST", "/api/models/uninstall", {})

    assert client.install_models("mineru").disk == 0
    assert sent[3] == ("POST", "/api/models/install", {"name": "mineru"}, sent[1][3])


def test_status_parses_full_shape():
    payload = {
        "version": "2.0.0",
        "core": {"memory_mb": 124},
        "rag": {
            "state": "running",
            "cause": None,
            "memory_mb": 1180,
            "children_mb": 812,
            "models": ["bge-m3"],
        },
        "jobs": {"running": 1, "queued": 2},
        "bridge": {"state": "stopped", "cause": None, "memory_mb": None, "children_mb": None},
        "sandbox": {"state": "stopped", "cause": None, "memory_mb": None, "children_mb": None},
    }
    client = Client(
        "http://127.0.0.1:1",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, json=payload)),
    )
    status = client.status()
    assert status.version == "2.0.0"
    assert status.core.memory_mb == 124
    assert status.rag.state == "running"
    assert status.rag.memory_mb == 1180
    assert status.rag.children_mb == 812
    assert status.rag.models == ["bge-m3"]
    assert (status.jobs.running, status.jobs.queued) == (1, 2)


def test_cache_and_clear_cache_use_their_routes():
    sent = []
    replies = {
        "/api/cache": {"items": [{"subject": "apd", "entries": 3, "bytes": 1024}]},
        "/api/cache/clear": {
            "cleared": [{"subject": "apd", "entries": 3, "bytes": 1024}],
            "failures": {},
        },
    }

    def answer(request):
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.path, dict(request.url.params), body))
        return httpx.Response(200, json=replies[request.url.path])

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    listing = client.cache()
    assert len(listing.items) == 1 and listing.items[0].subject == "apd"
    one = client.cache("apd")
    assert one.items[0].entries == 3
    cleared_one = client.clear_cache(subject="apd")
    assert cleared_one.cleared[0].bytes == 1024
    cleared_all = client.clear_cache(all_subjects=True)
    assert cleared_all.failures == {}

    with pytest.raises(GroundlyError):
        client.clear_cache()
    with pytest.raises(GroundlyError):
        client.clear_cache(subject="apd", all_subjects=True)

    no_send_client = Client(
        "http://127.0.0.1:1",
        transport=httpx.MockTransport(lambda _req: (_ for _ in ()).throw(AssertionError("sent"))),
    )
    with pytest.raises(GroundlyError):
        no_send_client.clear_cache()
    with pytest.raises(GroundlyError):
        no_send_client.clear_cache(subject="apd", all_subjects=True)

    assert sent == [
        ("GET", "/api/cache", {}, None),
        ("GET", "/api/cache", {"subject": "apd"}, None),
        ("POST", "/api/cache/clear", {}, {"subject": "apd", "all_subjects": False}),
        ("POST", "/api/cache/clear", {}, {"subject": None, "all_subjects": True}),
    ]


def test_the_tree_is_read_from_the_subject():
    paths = []

    def reply(request):
        paths.append((request.method, request.url.path))
        return httpx.Response(200, json={"subject": "os", "topics": []})

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(reply))
    assert client.tree("os").topics == []
    assert paths == [("GET", "/api/subjects/os/tree")]


def _bundles(status=200, chunks=(b"PK", b"bundle"), seen=None):
    def handle(request):
        if seen is not None:
            seen.append(request)
        if status != 200:
            return httpx.Response(status, json={"detail": "apd is busy"})
        return httpx.Response(200, content=iter(chunks))

    return Client("http://127.0.0.1:1", transport=httpx.MockTransport(handle))


def test_export_writes_under_a_temporary_name_then_renames(tmp_path):
    target = tmp_path / "apd.groundly"
    during: list[list[str]] = []
    seen: list[httpx.Request] = []

    def chunks():
        yield b"PK"
        during.append([p.name for p in tmp_path.iterdir()])
        yield b"bundle"

    _bundles(chunks=chunks(), seen=seen).export("apd", target, "index,map")
    assert target.read_bytes() == b"PKbundle"
    [[temporary]] = during
    assert temporary != target.name and [p.name for p in tmp_path.iterdir()] == [target.name]
    assert seen[0].url.path == "/api/subjects/apd/export"
    assert seen[0].url.params["parts"] == "index,map"
    assert seen[0].extensions["timeout"]["read"] is None


def test_a_refused_export_leaves_no_file(tmp_path):
    with pytest.raises(GroundlyError, match="apd is busy"):
        _bundles(status=409).export("apd", tmp_path / "apd.groundly")
    assert list(tmp_path.iterdir()) == []


def test_a_cut_off_export_leaves_the_old_file_and_is_not_named_a_missing_server(tmp_path):
    target = tmp_path / "apd.groundly"
    target.write_bytes(b"old")

    def chunks():
        yield b"PK"
        raise httpx.ReadError("cut")

    with pytest.raises(GroundlyError, match="cut off"):
        _bundles(chunks=chunks()).export("apd", target)
    assert [p.read_bytes() for p in tmp_path.iterdir()] == [b"old"]


def test_an_export_to_a_folder_that_is_not_there_is_named(tmp_path):
    with pytest.raises(GroundlyError, match="could not write"):
        _bundles().export("apd", tmp_path / "gone/apd.groundly")


def _meanwhile(put):
    """A client whose response has `put` change the folder halfway through."""

    def chunks():
        yield b"PK"
        put()
        yield b"bundle"

    return _bundles(chunks=chunks())


@pytest.mark.parametrize("appears", ["file", "folder", "broken link"])
def test_an_export_leaves_alone_what_appeared_meanwhile(tmp_path, appears):
    target = tmp_path / "apd.groundly"

    def put():
        if appears == "file":
            target.write_bytes(b"theirs")
        elif appears == "folder":
            target.mkdir()
            (target / "theirs").write_bytes(b"theirs")
        else:
            target.symlink_to("elsewhere")

    with pytest.raises(GroundlyError) as refused:
        _meanwhile(put).export("apd", target)
    assert str(refused.value) == (
        f"{target} appeared while the bundle was written, and was left alone — "
        "export again, or choose another place with --to"
    )
    assert [p.name for p in tmp_path.iterdir()] == [target.name]
    if appears == "file":
        assert target.read_bytes() == b"theirs"
    elif appears == "folder":
        assert [p.read_bytes() for p in target.iterdir()] == [b"theirs"]
    else:
        assert os.readlink(target) == "elsewhere" and not (tmp_path / "elsewhere").exists()


def test_a_yes_covers_a_file_that_appeared_meanwhile(tmp_path):
    target = tmp_path / "apd.groundly"
    _meanwhile(lambda: target.write_bytes(b"theirs")).export("apd", target, replace=True)
    assert [p.read_bytes() for p in tmp_path.iterdir()] == [b"PKbundle"]


@pytest.mark.skipif(os.name == "nt", reason="Windows takes no name before the last move")
def test_an_export_whose_last_move_fails_deletes_only_its_own_file(tmp_path, monkeypatch):
    target = tmp_path / "apd.groundly"

    def fail(source, destination):
        target.write_bytes(b"theirs")
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(GroundlyError, match="could not write"):
        _bundles().export("apd", target)
    assert [p.read_bytes() for p in tmp_path.iterdir()] == [b"theirs"]


@pytest.mark.parametrize("sized", [True, False])
def test_export_tells_how_much_has_arrived_when_the_whole_is_known(tmp_path, sized):
    chunks, seen = [b"abc", b"de"], []
    headers = {"content-length": "5"} if sized else {}
    client = Client(
        "http://127.0.0.1:1",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, headers=headers, content=iter(chunks))
        ),
    )
    target = tmp_path / "apd.groundly"
    client.export("apd", target, on_progress=lambda *step: seen.append(step))
    assert target.read_bytes() == b"abcde"
    assert seen == ([(3, 5), (5, 5)] if sized else [])


def test_export_info_asks_for_the_parts_without_a_timeout():
    seen: list[httpx.Request] = []

    def handle(request):
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "file_name": "apd.groundly",
                "subject": "apd",
                "parts": [],
                "sentence": "s",
                "waiting": 0,
                "failed": 0,
            },
        )

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(handle))
    assert client.export_info("apd", "materials").sentence == "s"
    assert seen[0].url.path == "/api/subjects/apd/export/info"
    assert seen[0].url.params["parts"] == "materials"
    assert seen[0].extensions["timeout"]["read"] is None


def test_the_import_calls_send_the_path_and_the_choices(tmp_path, monkeypatch):
    sent = []
    info = {
        "subject": "apd",
        "title": None,
        "target": "apd2",
        "parts": ["materials"],
        "files": 1,
        "passages": 0,
        "topics": 0,
        "questions": 0,
        "written_at": "t",
        "groundly_version": "2.0.0",
        "exists": False,
        "existing_questions": 0,
    }

    def answer(request):
        sent.append((request.url.path, json.loads(request.content)))
        if request.url.path.endswith("info"):
            return httpx.Response(200, json=info)
        return httpx.Response(202, json={**JOB, "kind": "import", "linked": None})

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    monkeypatch.chdir(tmp_path)
    assert client.import_info(Path("a.groundly"), "apd2").target == "apd2"
    assert client.import_bundle(Path("a.groundly"), replace=True).kind == "import"
    path = str(tmp_path.resolve() / "a.groundly")
    assert sent == [
        ("/api/import/info", {"path": path, "name": "apd2"}),
        ("/api/import", {"path": path, "name": None, "replace": True}),
    ]


@pytest.mark.parametrize(("index", "seconds"), [("fixed", 180), (None, 60)])
def test_naming_an_index_waits_long_enough_for_the_rag_service_to_start(index, seconds):
    seen: list[dict] = []

    def timeout(request):
        seen.append(request.extensions["timeout"])
        raise httpx.ReadTimeout("slow", request=request)

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(timeout))
    with pytest.raises(GroundlyError, match=f"did not answer within {seconds} s"):
        client.index("demo", index=index)
    assert [t["read"] for t in seen] == [seconds]


def test_index_use_and_delete_use_their_routes_and_timeouts():
    sent = []
    info = {
        "name": "fixed",
        "title": "Fixed-size",
        "active": True,
        "searchable": 2,
        "waiting": 1,
        "failed": 0,
    }
    replies = {
        "/api/subjects/os/indexes/fixed/use": info,
        "/api/subjects/os/indexes/default/delete": {"items": [info]},
    }

    def answer(request):
        body = json.loads(request.content) if request.content else None
        sent.append((request.method, request.url.path, body, request.extensions["timeout"]))
        return httpx.Response(200, json=replies[request.url.path])

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    used = client.use_index("os", "fixed")
    assert (used.name, used.active, used.waiting) == ("fixed", True, 1)
    left = client.delete_index("os", "default")
    assert [i.name for i in left.items] == ["fixed"]
    assert sent == [
        (
            "POST",
            "/api/subjects/os/indexes/fixed/use",
            {},
            {"connect": None, "pool": None, "read": None, "write": None},
        ),
        (
            "POST",
            "/api/subjects/os/indexes/default/delete",
            {},
            {"connect": 180, "pool": 180, "read": 180, "write": 180},
        ),
    ]


def test_backup_and_restore_use_their_routes_and_wait_for_many_courses(tmp_path):
    sent = []
    replies = {
        "/api/backup": {"courses": [], "left": ["old"]},
        "/api/restore/info": {"courses": []},
        "/api/restore": {"courses": [{"subject": "os", "job": None, "cause": "no"}]},
        "/api/jobs": {"jobs": []},
    }

    def answer(request):
        body = json.loads(request.content) if request.content else None
        timeout = request.extensions["timeout"]["read"]
        sent.append((request.url.path, body, str(request.url.query, "ascii"), timeout))
        status = 202 if request.url.path == "/api/restore" else 200
        return httpx.Response(status, json=replies[request.url.path])

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    chosen = RestoreChoice(subject="os", digest="d", replace=True)
    folder = str(tmp_path.resolve() / "drive")
    assert client.back_up(tmp_path / "drive", {"os": "d"}).left == ["old"]
    assert client.restore_info(tmp_path / "drive").courses == []
    assert client.restore(tmp_path / "drive", [chosen]).courses[0].cause == "no"
    client.jobs()
    client.jobs(backups=True)
    assert sent == [
        ("/api/backup", {"folder": folder, "confirmed": {"os": "d"}}, "", None),
        ("/api/restore/info", {"folder": folder}, "", None),
        ("/api/restore", {"folder": folder, "courses": [chosen.model_dump()]}, "", None),
        ("/api/jobs", None, "", 60),
        ("/api/jobs", None, "backups=true", 60),
    ]
    with pytest.raises(GroundlyError, match="each once"):
        client.restore(tmp_path, [chosen, chosen])


@pytest.mark.parametrize(
    ("headers", "counts"),
    [({"x-groundly-marked": "2", "x-groundly-unread": "3"}, (2, 3)), ({}, (0, 0))],
)
def test_export_returns_both_counts(tmp_path, headers, counts):
    client = Client(
        "http://127.0.0.1:1",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, headers=headers, content=b"PK")
        ),
    )
    done = client.export("apd", tmp_path / "apd.groundly")
    assert (done.marked, done.unread) == counts
