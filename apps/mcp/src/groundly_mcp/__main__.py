"""`python -m groundly_mcp`: the stdio relay, pointed at whichever server start.json names at each
request. With GROUNDLY_MCP_SOCKET set, as inside an agent run's sandbox, it reaches that unix socket
instead and never reads start.json."""

import os
from functools import partial

import httpx2
from fastmcp.client.transports import StreamableHttpTransport
from groundly_contracts.runtime import read_start

from groundly_mcp import build_relay

# MCP's own defaults: a response stream or cold-model search may stay open for minutes.
_TIMEOUT = httpx2.Timeout(30, read=600)


def loopback_client(
    headers: dict[str, str] | None = None,
    timeout: httpx2.Timeout | None = None,
    auth: httpx2.Auth | None = None,
    follow_redirects: bool = True,
    uds: str | None = None,
) -> httpx2.AsyncClient:
    """MCP's default client, except that a proxy from the environment never sees the traffic
    to Core on loopback."""
    return httpx2.AsyncClient(
        headers=headers,
        timeout=timeout or _TIMEOUT,
        auth=auth,
        follow_redirects=follow_redirects,
        trust_env=False,
        transport=httpx2.AsyncHTTPTransport(uds=uds) if uds else None,
    )


def _target() -> StreamableHttpTransport | None:
    if socket := os.environ.get("GROUNDLY_MCP_SOCKET"):
        return StreamableHttpTransport(
            "http://groundly.localhost/mcp",
            httpx_client_factory=partial(loopback_client, uds=socket),
        )
    info = read_start()
    if info is None:
        return None
    return StreamableHttpTransport(f"{info.url}/mcp", httpx_client_factory=loopback_client)


def main() -> None:
    # No banner: FastMCP's looks up its latest release online, and a run's relay must not.
    build_relay(_target).run(show_banner=False)


if __name__ == "__main__":
    main()
