import json

import httpx
import pytest
from groundly_client import SEARCH_TIMEOUT, Client, GroundlyError, NotRunning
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
    assert sent == [
        {"path": str((tmp_path / "corpus").resolve()), "name": "labs"},
        {"path": None, "name": None},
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
    info |= {"indexed": False, "mapped": False}
    replies = {
        "/api/subjects": {"subjects": [info], "broken": []},
        "/api/subjects/os/title": info,
        "/api/subjects/os/remove": {"subject": "os"},
        "/api/subjects/os/outline": {"subject": "os", "title": "OS", "sources": []},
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
    assert sent == [
        ("GET", "/api/subjects", None),
        ("POST", "/api/subjects/os/title", {"title": "OS"}),
        ("POST", "/api/subjects/os/remove", {}),
        ("GET", "/api/subjects/os/outline", None),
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
        "stale": False,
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
                    "rerank_score": None,
                }
            ]
            if request.url.params.get("explain") == "true"
            else None
        )
        return httpx.Response(
            200, json={"subject": "demo", "query": "q", "hits": [], "explain": explain}
        )

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    plain = client.search("demo", "q")
    assert plain.explain is None
    explained = client.search("demo", "q", k=3, explain=True)
    assert explained.explain is not None and explained.explain[0].fused_rank == 1
    no_rerank = client.search("demo", "q", k=4, rerank=False)
    assert no_rerank.explain is None
    assert sent == [
        ("GET", "/api/subjects/demo/search", {"q": "q", "k": "8"}),
        ("GET", "/api/subjects/demo/search", {"q": "q", "k": "3", "explain": "true"}),
        ("GET", "/api/subjects/demo/search", {"q": "q", "k": "4", "rerank": "false"}),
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
