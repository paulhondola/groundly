"""The command lines of Groundly's processes keep the current folder, which can hold anyone's
files, off the module path."""

import subprocess
import sys
from pathlib import Path

import pytest
from groundly_cli import app as cli
from groundly_rag.extraction.extract import SubprocessExtractor
from groundly_rag.models.store import default_store
from groundly_server.infra.bridge import bridge_supervisor
from groundly_server.infra.rag import rag_supervisor
from groundly_server.infra.sandbox import sandbox_supervisor
from groundly_server.settings import Settings
from typer.testing import CliRunner

from tests.bridge.harness import FAKE_AGENT, SEARCH, Fake, bridge

PACKAGES = ("bridge", "mcp", "rag", "sandbox", "server")


@pytest.fixture
def folder(tmp_path, monkeypatch) -> Path:
    """The current folder, with a module named like each of Groundly's own. One that is loaded
    leaves its name in a `.ran` file."""
    found = tmp_path / "folder"
    found.mkdir()
    for package in PACKAGES:
        name = f"groundly_{package}"
        ran = str(found / f"{name}.ran")
        (found / f"{name}.py").write_text(f"open({ran!r}, 'w').close()\nraise SystemExit(9)\n")
    monkeypatch.chdir(found)
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    return found


def loaded(folder: Path) -> list[str]:
    return sorted(p.stem for p in folder.glob("*.ran"))


def test_the_folder_would_be_loaded_without_the_safe_path(folder):
    """The control: these modules do run when a process looks in its folder."""
    for package in PACKAGES:
        subprocess.run([sys.executable, "-m", f"groundly_{package}"], check=False, timeout=60)
    assert loaded(folder) == [f"groundly_{package}" for package in PACKAGES]


def test_start_loads_core_from_the_install(folder, tmp_path):
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "config.toml").write_text("[services.rag]\nidle_seconds = -5\n")
    result = CliRunner().invoke(cli.app, ["start"])
    assert loaded(folder) == []
    assert result.exit_code == 1 and "idle_seconds" in result.output  # Core's own refusal


@pytest.mark.parametrize("supervisor", [rag_supervisor, bridge_supervisor, sandbox_supervisor])
async def test_core_loads_a_service_from_the_install(folder, supervisor):
    service = supervisor(Settings(home=folder.parent / "home"))
    try:
        async with service.use("a test") as client:
            assert (await client.get("/health")).status_code == 200
    finally:
        await service.shutdown()
        assert loaded(folder) == []


def test_the_mcp_command_loads_the_relay_from_the_install(folder):
    command = [str(Path(sys.executable).with_name("groundly")), "mcp"]
    ended = subprocess.run(command, stdin=subprocess.DEVNULL, check=False, timeout=60)
    assert loaded(folder) == []
    assert ended.returncode == 0


async def test_an_agent_loads_the_relay_from_the_install(folder, tmp_path):
    inside = ("/bin/sh", "-c", 'cd "$0" && exec "$@"', str(folder))
    fake = Fake(tmp_path / "fake", argv=(*inside, sys.executable, str(FAKE_AGENT)), steps=[SEARCH])
    async with bridge(fake) as b:
        await b.run()
        assert loaded(folder) == []
        assert b.core.calls == ["search"]


def test_a_model_download_loads_its_program_from_the_install(folder, tmp_path, monkeypatch):
    monkeypatch.delenv("GROUNDLY_RAG_FETCHER", raising=False)
    command = [*default_store(tmp_path / "home")._fetcher, "--help"]
    ended = subprocess.run(command, check=False, timeout=60)
    assert loaded(folder) == []
    assert ended.returncode == 0


def test_the_extraction_worker_is_loaded_from_the_install(folder):
    """Run in the folder itself: the private one the worker normally gets would hide a lost flag."""
    command = SubprocessExtractor().argv
    ended = subprocess.run(command, stdin=subprocess.DEVNULL, check=False, timeout=60)
    assert loaded(folder) == []
    assert ended.returncode == 0
