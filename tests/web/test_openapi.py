import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from groundly.web.app import create_app
from groundly.web.openapi import export_openapi, format_openapi

OPENAPI_PATH = Path(__file__).resolve().parents[2] / "web" / "openapi.json"


def test_web_startup_exports_openapi_without_models_downloads_or_hosts():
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
            raise AssertionError(f"forbidden import during web startup: {fullname}")
        return None


sys.meta_path.insert(0, _BlockForbiddenImports())


def _blocked(msg):
    def _raise(*args, **kwargs):
        raise AssertionError(msg)

    return _raise


subprocess.Popen = _blocked("subprocess launch blocked during web startup")
asyncio.create_subprocess_exec = _blocked("async host launch blocked during web startup")
urllib.request.urlopen = _blocked("network download blocked during web startup")
socket.socket.connect = _blocked("network connect blocked during web startup")

from groundly.web.app import create_app
from groundly.web.openapi import export_openapi

assert create_app() is not None
spec = export_openapi()
assert len(spec["paths"]) == 25
assert "/api/subjects" in spec["paths"]
assert "/api/runs/refresh" in spec["paths"]

if platform.system() == "Darwin" and platform.machine() == "arm64":
    assert "torch" not in sys.modules
assert "torch" not in sys.modules
assert "mlx.core" not in sys.modules
assert "uvicorn" not in sys.modules
"""
    proc = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=False
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_committed_openapi_json_matches_fastapi_schema():
    expected = format_openapi(export_openapi())
    assert OPENAPI_PATH.exists(), "run: uv run python -m groundly.web.openapi"
    assert OPENAPI_PATH.read_text(encoding="utf-8") == expected


def test_openapi_schema_contains_only_api_paths_and_typed_errors():
    spec = export_openapi()
    paths = spec["paths"]
    assert len(paths) == 25
    for expected_path in (
        "/api/auth",
        "/api/pair",
        "/api/remote",
        "/api/remote/devices/{id}/revoke",
        "/api/remote/revoke-all",
        "/api/runs/refresh",
        "/api/subjects/{subject}/questions/{id}/check",
        "/api/activity",
    ):
        assert expected_path in paths
    assert all(path.startswith("/api/") for path in paths)
    assert "ErrorResponse" in spec["components"]["schemas"]
    for path, operations in paths.items():
        if path.startswith(("/api/subjects", "/api/runs", "/api/activity")):
            for operation in operations.values():
                for code in ("401", "500", "503"):
                    schema = operation["responses"][code]["content"]["application/json"]["schema"]
                    assert schema == {"$ref": "#/components/schemas/ErrorResponse"}
    export = "/api/subjects/{subject}/export"
    assert {"404", "409"} <= set(paths[f"{export}/info"]["get"]["responses"])
    assert {"403", "404", "409"} <= set(paths[export]["get"]["responses"])
    submit_schema = paths["/api/subjects/{subject}/attempts"]["post"]["requestBody"]["content"][
        "application/json"
    ]["schema"]
    assert "SubmittedChoiceAnswer" in str(submit_schema) or "selected" in str(submit_schema)
    assert "SubmittedOpenAnswer" in str(submit_schema) or "text" in str(submit_schema)


def test_runtime_openapi_and_docs_remain_disabled():
    client = TestClient(create_app(), base_url="http://127.0.0.1:8765")
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(path).status_code == 404
