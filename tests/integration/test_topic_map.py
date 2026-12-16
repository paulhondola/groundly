"""A map submitted through the mediator against a real index, read back over HTTP."""

import shutil
from pathlib import Path

from groundly_server.infra.workers import RagUnavailable
from groundly_server.modules.grounding import SubmitTree, TopicDraft
from mediary import Mediator

from tests.conftest import indexed
from tests.worker import FixedWorker

PDF = Path(__file__).parents[1] / "fixtures/corpus/Lectures/01-processes.pdf"


async def _submit(app, subject, *tree):
    async with app.state.dishka_container() as req:
        mediator = await req.get(Mediator)
        return await mediator.send(SubmitTree(subject, tree))


async def test_a_submitted_map_is_read_back_with_passages_that_resolve(core, tmp_path, monkeypatch):
    app, client = core
    folder = tmp_path / "corpus"
    folder.mkdir()
    shutil.copy(PDF, folder / PDF.name)
    await indexed(client, "demo", path=str(folder))

    unmapped = await client.get("/api/subjects/demo/tree")
    assert unmapped.status_code == 200, unmapped.text
    assert unmapped.json() == {"subject": "demo", "topics": []}
    assert (await client.get("/api/subjects/nope/tree")).status_code == 404

    # The stub reranker scores 1.0 only when the passage holds every word of the topic.
    found = await client.get("/api/subjects/demo/search", params={"q": "circular wait deadlock"})
    words = found.json()["hits"][0]["text"].split()
    topic = TopicDraft(" ".join(words[:3]), " ".join(words[:12]))

    rejected = await _submit(app, "demo", topic, TopicDraft("Volcanoes", "magma eruption"))
    assert not rejected.accepted
    assert [r.path for r in rejected.rejections] == [["Volcanoes"]]
    assert (await client.get("/api/subjects/demo/tree")).json()["topics"] == []

    result = await _submit(app, "demo", topic)
    assert result.accepted, result.rejections

    def unreachable(self, work):
        raise RagUnavailable()

    with monkeypatch.context() as patch:
        patch.setattr(FixedWorker, "use", unreachable)
        tree = await client.get("/api/subjects/demo/tree")
    assert tree.status_code == 200, tree.text
    (node,) = tree.json()["topics"]
    assert (node["title"], node["source_changed"]) == (topic.title, False)
    source = node["sources"][0]
    assert source["uri"].startswith("groundly://demo/corpus/01-processes.pdf#page=")
    page = await client.get("/api/page", params={"uri": source["uri"]})
    assert page.status_code == 200, page.text
    assert source["text"] in [chunk["text"] for chunk in page.json()["chunks"]]


def test_a_map_refused_at_commit_is_a_conflict():
    from groundly_server.hosts.api import _STATUS
    from groundly_server.modules.grounding import MapChanged, MaterialChanged

    assert _STATUS[MapChanged] == _STATUS[MaterialChanged] == 409
