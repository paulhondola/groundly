"""The links a launch asks for in its run's folder, made by the service and held by the real
`sandbox-exec`."""

import sys
import tempfile
from pathlib import Path

import psutil
import pytest

from tests.sandbox.test_seatbelt import finish, launch, sandbox, status

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(sys.platform != "darwin", reason="Seatbelt is macOS only"),
]


@pytest.fixture
def home(tmp_path) -> Path:
    """A stand-in for the student's home, which the profile closes."""
    path = tmp_path.resolve() / "home"
    path.mkdir()
    return path


@pytest.fixture
def temp(tmp_path, monkeypatch) -> Path:
    """Where the runs' folders are made, so that only this test's runs are seen there."""
    path = tmp_path.resolve() / "temp"
    path.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(path))
    return path


def everything(folder: Path) -> dict[str, str | None]:
    return {
        str(path.relative_to(folder)): path.read_text() if path.is_file() else None
        for path in folder.rglob("*")
    }


async def refused(client, **fields) -> str:
    """The cause of a launch that starts nothing."""
    before = psutil.Process().children()
    body = {"argv": ["/bin/sleep", "60"], "env": {}, "read": [], "write": [], "deny": []} | fields
    r = await client.post("/sandboxes", json=body)
    assert r.status_code == 422, r.text
    assert (await client.get("/health")).json()["working"] == []
    assert psutil.Process().children() == before
    return r.json()["detail"]


async def test_a_link_is_read_and_not_written(home):
    signin = home / ".codex" / "auth.json"
    signin.parent.mkdir()
    signin.write_text("mine")
    script = "; ".join(
        [
            "cat codex/auth.json",
            "echo",
            status("echo x > codex/auth.json"),
            status(f"touch '{signin.parent}/new'"),
        ]
    )
    async with sandbox(home=home) as client:
        run = await launch(
            client,
            ["/bin/sh", "-c", script],
            read=[str(signin)],
            links={"codex/auth.json": str(signin)},
        )
        assert (await finish(client, run)).split() == ["mine", "1", "1"]
    assert everything(signin.parent) == {"auth.json": "mine"}


async def test_the_end_of_a_run_keeps_what_a_link_leads_to(home, temp):
    kept = home / "kept"
    kept.mkdir()
    (kept / "file").write_text("mine")
    async with sandbox(home=home) as client:
        run = await launch(client, ["/bin/sleep", "60"], read=[str(kept)], links={"a/b": str(kept)})
        assert (Path(run.folder) / "a" / "b" / "file").read_text() == "mine"
        assert (await client.delete(f"/sandboxes/{run.id}")).status_code == 204
    assert list(temp.iterdir()) == []
    assert everything(kept) == {"file": "mine"}


async def test_a_refused_link_starts_nothing(home, temp):
    async with sandbox(home=home) as client:
        cause = await refused(client, links={"../x": str(home / "file")})
    assert cause == "../x: a link's name must lie in the run's folder"
    assert list(temp.iterdir()) == []


@pytest.mark.parametrize("behind", ["a/b", "a/b/c"])
@pytest.mark.parametrize("first", [True, False], ids=["link-first", "link-last"])
async def test_a_link_behind_another_in_a_different_case_is_refused(home, temp, behind, first):
    if not Path(str(home).upper()).exists():
        pytest.skip("this volume is case-sensitive")
    course = home / "course"
    course.mkdir()
    (course / "notes").write_text("mine")
    names = ["A", behind] if first else [behind, "A"]
    async with sandbox(home=home) as client:
        cause = await refused(client, read=[str(course)], links=dict.fromkeys(names, str(course)))
    assert cause == f"{names[1]}: a link may not lie behind another link"
    assert list(temp.iterdir()) == []
    assert everything(course) == {"notes": "mine"}
