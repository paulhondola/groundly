async def test_the_page_and_its_deep_links_serve_the_spa(core):
    _app, client = core
    for path in ("/", "/s/demo"):
        r = await client.get(path)
        assert r.status_code == 200 and "<div" in r.text and "groundly" in r.text.lower()
    assert (await client.get("/api/nope")).status_code == 404
