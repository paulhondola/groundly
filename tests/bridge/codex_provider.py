"""A stand-in, on loopback, for every address Codex is given: the model provider, the account
check and the sign-in server. It records all that reaches it."""

import asyncio
import base64
import itertools
import json
import ssl
import subprocess
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Self

from groundly_bridge.codex import SETTINGS

_USAGE = {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
# Under the 30 s that the question test gives a run, so that a missing title is told as such.
_TITLE_SECONDS = 15


def message(text: str = "Done.") -> dict:
    content = [{"type": "output_text", "text": text}]
    return {"type": "message", "role": "assistant", "content": content}


def is_title(body: dict) -> bool:
    """A request of Codex's title thread, which runs beside the run's own."""
    return "title" in json.dumps(body.get("text"))


def ex(js: str) -> dict:
    """A call that runs JavaScript in Codex's runner."""
    return {"type": "custom_tool_call", "namespace": "functions", "name": "exec", "input": js}


# Codex can ask the model before Groundly's tools have registered, and the runner sees those of the
# moment its script started.
_LOOK = ex(
    "await new Promise(r => setTimeout(r, 200));"
    "text('listed:' + ALL_TOOLS.some(t => t.name.startsWith('mcp__groundly__')))"
)


def _jwt(seconds: float) -> str:
    claims = {
        "exp": int(time.time() + seconds),
        "email": "student@example.com",
        "https://api.openai.com/auth": {
            "chatgpt_account_id": "acc",
            "chatgpt_plan_type": "free",
            "chatgpt_user_id": "u",
        },
    }
    parts = ({"alg": "none", "typ": "JWT"}, claims)
    coded = (base64.urlsafe_b64encode(json.dumps(p).encode()).rstrip(b"=").decode() for p in parts)
    return ".".join((*coded, "c2ln"))


class Provider:
    def __init__(self, *, tls: ssl.SSLContext | None = None) -> None:
        self.tls = tls
        # (listener, method, path, JSON body or None), in order
        self.requests: list[tuple[str, str, str, Any]] = []
        self._titled = threading.Event()
        self.items = [message()]
        self.status: tuple[int, dict] | None = None  # refuses every model request
        self.renewal = "ok"
        self.used = 42  # the share of the 30-day limit, in percent
        self.resets_at = (int(time.time()) // 60 + 5 * 24 * 60) * 60
        self.await_tools = False  # hold `items` back until Codex lists Groundly's tools
        # Hold the closing message back until the title is asked for: a run that ends first
        # takes Codex with it, and the title is never asked.
        self.await_title = False
        self.untitled = False  # a closing message waited in vain
        self.url = ""
        self.port = self.tls_port = 0
        self._ids = itertools.count(1)
        self._lock = threading.Lock()
        self._servers: list[ThreadingHTTPServer] = []

    @property
    def items(self) -> list[dict]:
        """What the model answers, one per request; the last one repeats."""
        return self._items

    @items.setter
    def items(self, items: list[dict]) -> None:
        self._items, self._asked = items, 0
        self._titled.clear()

    async def __aenter__(self) -> Self:
        self.port = self._listen("plain")
        self.url = f"http://127.0.0.1:{self.port}"
        if self.tls:
            self.tls_port = self._listen("tls")
        return self

    async def __aexit__(self, *error: object) -> None:
        for server in self._servers:
            await asyncio.to_thread(server.shutdown)
            server.server_close()

    def _listen(self, listener: str) -> int:
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                provider._serve(self, listener)

            do_POST = do_GET

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        if listener == "tls":
            assert self.tls
            server.socket = self.tls.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self._servers.append(server)
        return server.server_address[1]

    def paths(self) -> list[str]:
        return [path for _, _, path, _ in self.requests]

    def model_requests(self) -> list[dict]:
        # A GET of the same path is Codex trying a WebSocket first; it falls back to HTTPS.
        asked = (r for r in self.requests if r[1] == "POST" and r[2].endswith("/responses"))
        return [body for _, _, _, body in asked]

    def _serve(self, handler: BaseHTTPRequestHandler, listener: str) -> None:
        raw = handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
        path = handler.path.split("?")[0]
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            # A form, as a token request may be. A model request must be readable, or the tests
            # that look for something in it would pass without looking.
            body = raw.decode("utf-8", "replace")
        self.requests.append((listener, handler.command, path, body))
        if path == "/v1/responses" and handler.command == "POST" and isinstance(body, dict):
            self._respond(handler, body)
        elif path.endswith("accounts/check"):
            account = {
                "account_id": "acc",
                "plan_type": "free",
                "structure": "personal",
                "is_deactivated": False,
                "account_routing_override": "us",
                "workspace_backend_origin": "https://127.0.0.1:9",
            }
            accounts = {"acc": {"account": account}}
            _json(handler, 200, {"accounts": accounts, "account_ordering": ["acc"]})
        elif path.endswith("/wham/usage"):
            _json(handler, 200, self._limit())
        elif path == "/oauth/token" and self.renewal == "ok":
            tokens = {"id_token": _jwt(3600), "access_token": _jwt(3600)}
            _json(handler, 200, tokens | {"refresh_token": "NEW-REFRESH"})
        elif path == "/oauth/token":
            _json(handler, 401, {"error": {"code": "refresh_token_expired"}})
        else:
            _json(handler, 404, {"error": "not here"})

    def _limit(self) -> dict:
        """Codex's usage report: one 30-day window, and credits."""
        window = {
            "used_percent": self.used,
            "limit_window_seconds": 30 * 24 * 3600,
            "reset_after_seconds": self.resets_at - int(time.time()),
            "reset_at": self.resets_at,
        }
        reached = self.used >= 100
        return {
            "plan_type": "free",
            "rate_limit": {
                "allowed": not reached,
                "limit_reached": reached,
                "primary_window": window,
                "secondary_window": None,
            },
            "credits": {"has_credits": True, "unlimited": False, "balance": "12.5"},
        }

    def _respond(self, handler: BaseHTTPRequestHandler, body: dict) -> None:
        if self.status:
            _json(handler, *self.status)
            return
        if is_title(body):
            self._titled.set()
            item = message(json.dumps({"title": "A b c"}))
        elif self.await_tools and "listed:true" not in json.dumps(body["input"]):
            item = _LOOK
        else:
            with self._lock:
                item = self.items[min(self._asked, len(self.items) - 1)]
                self._asked += 1
            if self.await_title and item["type"] == "message":
                self.untitled = not self._titled.wait(_TITLE_SECONDS)
        number = next(self._ids)
        item = item | {"id": f"item{number}"}
        if item["type"] != "message":
            item["call_id"] = f"call{number}"
        events = [
            {"type": "response.created", "response": {"id": f"r{number}"}},
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {"type": "response.completed", "response": {"id": f"r{number}", "usage": _USAGE}},
        ]
        sent = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
        _send(handler, 200, "text/event-stream", sent.encode())

    def settings(self, folder: Path, origin: str | None = None) -> Path:
        """The shipped settings, with the addresses of this stand-in, or of the `origin` that
        leads to it."""
        origin = origin or self.url
        text = SETTINGS.read_text()
        addresses = (
            f'chatgpt_base_url = "{origin}/backend-api"\nopenai_base_url = "{origin}/v1"\n\n'
        )
        first = text.index("\n[") + 1
        text = text[:first] + addresses + text[first:]
        # Compressed requests could not be read here.
        text = text.replace("[features]\n", "[features]\nenable_request_compression = false\n")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "codex.toml").write_text(text)
        return folder / "codex.toml"

    def sign_in(self, path: Path, seconds: float) -> None:
        """An invented sign-in that expires in `seconds`."""
        tokens = {
            "id_token": _jwt(seconds),
            "access_token": _jwt(seconds),
            "refresh_token": "OLD-REFRESH",
            "account_id": "acc",
        }
        data = {
            "auth_mode": "chatgpt",
            "OPENAI_API_KEY": None,
            "tokens": tokens,
            "last_refresh": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        path.chmod(0o600)


def certificate(folder: Path, host: str) -> tuple[Path, ssl.SSLContext]:
    """A test CA's certificate, and a server's context with a certificate for `host` that it
    signed. A CA certificate used as the server's own is refused by Rust's TLS."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "leaf.ext").write_text(f"basicConstraints=CA:FALSE\nsubjectAltName=DNS:{host}\n")
    new = "req -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes"
    signed = "x509 -req -days 2 -in leaf.csr -CA ca.pem -CAkey ca.key -CAcreateserial"
    for command in (
        f"{new} -x509 -days 2 -subj /CN=groundly-test-ca -keyout ca.key -out ca.pem",
        f"{new} -subj /CN={host} -keyout leaf.key -out leaf.csr",
        f"{signed} -extfile leaf.ext -out leaf.pem",
    ):
        subprocess.run(["openssl", *command.split()], cwd=folder, check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(folder / "leaf.pem", folder / "leaf.key")
    return folder / "ca.pem", context


def _send(handler: BaseHTTPRequestHandler, status: int, kind: str, body: bytes) -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", kind)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _json(handler: BaseHTTPRequestHandler, status: int, body: dict) -> None:
    _send(handler, status, "application/json", json.dumps(body).encode())
