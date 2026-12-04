"""A small JSON-RPC client for `codex app-server` over stdio (newline-delimited, no "jsonrpc").

The client holds no credentials: the student's own Codex install authenticates itself."""

import contextlib
import json
import os
import signal
import subprocess
import threading
from collections.abc import Callable
from importlib.metadata import version

from groundly.web.schemas import ModelInfo

# Everything a page run does not need is off; `code_mode_host` stays on. `guardian_approval` is
# Codex's own approval reviewer: Groundly answers every approval. An unknown name makes
# app-server exit, so this lists only features the supported Codex knows.
_DISABLED = [
    "apps",
    "browser_use",
    "browser_use_external",
    "computer_use",
    "goals",
    "guardian_approval",
    "hooks",
    "image_generation",
    "in_app_browser",
    "multi_agent",
    "plugins",
    "remote_plugin",
    "shell_tool",
    "shell_snapshot",
    "unified_exec",
    "view_image",
    "skill_search",
    "skill_mcp_dependency_install",
]
APP_SERVER_ARGS: tuple[str, ...] = (
    "app-server",
    *(arg for feature in _DISABLED for arg in ("--disable", feature)),
)
_MAX_LINE_BYTES = 1_000_000  # a longer line is read in pieces, none of which parses


class AppServerError(Exception):
    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class AppServer:
    """One reader thread routes responses to waiting requests, server requests to
    `on_request` (its return is the reply's `result`) and notifications to `on_notification`;
    `on_replied` runs after each reply is sent and `on_close` once stdout ends. `on_request`
    runs on the reader thread and must never call `request()`: the reply it waits for could
    only be read by that same thread."""

    def __init__(
        self,
        proc: subprocess.Popen,
        on_request: Callable[[dict], dict],
        on_notification: Callable[[dict], None],
        on_close: Callable[[], None] = lambda: None,
        on_replied: Callable[[], None] = lambda: None,
    ) -> None:
        assert proc.stdin is not None and proc.stdout is not None  # opened with PIPE
        self._stdin, self._stdout = proc.stdin, proc.stdout
        self._on_request, self._on_notification = on_request, on_notification
        self._on_close, self._on_replied = on_close, on_replied
        self._write_lock = threading.Lock()
        self._lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, tuple[threading.Event, list[dict]]] = {}
        self._closed = False
        threading.Thread(target=self._read, daemon=True).start()

    def _send(self, msg: dict) -> None:
        try:
            with self._write_lock:
                self._stdin.write(json.dumps(msg).encode() + b"\n")
                self._stdin.flush()
        except (OSError, ValueError) as exc:
            raise AppServerError("codex app-server is not running") from exc

    def _read(self) -> None:
        try:
            for raw in iter(lambda: self._stdout.readline(_MAX_LINE_BYTES), b""):
                try:
                    msg = json.loads(raw)
                except (ValueError, RecursionError):  # junk, or nesting too deep to parse
                    continue
                if isinstance(msg, dict):
                    self._route(msg)
        except (OSError, ValueError):  # stdout closed under the reader: the server is gone
            pass
        finally:
            with self._lock:
                self._closed = True
                waiting = list(self._pending.values())
            for event, _ in waiting:
                event.set()
            self._on_close()

    def _route(self, msg: dict) -> None:
        mid, method = msg.get("id"), msg.get("method")
        if method is None:
            with self._lock:
                waiter = self._pending.get(mid) if isinstance(mid, int) else None
            if waiter is not None:
                waiter[1].append(msg)
                waiter[0].set()
        elif mid is None:
            with contextlib.suppress(Exception):  # a handler's bug never stops the reader
                self._on_notification(msg)
        else:
            try:
                reply = {"id": mid, "result": self._on_request(msg)}
            except Exception as exc:  # noqa: BLE001 - the server is told, never left waiting
                reply = {"id": mid, "error": {"code": -32603, "message": str(exc)}}
            try:
                self._send(reply)
            except AppServerError:
                pass
            self._on_replied()

    def request(self, method: str, params: dict, timeout: float) -> dict:
        event, box = threading.Event(), []
        with self._lock:
            if self._closed:
                raise AppServerError("codex app-server closed")
            mid = self._next_id
            self._next_id += 1
            self._pending[mid] = (event, box)
        try:
            self._send({"id": mid, "method": method, "params": params})
            if not event.wait(timeout):
                raise AppServerError(f"{method} timed out after {timeout:g}s")
        finally:
            with self._lock:
                self._pending.pop(mid, None)
        if not box:
            raise AppServerError("codex app-server closed")
        if "error" in box[0]:
            error = box[0]["error"]
            if not isinstance(error, dict):
                raise AppServerError(str(error))
            raise AppServerError(str(error.get("message", "request failed")), error.get("code"))
        return box[0].get("result") or {}

    def notify(self, method: str, params: dict | None = None) -> None:
        self._send({"method": method} if params is None else {"method": method, "params": params})

    def initialize(self, timeout: float) -> dict:
        result = self.request(
            "initialize",
            {
                "clientInfo": {"name": "groundly", "version": version("groundly")},
                "capabilities": {"experimentalApi": True},
            },
            timeout,
        )
        self.notify("initialized")
        return result


def model_catalog(
    executable: str, env: dict, *, timeout: float = 10.0
) -> tuple[list[ModelInfo], str | None]:
    """The visible models and the default's id, from a short-lived app-server."""
    proc = subprocess.Popen(
        [executable, *APP_SERVER_ARGS],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        start_new_session=True,
    )
    try:
        # stdin stays open until answered: an app-server may exit before replying otherwise.
        server = AppServer(proc, lambda msg: {}, lambda msg: None)
        server.initialize(timeout)
        data = server.request("model/list", {}, timeout)["data"]
        shown = [m for m in data if not m["hidden"]]
        models = [
            ModelInfo(
                id=m["id"],
                label=m["displayName"],
                efforts=[e["reasoningEffort"] for e in m["supportedReasoningEfforts"]],
            )
            for m in shown
        ]
        default = next((m["id"] for m in shown if m.get("isDefault")), None)
    except (KeyError, TypeError, AttributeError, ValueError) as exc:  # ValueError: pydantic
        raise AppServerError("unexpected model/list answer") from exc
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):  # macOS: zombies only
            os.killpg(proc.pid, signal.SIGKILL)  # the whole group: anything it started too
        with proc:  # closes its pipes and waits
            pass
    return models, default
