import hashlib
from pathlib import Path

from groundly_contracts.rag import RagFile
from groundly_rag.staging import _lock_path, snapshot, workspace


def test_staging_reaps_abandoned_work_only(tmp_path: Path) -> None:
    root = tmp_path / "staging"
    abandoned = root / "op-abandoned"
    abandoned.mkdir(parents=True)
    abandoned_lock = _lock_path(abandoned)
    abandoned_lock.touch()
    (abandoned / "old.txt").write_bytes(b"old")

    payload = b"line\r\n\x1a\xff\x00\n"
    source = tmp_path / "source.txt"
    source.write_bytes(payload)
    file = RagFile(
        source="notes",
        relative_path=source.name,
        path=str(source),
        sha256=hashlib.sha256(payload).hexdigest(),
    )
    with workspace(root) as first, snapshot(file, first) as staged:
        assert not abandoned.exists()
        assert not abandoned_lock.exists()
        with workspace(root) as second:
            assert second.is_dir()
            assert staged.read_bytes() == payload
    assert list(root.iterdir()) == []
    assert source.read_bytes() == payload
