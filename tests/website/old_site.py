"""The hand-written site, as it was before the port."""

import io
import subprocess
import tarfile
from pathlib import Path

OLD = "a21feea"
ROOT = Path(__file__).parents[2]


def old_site(folder: Path) -> Path:
    """Unpack the old site into `folder` and return its `website/`."""
    archive = subprocess.run(
        ["git", "archive", OLD, "website"], cwd=ROOT, check=True, capture_output=True
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(folder, filter="data")
    return folder / "website"
