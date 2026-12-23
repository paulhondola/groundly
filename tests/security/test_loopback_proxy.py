"""Private loopback traffic (Core ↔ RAG, the CLI's client, the stdio relay) never goes through a
proxy named by the environment: it would see the worker token, local paths and queries."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from groundly_client import Client
from groundly_mcp.__main__ import loopback_client
from groundly_server.infra.supervisor import worker_client

STATUS = (
    b'{"version": "test", "core": {"memory_mb": 100}, '
    b'"rag": {"state": "running", "cause": null, "memory_mb": 200, "children_mb": null, "models": []}, '
    b'"jobs": {"running": 0, "queued": 0}, '
    b'"bridge": {"state": "stopped", "cause": null, "memory_mb": null, "children_mb": null}, '
    b'"sandbox": {"state": "stopped", "cause": null, "memory_mb": null, "children_mb": null}}'
)


class _Ok(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(STATUS)))
        self.end_headers()
        self.wfile.write(STATUS)

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def server(monkeypatch):
    # A proxy that does not exist: any client that consults it fails to connect.
    for var in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(var, "http://127.0.0.1:9")
    for var in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(var, raising=False)
    httpd = HTTPServer(("127.0.0.1", 0), _Ok)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()


async def test_core_reaches_the_rag_service_directly(server):
    async with worker_client(server, "token") as client:
        assert (await client.get("/health")).status_code == 200


def test_the_cli_client_reaches_core_directly(server):
    assert Client(f"http://127.0.0.1:{server}").status().rag.state == "running"


async def test_the_relay_reaches_core_directly(server):
    # called exactly as fastmcp's StreamableHttpTransport calls its client factory
    async with loopback_client(
        headers={}, auth=None, follow_redirects=True, timeout=None
    ) as client:
        assert (await client.get(f"http://127.0.0.1:{server}/")).status_code == 200
