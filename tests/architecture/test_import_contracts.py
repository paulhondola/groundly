import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


def _lint(pythonpath: Path | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ}
    if pythonpath:
        env["PYTHONPATH"] = f"{pythonpath}{os.pathsep}{env.get('PYTHONPATH', '')}"
    return subprocess.run(
        ["lint-imports"], cwd=ROOT, env=env, capture_output=True, text=True, check=False
    )


def test_the_contracts_hold():
    r = _lint()
    assert r.returncode == 0, r.stdout


def test_a_host_importing_a_repository_breaks_the_contract(tmp_path):
    shutil.copytree(ROOT / "apps/server/src/groundly_server", tmp_path / "groundly_server")
    (tmp_path / "groundly_server/hosts/_probe.py").write_text(
        "from groundly_server.modules.subjects.adapters import SqlSubjectStore\n"
    )
    r = _lint(tmp_path)
    assert r.returncode != 0
    assert "Hosts reach only the mediator and contracts" in r.stdout


def test_a_host_importing_a_handler_breaks_the_contract(tmp_path):
    shutil.copytree(ROOT / "apps/server/src/groundly_server", tmp_path / "groundly_server")
    (tmp_path / "groundly_server/hosts/_probe.py").write_text(
        "from groundly_server.modules.subjects.application import RemoveSubjectHandler\n"
    )
    r = _lint(tmp_path)
    assert r.returncode != 0
    assert "Hosts reach only the mediator and contracts" in r.stdout


@pytest.mark.parametrize(
    "module",
    [
        "subjects",
        "retrieval",
        "indexing",
        "jobs",
        "system",
        "grounding",
        "practice",
        "sharing",
    ],
)
def test_a_module_cannot_reach_another_modules_internals(tmp_path, module):
    shutil.copytree(ROOT / "apps/server/src/groundly_server", tmp_path / "groundly_server")
    other = "jobs" if module == "subjects" else "subjects"
    probe = tmp_path / "groundly_server/modules" / module / "_probe.py"
    probe.write_text(f"import groundly_server.modules.{other}.ports\n")
    result = _lint(tmp_path)
    assert result.returncode != 0
    assert f"{module} reaches other modules only through their package API BROKEN" in result.stdout
