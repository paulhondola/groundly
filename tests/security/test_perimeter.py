"""Ports v1's test_foreign_host_header_is_rejected and
test_start_app_mcp_refuses_foreign_host_and_origin."""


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
