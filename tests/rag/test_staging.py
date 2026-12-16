import errno
import hashlib
import os
import sys
from pathlib import Path

import pytest
from groundly_contracts.rag import RagFile
from groundly_rag.extraction_cache_windows import create_private_dir
from groundly_rag.staging import (
    _lock_path,
    open_regular_readonly,
    private_subdirectory,
    snapshot,
    workspace,
)


def test_staging_reaps_abandoned_work_only(tmp_path: Path) -> None:
    root = tmp_path / "staging"
    if sys.platform == "win32":
        create_private_dir(root)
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


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows filesystem ACLs")
def test_windows_staging_rejects_non_private_directory(tmp_path: Path) -> None:
    root = tmp_path / "staging"
    root.mkdir()
    with pytest.raises(PermissionError, match="storage directory is not private"), workspace(root):
        pytest.fail("staging accepted an inherited ACL")
    assert list(root.iterdir()) == []


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows reparse points")
def test_windows_staged_output_does_not_follow_symlink(tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"private")

    with workspace(tmp_path / "staging") as work:
        output = private_subdirectory(work, prefix="r-") / "output.jsonl"
        # Also exercise a checked open on an ordinary file.
        output.write_bytes(b"pages")
        with open_regular_readonly(output) as stream:
            assert stream.read() == b"pages"
        output.unlink()
        try:
            os.symlink(outside, output)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                pytest.skip("symlink creation requires Developer Mode or an elevated account")
            raise
        with pytest.raises(OSError) as exc_info:
            open_regular_readonly(output)
        assert exc_info.value.errno == errno.ELOOP
    assert outside.read_bytes() == b"private"
