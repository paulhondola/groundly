"""The simplest static host, so that a page works here only if it works anywhere."""

import mimetypes
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import unquote, urlsplit


@contextmanager
def serve(folder: Path, prefix: str = "", max_age: int | None = None) -> Iterator[str]:
    """Serve a folder under `prefix` on a free loopback port and yield its address.

    With `max_age`, browsers may keep what they get for that many seconds, as with GitHub Pages.
    """
    root = f"{prefix.rstrip('/')}/"

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = unquote(urlsplit(self.path).path)
            name = path.removeprefix(root) or "index.html" if path.startswith(root) else None
            # Looked up by name: exact even on a case-blind disk, and nothing outside the folder.
            # Listed for each request, because a test may publish another build meanwhile.
            files = {p.relative_to(folder).as_posix(): p for p in folder.rglob("*") if p.is_file()}
            found = files.get(name) if name else None
            status = 200 if found else 404
            found = found or files.get("404.html")
            body = found.read_bytes() if found else b""
            kind = mimetypes.guess_type(found.name)[0] if found else None
            self.send_response(status)
            self.send_header("Content-Type", kind or "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            if max_age is not None:
                self.send_header("Cache-Control", f"max-age={max_age}")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    class Server(ThreadingHTTPServer):
        request_queue_size = 128  # the default of 5 resets connections when pages load at once

    with Server(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}{root}"
        finally:
            server.shutdown()
