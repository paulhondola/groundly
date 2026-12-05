"""Backwards-compatible wrapper over `page_flow` for a headless first map of one subject."""

from fastmcp import FastMCP

from groundly.mcp.page_flow import PageFlowMiddleware, create_page_flow_server


class PageMapMiddleware(PageFlowMiddleware):
    def __init__(self, subject: str) -> None:
        super().__init__("map", subject)


def create_page_map_server(subject: str) -> FastMCP:
    return create_page_flow_server("map", subject)
