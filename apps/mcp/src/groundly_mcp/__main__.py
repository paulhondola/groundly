"""`python -m groundly_mcp`: the stdio relay, pointed at the server start.json names."""

from fastmcp.client.transports import StreamableHttpTransport
from groundly_contracts.runtime import read_start

from groundly_mcp import build_relay


def main() -> None:
    info = read_start()
    target = StreamableHttpTransport(f"{info.url}/mcp/") if info is not None else None
    build_relay(target).run()


if __name__ == "__main__":
    main()
