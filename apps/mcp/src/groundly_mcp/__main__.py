"""`python -m groundly_mcp`: the stdio relay, pointed at whichever server start.json names at each request."""

from fastmcp.client.transports import StreamableHttpTransport
from groundly_contracts.runtime import read_start

from groundly_mcp import build_relay


def _target() -> StreamableHttpTransport | None:
    info = read_start()
    return StreamableHttpTransport(f"{info.url}/mcp/") if info is not None else None


def main() -> None:
    build_relay(_target).run()


if __name__ == "__main__":
    main()
