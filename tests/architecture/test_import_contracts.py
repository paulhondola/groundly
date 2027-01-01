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


SOURCES = {
    "groundly_server": "apps/server/src/groundly_server",
    "groundly_mcp": "apps/mcp/src/groundly_mcp",
    "groundly_bridge": "services/bridge/src/groundly_bridge",
    "groundly_sandbox": "services/sandbox/src/groundly_sandbox",
}
S = "groundly_server"
M = f"{S}.modules"
MODULES = sorted(p.parent.name for p in (ROOT / SOURCES[S] / "modules").glob("*/__init__.py"))


def test_every_module_is_probed():
    assert "runs" in MODULES
    assert len(MODULES) >= 9


def _lint_with(tmp_path: Path, planted: list[tuple[str, str]]) -> subprocess.CompletedProcess:
    """Lint a copy of the importers' packages with each `importer` importing `imported`."""
    for importer, imported in planted:
        package = importer.partition(".")[0]
        if not (tmp_path / package).exists():
            shutil.copytree(ROOT / SOURCES[package], tmp_path / package)
        with (tmp_path / f"{importer.replace('.', '/')}.py").open("a") as file:
            file.write(f"\nimport {imported}\n")
    path = f"{tmp_path}{os.pathsep}{os.environ.get('PYTHONPATH', '')}"
    # A narrow output wraps in the middle of the lines the test reads.
    env = {**os.environ, "PYTHONPATH": path, "COLUMNS": "200"}
    return subprocess.run(
        ["lint-imports", "--no-cache"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("contract", "planted"),
    [
        pytest.param(
            "Hosts reach only the mediator and contracts",
            [
                (f"{S}.hosts._repository", f"{M}.subjects.adapters"),
                (f"{S}.hosts._handler", f"{M}.subjects.application"),
            ],
            id="hosts",
        ),
        pytest.param(
            "Modules reach each other only through their package API",
            [
                (f"{M}.{m}._probe", f"{M}.{'jobs' if m == 'subjects' else 'subjects'}.ports")
                for m in MODULES
            ],
            id="package-api",
        ),
        pytest.param(
            "Core module layers",
            [(f"{M}.{m}.ports", f"{M}.{m}.application") for m in MODULES],
            id="layers",
        ),
        pytest.param(
            "Only the CLI imports the public HTTP client",
            [
                (f"{package}._probe", "groundly_client")
                for package in ("groundly_mcp", "groundly_bridge", "groundly_sandbox")
            ],
            id="client",
        ),
        pytest.param(
            "Adapters and infrastructure are wired only by the composition root",
            [
                (f"{M}.runs._probe", f"{S}.infra.events"),
                (f"{M}.runs._probe", f"{S}.infra.mediation"),
            ],
            id="composition-root",
        ),
        pytest.param(
            "Only a module's adapters reach a database",
            [
                (f"{M}.subjects.domain", "sqlite3"),
                (f"{M}.subjects.application", f"{S}.infra.subject_db"),
                (f"{M}.jobs.ports", "sqlalchemy"),
                (f"{M}.jobs.application", f"{S}.infra.db"),
                (f"{M}.practice.ports", f"{S}.infra.progress_db"),
            ],
            id="database",
        ),
        pytest.param(
            "No module imports Dishka or a web framework",
            [
                (f"{M}.jobs.adapters", "dishka"),
                (f"{M}.subjects.application", "fastapi"),
                (f"{M}.runs.application", "fastmcp"),
                (f"{M}.sharing.domain", "starlette"),
                (f"{M}.system.ports", "httpx"),
            ],
            id="frameworks",
        ),
    ],
)
def test_a_planted_import_breaks_its_contract(tmp_path, contract, planted):
    result = _lint_with(tmp_path, planted)
    assert result.returncode != 0
    assert f"{contract} BROKEN" in result.stdout
    # Each broken contract's details stand under its name, between two rules.
    details = result.stdout.partition(f"\n{contract}\n-----")[2].partition("\n-----")[0]
    missing = [f"{a} -> {b}" for a, b in planted if f"{a} -> {b} (l." not in details]
    assert missing == [], result.stdout
