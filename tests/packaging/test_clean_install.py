"""The clean install refuses another version, and leaves the student's folders alone."""

import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from tooling.clean_install import left_over, pages

ROOT = Path(__file__).parents[2]
PACKAGES = ["cli", "mcp", "server", "client", "contracts", "telemetry", "bridge", "rag", "sandbox"]
# `start` leaves a process behind, as Core does, for `stop` to end.
COMMAND = """\
import os, signal, subprocess, sys
from pathlib import Path


def main():
    pid = Path(os.environ["GROUNDLY_HOME"]) / "pid"
    if sys.argv[1] == "start":
        pid.parent.mkdir(parents=True, exist_ok=True)
        sleep = [sys.executable, "-c", "import time; time.sleep(60)"]
        pid.write_text(str(subprocess.Popen(sleep, stdin=-3, stdout=-3, stderr=-3).pid))
    elif sys.argv[1] == "status":
        print("Groundly ANSWER at http://127.0.0.1:" + os.environ["GROUNDLY_PORT"])
    else:
        os.kill(int(pid.read_text()), signal.SIGTERM)
"""


def wheel(folder: Path, version: str, answer: str, without: str = "") -> Path:
    """A tiny wheel named `groundly`."""
    names = [f"groundly_{name}" for name in PACKAGES if f"groundly_{name}" != without]
    for name in names:
        (folder / "src" / name).mkdir(parents=True)
        (folder / "src" / name / "__init__.py").write_text("")
    (folder / "src/groundly_cli/__init__.py").write_text(COMMAND.replace("ANSWER", answer))
    (folder / "pyproject.toml").write_text(
        f'[project]\nname = "groundly"\nversion = "{version}"\nrequires-python = ">=3.11"\n'
        '[project.scripts]\ngroundly = "groundly_cli:main"\n'
        '[build-system]\nrequires = ["uv_build"]\nbuild-backend = "uv_build"\n'
        f"[tool.uv.build-backend]\nmodule-name = {names!r}\n"
    )
    out = folder / "dist"
    subprocess.run(
        ["uv", "build", "--wheel", "--no-config", "-o", str(out)],
        cwd=folder,
        check=True,
        capture_output=True,
    )
    (built,) = out.glob("*.whl")
    return built


def install(what: Path, **env: str) -> tuple[int, str]:
    script = ROOT / "tooling/clean_install.py"
    result = subprocess.run(
        [sys.executable, "-I", script, what, "--version", "2.0.0rc1", "--start-only"],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode, result.stdout + result.stderr


def test_another_package_version_fails(tmp_path: Path) -> None:
    code, output = install(wheel(tmp_path, "1.9.0", "1.9.0"))
    assert code == 1, output
    assert "1.9.0" in output.splitlines()[-1] and "2.0.0rc1" in output.splitlines()[-1]


def test_another_version_that_answers_fails(tmp_path: Path) -> None:
    code, output = install(wheel(tmp_path, "2.0.0rc1", "1.9.0"))
    assert code == 1, output
    assert "1.9.0" in output.splitlines()[-1] and "2.0.0rc1" in output.splitlines()[-1]


def test_our_packages_from_elsewhere_fail(tmp_path: Path) -> None:
    code, output = install(wheel(tmp_path, "2.0.0rc1", "2.0.0rc1", without="groundly_server"))
    assert code == 1, output
    assert "groundly_server" in output.splitlines()[-1]


def test_it_keeps_out_of_the_students_folders(tmp_path: Path) -> None:
    home = tmp_path / "student"
    home.mkdir()

    def uv(*command: str) -> str:
        return subprocess.run(
            ["uv", *command], capture_output=True, text=True, check=True
        ).stdout.strip()

    code, output = install(
        wheel(tmp_path / "build", "2.0.0rc1", "2.0.0rc1"),
        HOME=str(home),
        # uv keeps its own cache and Python; without these it would download both into HOME.
        UV_CACHE_DIR=uv("cache", "dir"),
        UV_PYTHON_INSTALL_DIR=uv("python", "dir"),
    )
    assert code == 0, output
    kept = (".groundly", ".local/share/uv/tools", ".local/bin/groundly", ".claude", ".agents")
    assert [name for name in kept if (home / name).exists()] == []


def test_a_missing_page_file_fails() -> None:
    """Core answers an address it has no file for with the page itself, and 200."""

    class Page(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<script src="/_app/gone.js"></script>')

        def log_message(self, *args: object) -> None:
            pass

    with HTTPServer(("127.0.0.1", 0), Page) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with pytest.raises(RuntimeError, match="/_app/gone.js"):
                pages(server.server_port)
        finally:
            server.shutdown()


def test_a_process_left_over_is_found(tmp_path: Path) -> None:
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", str(tmp_path)])
    try:
        (line,) = left_over(tmp_path)
        assert str(tmp_path) in line
    finally:
        sleeper.kill()
        sleeper.wait()
    assert left_over(tmp_path) == []


@pytest.fixture(autouse=True)
def nothing_stays(tmp_path: Path):
    yield
    assert left_over(tmp_path) == []
