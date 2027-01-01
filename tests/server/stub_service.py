"""Stdlib-only stub worker speaking the Groundly child process protocol for supervisor tests."""

import hmac
import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class _StubServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _write_port(out_fd: int, port: int) -> None:
    payload = f"{port}\n".encode()
    try:
        os.write(out_fd, payload)
    finally:
        os.close(out_fd)


def main() -> None:
    print(f"stub started pid={os.getpid()}", file=sys.stderr, flush=True)
    if os.environ.get("STUB_FAIL") == "1":
        sys.exit(3)
    if os.environ.get("STUB_IGNORE_TERM") == "1":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)

    stop_event = threading.Event()

    def _watch_stdin() -> None:
        while sys.stdin.buffer.read(4096):
            pass
        stop_event.set()
        os._exit(0)

    threading.Thread(target=_watch_stdin, daemon=True).start()

    delay = float(os.environ.get("STUB_START_DELAY", "0"))
    if delay > 0:
        time.sleep(delay)

    if os.environ.get("STUB_SPAWN_CHILD") == "1":
        child_code = "import signal, time; "
        if os.environ.get("STUB_IGNORE_TERM") == "1":
            child_code += "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        child_code += "time.sleep(60)"
        subprocess.Popen([sys.executable, "-c", child_code])

    expected_token = f"Bearer {os.environ['GROUNDLY_RAG_TOKEN']}".encode()
    lock = threading.Lock()
    working: list[str] = []
    muted = False

    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, status: int, data: object) -> None:
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            # Read first: a reply with the body unread can reset the connection.
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            given = self.headers.get("Authorization", "").encode()
            if not hmac.compare_digest(given, expected_token):
                self._send_json(401, {"detail": "missing or wrong token"})
                return
            print(f"posted {urlparse(self.path).path}", file=sys.stderr, flush=True)
            self._send_json(404, {"detail": "not found"})

        def do_GET(self) -> None:
            nonlocal muted
            given = self.headers.get("Authorization", "").encode()
            if not hmac.compare_digest(given, expected_token):
                self._send_json(401, {"detail": "missing or wrong token"})
                return

            parsed = urlparse(self.path)
            params = parse_qs(parsed.query, keep_blank_values=True)

            if parsed.path == "/health":
                with lock:
                    is_muted = muted
                    current_work = list(working)
                if is_muted:
                    stop_event.wait(5.0)
                    return
                self._send_json(200, {"working": current_work, "loaded": []})
                return

            if parsed.path == "/pid":
                self._send_json(200, os.getpid())
                return

            if parsed.path == "/sleep":
                seconds = float(params.get("s", ["0.1"])[0])
                stop_event.wait(seconds)
                self._send_json(200, {"slept": seconds})
                return

            if parsed.path == "/die":
                os._exit(7)

            if parsed.path == "/work":
                label = params.get("label", [""])[0]
                with lock:
                    if label:
                        working.append(label)
                    else:
                        working.clear()
                    current_work = list(working)
                self._send_json(200, {"working": current_work})
                return

            if parsed.path == "/mute":
                with lock:
                    muted = True
                self._send_json(200, {"muted": True})
                return

            self._send_json(404, {"detail": "not found"})

        def log_message(self, format: str, *args: object) -> None:
            pass

    out_fd = os.dup(1)
    os.dup2(2, 1)
    server = _StubServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    _write_port(out_fd, port)
    server.serve_forever(poll_interval=0.05)


if __name__ == "__main__":
    main()
