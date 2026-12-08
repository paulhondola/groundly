"""Flow-scoped MCP tool surface and outcome side-channel for headless page runs."""

import json
import os
import uuid
from importlib.metadata import version
from pathlib import Path
from typing import Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware
from fastmcp.tools.base import ToolResult

from groundly.mcp import server
from groundly.web.run_flows import FLOW_TOOLS, Flow

_TOOLS = {
    "outline": server.outline,
    "get_page": server.get_page,
    "search": server.search,
    "submit_tree": server.submit_tree,
    "list_subjects": server.list_subjects,
    "progress": server.progress,
    "topic": server.topic,
    "submit_questions": server.submit_questions,
    "review_answers": server.review_answers,
}


def _extract_result(result: ToolResult) -> Any:
    """Return a JSON-serializable payload from a FastMCP ToolResult."""
    sc = result.structured_content
    if sc is not None:
        if len(sc) == 1 and "result" in sc:
            return sc["result"]
        return sc
    texts = [
        text for block in result.content if isinstance(text := getattr(block, "text", None), str)
    ]
    if not texts:
        return None
    joined = "".join(texts)
    try:
        return json.loads(joined)
    except ValueError:
        return joined


def _outcome_payload(tool: str, result: Any) -> Any:
    """Keep only status/count fields needed by Steps; strip course text and student answers."""
    if tool in ("submit_questions", "submit_tree"):
        return result
    if tool == "review_answers":
        if isinstance(result, dict) and "recorded" in result:
            return {"recorded": result["recorded"]}
        return None
    return None


def _called_subject(name: str, args: dict[str, Any]) -> Any:
    if name == "get_page":
        uri = args.get("uri")
        return server.parse_citation_uri(uri)[0] if isinstance(uri, str) else None
    return args.get("subject")


def validate_flow_call(flow: Flow, subject: str, name: str, args: dict[str, Any]) -> None:
    """Enforce per-flow tool allowlists and single-subject locks before execution or forwarding."""
    if flow not in FLOW_TOOLS:
        raise ValueError(f"unknown page flow {flow!r}")
    if name not in FLOW_TOOLS[flow]:
        raise ToolError(f"this tool is unavailable for a page {flow}")
    if name != "list_subjects" and _called_subject(name, args) != subject:
        raise ToolError(f"a page {flow} can only access the selected subject")


class PageFlowMiddleware(Middleware):
    """Enforce per-flow tool allowlists, subject locks, and optional JSONL outcome capture."""

    def __init__(
        self,
        flow: Flow,
        subject: str,
        outcome_file: Path | None = None,
    ) -> None:
        if flow not in FLOW_TOOLS:
            raise ValueError(f"unknown page flow {flow!r}")
        self.flow = flow
        self.subject = subject
        self.outcome_file = outcome_file

    def _append_outcome(
        self,
        tool: str,
        is_error: bool,
        result: Any,
        *,
        execution_id: str | None = None,
    ) -> None:
        if self.outcome_file is None:
            return
        self.outcome_file.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "execution_id": execution_id or uuid.uuid4().hex,
            "tool": tool,
            "is_error": is_error,
            "result": result,
        }
        line = json.dumps(row, default=str) + "\n"
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(self.outcome_file, flags, 0o600)
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            data = line.encode("utf-8")
            written = 0
            while written < len(data):
                written += os.write(fd, data[written:])
        finally:
            os.close(fd)

    def _filter_list_subjects(self, result: ToolResult) -> ToolResult:
        rows = _extract_result(result)
        if not isinstance(rows, list):
            return result
        filtered = [
            entry
            for entry in rows
            if isinstance(entry, dict) and entry.get("subject") == self.subject
        ]
        structured = {"result": filtered} if result.structured_content is not None else None
        return ToolResult(
            content=filtered,
            structured_content=structured,
            meta=result.meta,
            is_error=result.is_error,
        )

    async def on_call_tool(self, context, call_next):
        name = context.message.name
        args = context.message.arguments or {}
        execution_id = uuid.uuid4().hex
        try:
            validate_flow_call(self.flow, self.subject, name, args)
            if self.flow == "map" and name == "submit_tree":
                message = context.message.model_copy(
                    update={"arguments": {**args, "if_unmapped": True}}
                )
                context = context.copy(message=message)
            result = await call_next(context)
        except Exception as exc:
            self._append_outcome(name, True, str(exc), execution_id=execution_id)
            raise
        if self.flow == "write" and name == "list_subjects" and not result.is_error:
            result = self._filter_list_subjects(result)
        raw_result = _extract_result(result)
        payload = raw_result if result.is_error else _outcome_payload(name, raw_result)
        self._append_outcome(name, bool(result.is_error), payload, execution_id=execution_id)
        return result


def create_page_flow_server(
    flow: Flow,
    subject: str,
    outcome_file: Path | None = None,
) -> FastMCP:
    """Build a FastMCP server scoped to one flow and one subject."""
    if flow not in FLOW_TOOLS:
        raise ValueError(f"unknown page flow {flow!r}")
    scoped = FastMCP(
        "groundly", instructions=server.SERVER_INSTRUCTIONS, version=version("groundly")
    )
    for name in FLOW_TOOLS[flow]:
        scoped.tool(_TOOLS[name])
    scoped.add_middleware(PageFlowMiddleware(flow, subject, outcome_file=outcome_file))
    return scoped
