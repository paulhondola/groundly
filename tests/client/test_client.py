import json

import httpx
import pytest
from groundly_client import Client, GroundlyError, NotRunning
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


def test_index_sends_the_resolved_folder_and_name(tmp_path):
    sent = []

    def answer(request):
        sent.append(json.loads(request.content))
        body = {"subject": "os", "linked": None, "files": [], "unavailable_sources": []}
        return httpx.Response(200, json=body)

    client = Client("http://127.0.0.1:1", transport=httpx.MockTransport(answer))
    (tmp_path / "corpus").mkdir()
    client.index("os", tmp_path / "corpus" / ".." / "corpus", name="labs")
    client.index("os")
    assert sent == [
        {"path": str((tmp_path / "corpus").resolve()), "name": "labs"},
        {"path": None, "name": None},
    ]


def test_subject_calls_use_their_routes():
    sent = []
    info = {"name": "os", "title": "OS", "materials": 0, "sources": []}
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
