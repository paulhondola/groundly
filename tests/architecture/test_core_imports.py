import hashlib
import subprocess
import sys
import textwrap


def test_core_serves_index_search_and_page_without_loading_any_model_stack(tmp_path):
    (tmp_path / "corpus").mkdir()
    (tmp_path / "corpus" / "a.pdf").write_bytes(b"%PDF-1.4")
    sha = hashlib.sha256(b"%PDF-1.4").hexdigest()
    code = textwrap.dedent(f"""
        import asyncio, sys, httpx
        from contextlib import asynccontextmanager
        from pathlib import Path
        from groundly_server.app import build_app
        from groundly_server.settings import Settings
        from tests.worker import no_agents
        class _Worker:
            def __init__(self, client):
                self._client = client
                self.on_idle = None
            @property
            def state(self):
                from groundly_server.modules.system import WorkerState
                return WorkerState("running", None, None)
            @asynccontextmanager
            async def use(self, _work):
                yield self._client
            async def health(self):
                return None
            async def stop_if_idle(self):
                return False
            async def unload(self):
                return False
        def rag(request):
            if request.url.path == "/index":
                return httpx.Response(200, content='{{"source": "corpus", '
                    '"relative_path": "a.pdf", '
                    '"status": "indexed", "pages": 1, "chunks": 1, "error": null, '
                    '"sha256": "{sha}"}}\\n'
                    '{{"done": true, "cancelled": false}}\\n')
            if request.url.path == "/indexed":
                return httpx.Response(200, json={{"title": "Standard", "files": []}})
            if request.url.path == "/models/install":
                return httpx.Response(200, json={{"models": [], "disk": 0}})
            if request.url.path == "/page":
                return httpx.Response(200, json={{"chunks": [{{"page": 1, "heading_path": None,
                    "text": "passage", "sha256": "{sha}", "handle": "a1a1a1a1a1a1a1a1"}}]}})
            return httpx.Response(200, json={{"hits": [], "settings": {{"profile": "rrf",
                "channels": ["dense"], "depth": 50, "fusion": "rrf", "rerank_pool": 12}}}})
        async def main():
            home = Path({str(tmp_path / "home")!r})
            corpus = {str(tmp_path / "corpus")!r}
            client = httpx.AsyncClient(transport=httpx.MockTransport(rag), base_url="http://rag")
            app = build_app(Settings(home=home, port=8765), _Worker(client), *no_agents())
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app),
                                             base_url="http://127.0.0.1:8765") as c:
                    r = await c.post("/api/subjects/demo/index", json={{"path": corpus}})
                    assert r.status_code == 202, r.text
                    while r.json()["state"] not in ("succeeded", "failed", "interrupted"):
                        await asyncio.sleep(0.01)
                        r = await c.get(f"/api/jobs/{{r.json()['id']}}")
                    assert r.json()["state"] == "succeeded", r.text
                    r = await c.get("/api/subjects/demo/search", params={{"q": "x"}})
                    assert r.status_code == 200, r.text
                    uri = "groundly://demo/corpus/a.pdf#page=1"
                    r = await c.get("/api/page", params={{"uri": uri}})
                    assert r.status_code == 200 and r.json()["chunks"][0]["uri"] == uri
        asyncio.run(main())
        print(sorted(m for m in ("torch", "docling", "FlagEmbedding", "transformers", "mlx",
                                 "mlx_vlm", "mineru_vl_utils", "groundly_rag")
                     if m in sys.modules))
    """)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip().splitlines()[-1] == "[]"
