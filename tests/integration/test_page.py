async def test_the_page_and_its_deep_links_serve_the_spa(core):
    _app, client = core
    for path in ("/", "/s/demo"):
        r = await client.get(path)
        assert r.status_code == 200 and "<div" in r.text and "groundly" in r.text.lower()
    assert (await client.get("/api/nope")).status_code == 404


def test_the_committed_build_lists_subjects_route():
    import re
    from pathlib import Path

    import groundly_server

    static = Path(groundly_server.__file__).parent / "static" / "_app"
    # the bare list path, not the per-subject search route that shares its prefix
    assert any(re.search(r'["`]/api/subjects["`]', p.read_text()) for p in static.rglob("*.js"))


def test_the_committed_build_uses_the_jobs_routes():
    from pathlib import Path

    import groundly_server

    static = Path(groundly_server.__file__).parent / "static" / "_app"
    assert any("/api/jobs" in p.read_text() for p in static.rglob("*.js"))
