"""Each member installed alone knows the version."""

import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
CODE = """\
from importlib.metadata import distributions

from groundly_contracts.runtime import VERSION

names = {d.metadata["Name"] for d in distributions()}
print(VERSION, *sorted(n for n in names if n.startswith("groundly")))
"""


@pytest.mark.parametrize(
    "member", [m.rsplit("/", 1)[1] for m in PROJECT["tool"]["uv"]["workspace"]["members"]]
)
def test_a_member_alone_knows_the_version(member: str) -> None:
    command = ["uv", "run", "--isolated", "--locked", "--no-dev", "--package"]
    result = subprocess.run(
        [*command, f"groundly-{member}", "python", "-P", "-c", CODE],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    version, *installed = result.stdout.split()
    assert version == PROJECT["project"]["version"]
    assert f"groundly-{member}" in installed
    # With the root package installed too, the lookup's fallback would prove nothing.
    assert "groundly" not in installed
