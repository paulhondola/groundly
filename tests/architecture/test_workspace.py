"""Smoke-test the installed workspace packages without starting any services."""

from importlib import import_module

import pytest


@pytest.mark.parametrize(
    "member",
    ["cli", "server", "mcp", "client", "contracts", "rag", "sandbox", "bridge", "telemetry"],
)
def test_member_is_importable(member: str) -> None:
    name = f"groundly_{member}"
    assert import_module(name).__name__ == name
