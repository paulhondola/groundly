"""Core's loopback perimeter: known Host names only, same-origin browsers only, and JSON bodies
on API writes. It wraps /mcp too."""

from starlette.responses import JSONResponse

_HOSTS = ("127.0.0.1", "localhost", "groundly.localhost")


class Perimeter:
    def __init__(self, app, port: int) -> None:
        self.app = app
        self._hosts = {f"{h}:{port}" for h in _HOSTS} | set(_HOSTS)
        self._origins = {f"http://{h}:{port}" for h in _HOSTS}

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v.decode("latin-1") for k, v in scope["headers"]}
        refusal = None
        if headers.get(b"host", "").lower() not in self._hosts:
            refusal = (400, "unknown host")
        elif b"origin" in headers and headers[b"origin"].lower() not in self._origins:
            refusal = (403, "foreign origin")
        elif (
            scope["path"].startswith("/api/")
            and b"sec-fetch-site" in headers
            and headers[b"sec-fetch-site"].strip().lower() not in ("same-origin", "none")
        ):
            refusal = (403, "cross-site request")
        elif scope.get("method") == "POST" and scope["path"].startswith("/api/"):
            ctype = headers.get(b"content-type", "").split(";")[0].strip().lower()
            if ctype != "application/json":
                refusal = (415, "send JSON")
        if refusal is None:
            await self.app(scope, receive, send)
            return
        status, detail = refusal
        await JSONResponse({"detail": detail}, status_code=status)(scope, receive, send)
