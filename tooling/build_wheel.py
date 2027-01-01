"""Builds the one wheel `groundly`: every package, with uv.lock's versions as its requirements.

python tooling/build_wheel.py <folder>
"""

import json
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).parents[1]


def run(*command: str, cwd: Path = ROOT) -> str:
    """The command's output. A failure ends the script with the command's own error."""
    result = subprocess.run(
        command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=False
    )
    if result.returncode:
        raise SystemExit(f"{' '.join(command)} failed:\n{result.stderr}")
    return result.stdout


def project(folder: str = "") -> dict:
    return tomllib.loads((ROOT / folder / "pyproject.toml").read_text("utf-8"))


def exported(*extra: str) -> list[str]:
    """The requirement lines of `uv export`, with opencv-python put back."""
    command = (
        "uv export --locked --no-dev --no-emit-workspace --no-hashes --no-annotate --no-header"
    )
    lines = [line for line in run(*command.split(), *extra).splitlines() if line]
    # uv's override drops opencv-python, but docling requires it from whoever installs the wheel.
    return lines + [
        line.replace("-headless", "", 1)
        for line in lines
        if line.startswith("opencv-python-headless==")
    ]


def requirements() -> list[str]:
    return exported()


def added(plain: list[str], with_extra: list[str]) -> list[str]:
    """Whole lines, because an extra can widen a marker."""
    return [line for line in with_extra if line not in plain]


def extras() -> dict[str, list[str]]:
    names = project()["project"].get("optional-dependencies", {})
    return {name: added(requirements(), exported("--extra", name)) for name in names}


def build(out: Path) -> Path:
    """Put the tracked files of all packages into one project and build its wheel into `out`."""
    out = out.resolve()
    root = project()
    members = root["tool"]["uv"]["workspace"]["members"]
    scripts: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        packages: dict[str, str] = {}
        for member in ["", *members]:
            source = ROOT / member / "src"
            for name in run("git", "ls-files", "-z", cwd=source).split("\0"):
                if not name:
                    continue
                top = name.split("/")[0]
                if packages.setdefault(top, member) != member:
                    raise SystemExit(f"two packages hold {top}: {packages[top]!r} and {member!r}")
                (work / "src" / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / name, work / "src" / name)
            scripts |= project(member)["project"].get("scripts", {})
        shutil.copyfile(ROOT / "LICENSE", work / "LICENSE")

        value = json.dumps  # a JSON string or list of strings is valid TOML
        meta = ("name", "version", "description", "license", "requires-python")
        lines = ["[project]", *(f"{key} = {value(root['project'][key])}" for key in meta)]
        lines += ['license-files = ["LICENSE"]']
        lines += [f"dependencies = {value(requirements())}", "[project.optional-dependencies]"]
        lines += [f"{value(name)} = {value(only)}" for name, only in extras().items()]
        lines += ["[project.scripts]", *(f"{value(n)} = {value(t)}" for n, t in scripts.items())]
        lines += ["[build-system]", *(f"{k} = {value(v)}" for k, v in root["build-system"].items())]
        lines += ["[tool.uv.build-backend]", f"module-name = {value(sorted(packages))}"]
        (work / "pyproject.toml").write_text("\n".join(lines) + "\n", "utf-8")
        run(
            "uv",
            "build",
            "--wheel",
            "--no-config",
            "--no-create-gitignore",
            "-o",
            str(out),
            cwd=work,
        )
    return out / f"{root['project']['name']}-{root['project']['version']}-py3-none-any.whl"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python tooling/build_wheel.py <folder>")
    print(build(Path(sys.argv[1])))
