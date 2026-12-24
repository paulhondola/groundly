"""Index runs in tests share one docling process, except where a test needs its own."""

import groundly_rag.app as rag_app
import pytest
from groundly_rag.extraction.extract import SubprocessExtractor

from tests.conftest import indexed


async def _index(client, folder, name: str) -> None:
    (folder / f"{name}.md").write_text(f"# {name}\n\nA circular wait is a condition of deadlock.\n")
    job = await indexed(client, "demo", path=str(folder))
    # A job succeeds even when every file in it fails.
    files = {f["relative_path"]: f["status"] for f in job["items"]}
    assert files[f"{name}.md"] == "indexed", job


async def test_two_index_runs_share_a_process_and_a_dead_one_is_replaced(
    core, tmp_path, shared_extractors
):
    _, client = core
    folder = tmp_path / "course"
    folder.mkdir()
    await _index(client, folder, "first")
    (shared,) = shared_extractors.values()
    first = shared._proc
    await _index(client, folder, "second")
    assert shared._proc is first and first.poll() is None

    first.kill()
    first.wait()
    await _index(client, folder, "third")
    assert shared._proc is not first and shared._proc.poll() is None


def test_undo_keeps_the_shared_process(monkeypatch):
    monkeypatch.undo()
    assert rag_app.SubprocessExtractor is not SubprocessExtractor


@pytest.mark.slow
def test_a_slow_test_starts_its_own():
    assert rag_app.SubprocessExtractor is SubprocessExtractor
