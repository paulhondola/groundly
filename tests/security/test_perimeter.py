"""Ports v1's test_foreign_host_header_is_rejected and
test_start_app_mcp_refuses_foreign_host_and_origin."""

import pytest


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


@pytest.mark.parametrize(
    "headers",
    [{}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}],
)
async def test_own_page_cli_and_relay_requests_pass(core, headers):
    _app, client = core
    assert (await client.get("/api/status", headers=headers)).status_code == 200
