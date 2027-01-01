from tests.worker import no_agents

"""Ports v1's test_foreign_host_header_is_rejected and
test_start_app_mcp_refuses_foreign_host_and_origin."""

import json
import sqlite3
import sys
from pathlib import Path

import httpx
import pytest
from groundly_server.app import build_app
from groundly_server.infra.rag import RAG_PROTOCOL
from groundly_server.infra.supervisor import Supervisor
from groundly_server.settings import Settings

from tests.conftest import indexed, running, wait_job
from tests.server.bundles import sound_bundle


async def test_foreign_host_header_is_rejected(core):
    _app, client = core
    r = await client.get("/api/status", headers={"Host": "evil.example:8765"})
    assert r.status_code == 400


async def test_mcp_refuses_foreign_host_and_origin(core):
    _app, client = core
    r = await client.post("/mcp/", headers={"Host": "evil.example"}, json={})
    assert r.status_code == 400
    r = await client.post("/mcp/", headers={"Origin": "http://evil.example"}, json={})
    assert r.status_code == 403


async def test_a_post_that_is_not_json_is_refused(core):
    _app, client = core
    r = await client.post(
        "/api/subjects/demo/index",
        content="path=/x",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert r.status_code == 415


@pytest.mark.parametrize("site", ["cross-site", "same-site", "bogus"])
async def test_a_cross_site_api_get_is_refused(core, site):
    _app, client = core
    r = await client.get("/api/status", headers={"Sec-Fetch-Site": site})
    assert (r.status_code, r.json()["detail"]) == (403, "cross-site request")


async def test_a_cross_site_api_get_never_starts_rag(tmp_path):
    stub = Path(__file__).parents[1] / "server" / "stub_service.py"
    sup = Supervisor(
        protocol=RAG_PROTOCOL,
        argv=[sys.executable, str(stub)],
        env={},
        log_path=tmp_path / "rag.log",
    )
    app = build_app(Settings(home=tmp_path / "home", port=8765), sup, *no_agents())
    try:
        async with (
            running(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
            ) as client,
        ):
            for path in ("/api/models", "/api/subjects/demo/search?q=x"):
                r = await client.get(path, headers={"Sec-Fetch-Site": "cross-site"})
                assert (r.status_code, r.json()["detail"]) == (403, "cross-site request")
                assert sup.state.state == "stopped"
                assert sup.state.pid is None
    finally:
        await sup.shutdown()


@pytest.mark.parametrize(
    "headers",
    [{}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}],
)
async def test_own_page_cli_and_relay_requests_pass(core, headers):
    _app, client = core
    assert (await client.get("/api/status", headers=headers)).status_code == 200


async def test_cache_perimeter_enforces_origin_json_and_cross_site(core):
    _app, client = core
    r = await client.post(
        "/api/cache/clear",
        content="subject=demo",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert r.status_code == 415
    r = await client.post(
        "/api/cache/clear",
        json={"subject": "demo"},
        headers={"Origin": "http://evil.example"},
    )
    assert r.status_code == 403
    r = await client.get("/api/cache", headers={"Sec-Fetch-Site": "cross-site"})
    assert (r.status_code, r.json()["detail"]) == (403, "cross-site request")


async def test_rag_cache_routes_require_bearer_token(tmp_path):
    from groundly_rag.app import create_app

    rag = create_app(token="secret-token", home=tmp_path / "home")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(rag), base_url="http://127.0.0.1"
    ) as client:
        for path in ("/cache/list", "/cache/clear"):
            no_auth = await client.post(path, json={"subjects": []})
            assert no_auth.status_code == 401
            bad_auth = await client.post(
                path,
                json={"subjects": []},
                headers={"Authorization": "Bearer wrong-token"},
            )
            assert bad_auth.status_code == 401


async def test_the_pages_own_writes_need_its_origin(core, tmp_path):
    from tests.integration.test_practice_http import _course, _draw

    async with _course(core, tmp_path) as (_mcp, client, topic_id, ids):
        drawn = await _draw(client, topic=topic_id, n=5)
        writes = [
            (
                f"/api/subjects/demo/questions/{ids[0]}/check",
                {"bank": drawn["bank"], "selected": [0]},
            ),
            (
                "/api/subjects/demo/attempts",
                {
                    "token": "perimeter-tab",
                    "bank": drawn["bank"],
                    "topic_id": topic_id,
                    "answers": [{"question_id": ids[0], "selected": [0]}],
                },
            ),
        ]
        for path, body in writes:
            for headers in ({}, {"Origin": "http://evil.example"}, {"Origin": "null"}):
                assert (await client.post(path, json=body, headers=headers)).status_code == 403
            form = {
                "Content-Type": "application/x-www-form-urlencoded",
                "Origin": "http://127.0.0.1:8765",
            }
            assert (await client.post(path, content="a=b", headers=form)).status_code == 415
        assert not list((tmp_path / "home").rglob("progress.db"))
        assert (await client.get("/api/subjects/demo/attempts")).json()["attempts"] == []
        for idx, host in enumerate(("127.0.0.1", "localhost", "groundly.localhost")):
            for path, body in writes:
                payload = {**body, "token": f"perimeter-{idx}"} if "token" in body else body
                r = await client.post(path, json=payload, headers={"Origin": f"http://{host}:8765"})
                assert r.status_code == 200, (host, path, r.text)


async def test_the_clis_writes_need_no_origin(core):
    _app, client = core
    r = await client.post("/api/subjects/demo/title", json={"title": "x"})
    assert r.status_code == 404 and r.json()["detail"] != "this route is for the page"


@pytest.mark.parametrize("route", ["export", "export/info"])
async def test_the_export_routes_refuse_a_cross_site_get_and_a_foreign_host(core, route):
    _app, client = core
    path = f"/api/subjects/demo/{route}"
    r = await client.get(path, headers={"Sec-Fetch-Site": "cross-site"})
    assert (r.status_code, r.json()["detail"]) == (403, "cross-site request")
    r = await client.get(path, headers={"Host": "evil.example:8765"})
    assert r.status_code == 400
    # Both refusals come before routing, so also show that the route is there to be guarded.
    r = await client.get(path)
    assert r.status_code == 404 and r.json()["detail"].startswith("no subject named demo")


@pytest.mark.parametrize("route", ["/api/import/info", "/api/import"])
async def test_the_import_routes_refuse_a_foreign_origin_and_a_form_body(core, tmp_path, route):
    _app, client = core
    body = {"path": str(sound_bundle(tmp_path))}
    for origin in ("http://evil.example", "null"):
        r = await client.post(route, json=body, headers={"Origin": origin})
        assert (r.status_code, r.json()["detail"]) == (403, "foreign origin")
    for ctype in ("application/x-www-form-urlencoded", "multipart/form-data", "text/plain"):
        r = await client.post(route, content=json.dumps(body), headers={"Content-Type": ctype})
        assert r.status_code == 415, ctype
    assert (await client.get("/api/jobs")).json()["jobs"] == []
    # The same body as the CLI sends it, with no Origin, is served: the route is there to guard.
    r = await client.post(route, json=body)
    assert r.status_code in (200, 202), r.text
    if route == "/api/import":
        await wait_job(client, r.json()["id"])


async def test_the_index_routes_refuse_foreign_requests(core, tmp_path):
    _app, client = core
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "a.md").write_text("# A\n\nContent for two indexes.\n")
    assert (await indexed(client, "demo", path=str(folder)))["state"] == "succeeded"
    assert (await indexed(client, "demo", index="fixed"))["state"] == "succeeded"

    subject = tmp_path / "home/subjects/demo"
    fixed_dir = subject / "representations/fixed"

    def table_rows() -> list[tuple[str, str, int]]:
        with sqlite3.connect(subject / "subject.db") as conn:
            return conn.execute("SELECT name, title, active FROM indexes ORDER BY name").fetchall()

    before_rows = table_rows()
    before_files = sorted(p.relative_to(fixed_dir).as_posix() for p in fixed_dir.rglob("*"))

    for route in (
        "/api/subjects/demo/indexes/fixed/use",
        "/api/subjects/demo/indexes/fixed/delete",
    ):
        r = await client.post(route, json={}, headers={"Host": "evil.example:8765"})
        assert r.status_code == 400
        for origin in ("http://evil.example", "null"):
            r = await client.post(route, json={}, headers={"Origin": origin})
            assert (r.status_code, r.json()["detail"]) == (403, "foreign origin")
        for ctype in ("application/x-www-form-urlencoded", "multipart/form-data", "text/plain"):
            r = await client.post(route, content="{}", headers={"Content-Type": ctype})
            assert r.status_code == 415, ctype

    assert table_rows() == before_rows
    assert sorted(p.relative_to(fixed_dir).as_posix() for p in fixed_dir.rglob("*")) == before_files

    # The CLI sends no Origin: both routes exist and work when the request is valid.
    used = await client.post("/api/subjects/demo/indexes/fixed/use", json={})
    assert used.status_code == 200 and used.json()["active"] is True
    deleted = await client.post("/api/subjects/demo/indexes/default/delete", json={})
    assert deleted.status_code == 200 and [i["name"] for i in deleted.json()["items"]] == ["fixed"]


async def test_the_backup_routes_refuse_foreign_requests(core, tmp_path):
    _app, client = core
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "a.md").write_text("# A\n\nContent to back up.\n")
    assert (await indexed(client, "demo", path=str(folder)))["state"] == "succeeded"
    drive = tmp_path / "drive"
    bodies = {
        "/api/backup": {"folder": str(drive)},
        "/api/restore/info": {"folder": str(drive)},
        "/api/restore": {
            "folder": str(drive),
            "courses": [{"subject": "demo", "digest": "0" * 64}],
        },
    }
    before = (await client.get("/api/jobs", params={"backups": "true"})).json()
    for route, body in bodies.items():
        r = await client.post(route, json=body, headers={"Host": "evil.example:8765"})
        assert r.status_code == 400, route
        for origin in ("http://evil.example", "null"):
            r = await client.post(route, json=body, headers={"Origin": origin})
            assert (r.status_code, r.json()["detail"]) == (403, "foreign origin")
        for ctype in ("application/x-www-form-urlencoded", "multipart/form-data", "text/plain"):
            r = await client.post(route, content=json.dumps(body), headers={"Content-Type": ctype})
            assert r.status_code == 415, ctype
    assert not drive.exists()
    assert (await client.get("/api/jobs", params={"backups": "true"})).json() == before

    # The CLI sends no Origin: the routes are there to be guarded.
    made = await client.post("/api/backup", json=bodies["/api/backup"])
    assert made.status_code == 200, made.text
    await wait_job(client, made.json()["courses"][0]["job"]["id"])
    assert (await client.post("/api/restore/info", json=bodies["/api/restore/info"])).is_success
    assert (await client.post("/api/restore", json=bodies["/api/restore"])).status_code == 202


async def test_preparing_an_export_needs_the_pages_origin(core, tmp_path):
    from tests.integration.test_practice_http import ORIGIN, _course

    async with _course(core, tmp_path) as (_mcp, client, *_):
        path = "/api/subjects/demo/export"
        for headers, detail in (
            ({}, "this route is for the page"),
            ({"Origin": "http://evil.example"}, "foreign origin"),
            ({"Origin": "null"}, "foreign origin"),
        ):
            r = await client.post(path, json={}, headers=headers)
            assert (r.status_code, r.json()["detail"]) == (403, detail)
            assert not list((tmp_path / "home/transfers").glob("*"))
        form = {"Content-Type": "application/x-www-form-urlencoded", **ORIGIN}
        r = await client.post(path, content="parts=index", headers=form)
        assert r.status_code == 415
        assert not list((tmp_path / "home/transfers").glob("*"))
        r = await client.post(path, json={}, headers=ORIGIN)
        assert r.status_code == 200, r.text


async def test_another_site_cannot_take_a_prepared_export(core, tmp_path):
    from tests.integration.test_practice_http import ORIGIN, _course

    async with _course(core, tmp_path) as (_mcp, client, *_):
        r = await client.post("/api/subjects/demo/export", json={}, headers=ORIGIN)
        assert r.status_code == 200, r.text
        path = f"/api/exports/{r.json()['id']}"
        for headers, status in (
            ({"Sec-Fetch-Site": "cross-site"}, 403),
            ({"Origin": "http://evil.example"}, 403),
            ({"Host": "evil.example:8765"}, 400),
        ):
            assert (await client.get(path, headers=headers)).status_code == status
        got = await client.get(path, headers={"Sec-Fetch-Site": "same-origin"})
        assert got.status_code == 200 and len(got.content) == r.json()["size"]
