async def test_the_page_and_its_deep_links_serve_the_spa(core):
    _app, client = core
    for path in ("/", "/settings", "/s/demo", "/s/demo/test", "/s/demo/attempts/1"):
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


async def test_the_subject_page_deep_link_serves_the_spa(core):
    from pathlib import Path

    import groundly_server

    _app, client = core
    index = (Path(groundly_server.__file__).parent / "static" / "index.html").read_text()
    r = await client.get("/s/demo")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.text == index


def test_the_committed_build_uses_the_subject_outline_and_material_routes():
    from pathlib import Path

    import groundly_server

    static = Path(groundly_server.__file__).parent / "static" / "_app"
    bundle = "\n".join(p.read_text() for p in static.rglob("*.js"))
    assert "/api/subjects/{subject}/outline" in bundle
    assert "/materials/" in bundle
    assert "#page=" in bundle
    assert "data-sveltekit-reload" in bundle


def test_the_committed_build_uses_the_tree_route():
    from pathlib import Path

    import groundly_server

    static = Path(groundly_server.__file__).parent / "static" / "_app"
    bundle = "\n".join(p.read_text() for p in static.rglob("*.js"))
    assert "/api/subjects/{subject}/tree" in bundle
    assert "groundly skill install" in bundle
    assert "?tab=material" in bundle


def test_the_committed_build_has_the_sidebar():
    from pathlib import Path

    import groundly_server

    static = Path(groundly_server.__file__).parent / "static" / "_app"
    bundle = "\n".join(p.read_text() for p in static.rglob("*.js"))
    assert "/api/progress" in bundle
    assert "groundly index <name> <folder>" in bundle
