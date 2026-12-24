"""Index runs in tests share one docling process, except where a test needs its own."""

import groundly_rag.app as rag_app
import pytest
from groundly_rag.extraction.extract import SubprocessExtractor

from tests.conftest import indexed


async def _index(client, folder, name: str) -> dict:
    (folder / f"{name}.md").write_text(f"# {name}\n\nA circular wait is a condition of deadlock.\n")
    return await indexed(client, "demo", path=str(folder))


async def test_two_index_runs_share_a_process_and_a_dead_one_is_replaced(
    core, tmp_path, shared_extractors
):
    _, client = core
    folder = tmp_path / "course"
    folder.mkdir()
    assert (await _index(client, folder, "first"))["state"] == "succeeded"
    (shared,) = shared_extractors.values()
    first = shared._proc
    assert (await _index(client, folder, "second"))["state"] == "succeeded"
    assert shared._proc is first and first.poll() is None

    first.kill()
    first.wait()
    assert (await _index(client, folder, "third"))["state"] == "succeeded"
    assert shared._proc is not first and shared._proc.poll() is None


def test_undo_keeps_the_shared_process(monkeypatch):
    monkeypatch.undo()
    assert rag_app.SubprocessExtractor is not SubprocessExtractor


@pytest.mark.slow
def test_a_slow_test_starts_its_own():
    assert rag_app.SubprocessExtractor is SubprocessExtractor
