"""Removing a subject deletes Groundly's own data only: a linked folder is never touched."""

import hashlib
import os
from pathlib import Path

from tests.conftest import indexed


def _tree_digest(root: Path) -> str:
    """Every path, kind, mode and content below `root`, symlinks read as links."""
    h = hashlib.sha256()
    for dirpath, dirnames, filenames in sorted(os.walk(root)):
        for name in sorted(dirnames + filenames):
            path = Path(dirpath) / name
            st = path.lstat()
            h.update(f"{path.relative_to(root)}\0{st.st_mode}\0".encode())
            if path.is_symlink():
                h.update(os.readlink(path).encode())
            elif path.is_file():
                h.update(path.read_bytes())
    return h.hexdigest()


async def test_remove_leaves_the_linked_folder_byte_identical(core, tmp_path):
    _app, client = core
    corpus = tmp_path / "corpus"
    (corpus / "Labs").mkdir(parents=True)
    (corpus / "Labs" / "README.md").write_text("# Shell\n\nfork and execvp.")
    (corpus / "notes.md").write_text("# Faults\n\nA page fault occurs.")
    (corpus / "link.md").symlink_to(corpus / "notes.md")
    assert (await indexed(client, "demo", path=str(corpus)))["state"] == "succeeded"
    before = _tree_digest(corpus)
    r = await client.post("/api/subjects/demo/remove", json={})
    assert r.status_code == 200
    assert _tree_digest(corpus) == before
    assert not (tmp_path / "home/subjects/demo").exists()


async def test_remove_refuses_names_that_leave_the_subjects_folder(core, tmp_path):
    _app, client = core
    (tmp_path / "home/subjects").mkdir()
    keep = tmp_path / "keep.txt"
    keep.write_text("x")
    for raw in ("%2E%2E", ".x", "a%20b"):
        r = await client.post(f"/api/subjects/{raw}/remove", json={})
        assert r.status_code == 422 and "invalid subject name" in r.json()["detail"], raw
    r = await client.post("/api/subjects/..%2F..%2Fx/remove", json={})
    assert r.status_code in (404, 422)
    assert keep.read_text() == "x" and (tmp_path / "home/subjects").is_dir()


async def test_remove_of_an_unknown_subject_is_named(core):
    _app, client = core
    r = await client.post("/api/subjects/demo/remove", json={})
    assert r.status_code == 404 and "no subject named demo" in r.json()["detail"]


async def test_remove_is_a_json_post(core):
    _app, client = core
    r = await client.get("/api/subjects/demo/remove")
    assert r.status_code in (404, 405)
    r = await client.post(
        "/api/subjects/demo/remove", content="", headers={"Content-Type": "text/plain"}
    )
    assert r.status_code == 415
