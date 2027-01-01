"""The one wheel holds every package and requires what uv.lock installs."""

import configparser
import subprocess
import tomllib
import zipfile
from email.message import Message
from email.parser import Parser
from pathlib import Path

import pytest
from packaging.markers import Marker, default_environment
from packaging.requirements import Requirement
from packaging.tags import compatible_tags, cpython_tags, mac_platforms
from packaging.utils import parse_wheel_filename

from tooling.build_wheel import ROOT, added, build

PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
LOCK = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))
EXTRAS = PROJECT["project"].get("optional-dependencies", {})
# opencv-python isn't in the lockfile, so its wheel can't be looked up there. Its
# macosx_13_0_arm64 wheel at this version was seen on PyPI on 1 January 2027: whoever
# changes the version looks there first.
OPENCV_CHECKED = "5.0.0.93"
MACOS = ("darwin", "Darwin", "arm64", "posix")


def environment(python: str, platform: tuple[str, str, str, str], release: str) -> dict[str, str]:
    sys_platform, system, machine, os_name = platform
    full = python if python.count(".") == 2 else f"{python}.0"
    return {
        **default_environment(),
        "python_version": ".".join(full.split(".")[:2]),
        "python_full_version": full,
        "sys_platform": sys_platform,
        "platform_system": system,
        "platform_machine": machine,
        "platform_release": release,
        "os_name": os_name,
    }


ENVIRONMENTS = {
    **{
        f"macos-{python}": environment(python, MACOS, "23.0.0")
        for python in ("3.11.4", "3.11.9", "3.12", "3.13", "3.14")
    },
    "macos-13": environment("3.14", MACOS, "22.6.0"),
    "linux": environment("3.14", ("linux", "Linux", "x86_64", "posix"), "6.8.0"),
    "windows": environment("3.14", ("win32", "Windows", "AMD64", "nt"), "11"),
}


def locked(lock: dict, env: dict[str, str], extra: str = "") -> dict[str, str]:
    """What the lockfile installs with the root package, by name, without our own packages."""
    tables: dict[str, list[dict]] = {}
    for package in lock["package"]:
        tables.setdefault(package["name"], []).append(package)
    found: dict[str, str] = {}
    seen: set[tuple[str, str, str]] = set()
    todo = [("groundly", "", "")] + ([("groundly", "", extra)] if extra else [])
    while todo:
        name, version, wanted_extra = todo.pop()
        # A dependency names a version only when the lockfile holds several.
        (package,) = [p for p in tables[name] if version in ("", p["version"])]
        key = (name, package["version"], wanted_extra)
        if key in seen:
            continue
        seen.add(key)
        if not name.startswith("groundly"):
            assert found.setdefault(name, package["version"]) == package["version"], name
        edges = (
            package.get("optional-dependencies", {}).get(wanted_extra, [])
            if wanted_extra
            else package.get("dependencies", [])
        )
        for edge in edges:
            if "marker" in edge and not Marker(edge["marker"]).evaluate(env):
                continue
            for more in ("", *edge.get("extra", [])):
                todo.append((edge["name"], edge.get("version", ""), more))
    if "opencv-python-headless" in found:
        found["opencv-python"] = found["opencv-python-headless"]
    return found


def wanted(metadata: Message, env: dict[str, str], extra: str = "") -> dict[str, str]:
    """What the wheel requires there, by name, each at one exact version."""
    found: dict[str, str] = {}
    for line in metadata.get_all("Requires-Dist", []):
        requirement = Requirement(line)
        if requirement.marker and not requirement.marker.evaluate({**env, "extra": extra}):
            continue
        (specifier,) = requirement.specifier
        assert specifier.operator == "==", line
        assert found.setdefault(requirement.name, specifier.version) == specifier.version, line
    return found


def fits_macos_14(filename: str, minor: int) -> bool:
    platforms = list(mac_platforms((14, 0), "arm64"))
    tags = {
        *cpython_tags((3, minor), platforms=platforms),
        *compatible_tags((3, minor), f"cp3{minor}", platforms),
    }
    return not tags.isdisjoint(parse_wheel_filename(filename)[3])


@pytest.fixture(scope="session")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build(tmp_path_factory.mktemp("wheel"))


def dist_info(wheel: Path, name: str) -> str:
    with zipfile.ZipFile(wheel) as archive:
        (path,) = [n for n in archive.namelist() if n.endswith(f".dist-info/{name}")]
        return archive.read(path).decode("utf-8")


@pytest.fixture(scope="session")
def metadata(wheel: Path) -> Message:
    return Parser().parsestr(dist_info(wheel, "METADATA"))


def test_it_is_one_wheel_for_every_platform(wheel: Path) -> None:
    version = PROJECT["project"]["version"]
    assert [p.name for p in wheel.parent.iterdir()] == [f"groundly-{version}-py3-none-any.whl"]


def test_it_holds_every_tracked_file_and_no_other(wheel: Path) -> None:
    tracked = {}
    for member in ["", *PROJECT["tool"]["uv"]["workspace"]["members"]]:
        source = ROOT / member / "src"
        listed = subprocess.run(
            ["git", "ls-files", "-z"], cwd=source, capture_output=True, check=True
        ).stdout
        tracked |= {name: source / name for name in listed.decode().split("\0") if name}
    with zipfile.ZipFile(wheel) as archive:
        names = {
            n
            for n in archive.namelist()
            if not n.endswith("/") and not n.split("/")[0].endswith(".dist-info")
        }
        assert names == set(tracked)
        assert [n for n in names if archive.read(n) != tracked[n].read_bytes()] == []


def test_the_page_and_the_skills_are_in_it(wheel: Path) -> None:
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
    assert "groundly_server/static/index.html" in names
    for skill in ("groundly-map", "groundly-questions", "groundly-grade"):
        assert f"groundly_contracts/skills/{skill}/SKILL.md" in names


def test_it_carries_the_license(wheel: Path) -> None:
    assert dist_info(wheel, "licenses/LICENSE") == (ROOT / "LICENSE").read_text("utf-8")


def test_it_has_the_command(wheel: Path) -> None:
    points = configparser.ConfigParser()
    points.read_string(dist_info(wheel, "entry_points.txt"))
    assert {s: dict(points[s]) for s in points.sections()} == {
        "console_scripts": {"groundly": "groundly_cli.app:main"}
    }


def test_it_requires_none_of_our_own_packages(metadata: Message) -> None:
    names = [Requirement(line).name for line in metadata.get_all("Requires-Dist", [])]
    assert names
    assert [n for n in names if n.startswith("groundly")] == []


@pytest.mark.parametrize("env", ENVIRONMENTS.values(), ids=ENVIRONMENTS)
def test_its_requirements_are_the_lockfiles(metadata: Message, env: dict[str, str]) -> None:
    assert wanted(metadata, env) == locked(LOCK, env)


def test_each_extra_is_the_lockfiles(metadata: Message) -> None:
    assert set(metadata.get_all("Provides-Extra", [])) == set(EXTRAS)
    for extra in EXTRAS:
        for env in ENVIRONMENTS.values():
            assert wanted(metadata, env, extra) == locked(LOCK, env, extra)


@pytest.mark.parametrize("minor", [11, 12, 13, 14])
def test_every_requirement_has_a_wheel_for_macos_14(metadata: Message, minor: int) -> None:
    env = environment(f"3.{minor}", MACOS, "23.0.0")
    required = {
        pin for extra in ("", *EXTRAS) for pin in wanted(metadata, env, extra).items()
    }  # a name and its version
    assert ("opencv-python", OPENCV_CHECKED) in required
    missing = []
    for name, version in sorted(required):
        if name == "opencv-python":
            continue
        (package,) = [p for p in LOCK["package"] if p["name"] == name and p["version"] == version]
        files = [w["url"].rsplit("/", 1)[1] for w in package.get("wheels", [])]
        if not any(fits_macos_14(f, minor) for f in files):
            missing.append(f"{name}=={version}")
    assert missing == []


def test_a_wheel_for_a_newer_macos_does_not_fit() -> None:
    assert not fits_macos_14("x-1-cp37-abi3-macosx_15_0_arm64.whl", 11)
    assert fits_macos_14("x-1-cp37-abi3-macosx_13_0_arm64.whl", 11)


@pytest.mark.parametrize(
    "change",
    [
        lambda pins: pins.pop("numpy"),
        lambda pins: pins.update(numpy="0"),
        lambda pins: pins.update({"one-more": "1"}),
    ],
    ids=["removed", "changed", "added"],
)
def test_a_difference_is_found(metadata: Message, change) -> None:
    env = ENVIRONMENTS["macos-3.14"]
    pins = wanted(metadata, env)
    change(pins)
    assert pins != locked(LOCK, env)


def test_an_extra_holds_only_what_it_adds() -> None:
    plain = ["a==1", "b==2 ; python_full_version < '3.12'"]
    assert added(plain, ["a==1", "b==2", "c==3"]) == ["b==2", "c==3"]
