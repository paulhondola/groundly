"""A file's cause reaches the page and an agent: it never holds a path on this computer."""

import json
import sqlite3
from contextlib import closing

import pytest
from fastmcp import Client
from fastmcp.exceptions import ResourceError, ToolError
from mcp.shared.exceptions import MCPError

from tests.conftest import indexed
from tests.integration.test_current_files import (
    BASE,
    KEPT,
    get_page,
    write,
)

# A file that starts as each format does and is nothing of the kind, and what is wrong with it.
DAMAGED = {
    "slides.pdf": (b"%PDF-1.7\nnot a document", "PDFium: Data format error"),
    "photo.png": (b"not an image", "cannot identify image file"),
}


async def test_a_damaged_file_names_no_path(core, tmp_path):
    app, client = core
    folder = tmp_path / "my cours é" / "corpus"
    folder.mkdir(parents=True)
    write(folder / "notes.md", KEPT)
    await indexed(client, "demo", path=str(folder))
    async with Client(app.state.mcp) as mcp:
        for name, (data, _) in DAMAGED.items():
            (folder / name).write_bytes(data)
        job = await indexed(client, "demo")

        seen = {"job": [i for i in job["items"] if i["status"] == "failed"]}
        with closing(sqlite3.connect(tmp_path / "home/subjects/demo/subject.db")) as db:
            seen["stored"] = db.execute(
                "SELECT error FROM index_outcomes WHERE status = 'failed'"
            ).fetchall()
        seen["outline"] = (await client.get(f"{BASE}/outline")).json()["failed"]
        assert len(seen["job"]) == len(seen["stored"]) == len(seen["outline"]) == len(DAMAGED)
        for name, (_, wrong) in DAMAGED.items():
            uri = f"groundly://demo/corpus/{name}"
            refused = await get_page(client, f"corpus/{name}")
            assert refused.status_code == 409
            seen[name] = [refused.json()["detail"]]
            with pytest.raises(ToolError) as tool:
                await mcp.call_tool("get_page", {"uri": uri})
            with pytest.raises((MCPError, ResourceError)) as resource:
                await mcp.read_resource(uri)
            seen[name] += [str(tool.value), str(resource.value)]
            for text in seen[name]:
                assert f"corpus/{name} couldn't be read: parser failed" in text
                assert wrong in text

        # A row an earlier version stored, read back with the job's details.
        leaked = f"parser failed: {str(folder / 'slides.pdf')!r}"
        with closing(sqlite3.connect(tmp_path / "home/jobs.db")) as db, db:
            db.execute(
                "UPDATE job_items SET error = ? WHERE job_id = ? AND relative_path = 'slides.pdf'",
                (leaked, job["id"]),
            )
        old = (await client.get(f"/api/jobs/{job['id']}")).json()["items"]
        seen["old job"] = [i for i in old if i["relative_path"] == "slides.pdf"]
        assert seen["old job"][0]["error"].startswith("an earlier version")

    everything = json.dumps(seen, ensure_ascii=False)
    for root in (tmp_path, tmp_path.resolve()):
        assert str(root) not in everything
    for part in ("staging", "my cours", "/private/", "/var/", "\\\\"):
        assert part not in everything, everything
