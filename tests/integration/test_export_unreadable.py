"""Export of a course whose subject.db cannot be opened is refused by name."""

import contextlib
import os

import pytest

from tests.integration.test_practice_http import _course

ROUTE = "/api/subjects/demo/export"

pytestmark = pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0, reason="a mode locks no file here"
)


@contextlib.contextmanager
def _locked(path):
    path.chmod(0)
    try:
        yield
    finally:
        path.chmod(0o600)


@pytest.mark.parametrize(
    ("route", "cause"),
    [
        (f"{ROUTE}/info", "the course could not be read: EACCES"),
        (ROUTE, "the bundle could not be written: EACCES"),
    ],
)
async def test_an_export_names_a_subject_db_it_cannot_open(core, tmp_path, route, cause):
    home = tmp_path / "home"
    async with _course(core, tmp_path) as (_mcp, client, *_):
        with _locked(home / "subjects/demo/subject.db"):
            r = await client.get(route)
    assert r.status_code == 409, r.text
    assert cause in r.json()["detail"] and str(home) not in r.json()["detail"]
    assert list(home.glob("transfers/*")) == []
