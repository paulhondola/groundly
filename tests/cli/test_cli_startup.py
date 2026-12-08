"""Fresh-interpreter CLI startup isolation: command discovery without weights, downloads, or hosts."""

import subprocess
import sys


def test_cli_startup_discovers_commands_without_models_downloads_or_hosts():
    probe = """
import asyncio
import platform
import socket
import subprocess
import sys
import urllib.request

BLOCKED = {
    "torch",
    "FlagEmbedding",
    "sentence_transformers",
    "transformers",
    "huggingface_hub",
    "mlx",
    "mlx.core",
    "groundly.llm.embeddings",
    "groundly.llm.rerank",
    "groundly.retrieval",
}


class _BlockForbiddenImports:
    def find_spec(self, fullname, path=None, target=None):
        top = fullname.split(".")[0]
        if fullname in BLOCKED or top in BLOCKED:
            raise AssertionError(f"forbidden import during CLI startup: {fullname}")
        return None


sys.meta_path.insert(0, _BlockForbiddenImports())


def _blocked(msg):
    def _raise(*args, **kwargs):
        raise AssertionError(msg)

    return _raise


subprocess.Popen = _blocked("subprocess launch blocked during CLI startup")
asyncio.create_subprocess_exec = _blocked("async host launch blocked during CLI startup")
urllib.request.urlopen = _blocked("network download blocked during CLI startup")
socket.socket.connect = _blocked("network connect blocked during CLI startup")

import typer.main
from typer.testing import CliRunner

from groundly.cli import app

result = CliRunner().invoke(app, ["--help"])
assert result.exit_code == 0, result.output
commands = set(typer.main.get_command(app).commands)
assert {"index", "search", "serve", "mcp", "models", "config", "skill"} <= commands

if platform.system() == "Darwin" and platform.machine() == "arm64":
    assert "torch" not in sys.modules
assert "torch" not in sys.modules
assert "mlx.core" not in sys.modules
assert "fastmcp" not in sys.modules
assert "uvicorn" not in sys.modules
"""
    proc = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=False
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
