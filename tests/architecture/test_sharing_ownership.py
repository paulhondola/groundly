"""`sharing` holds no SQL and names no database file: each owner reads and writes its own rows."""

import shutil
from pathlib import Path

SHARING = Path(__file__).parents[2] / "apps/server/src/groundly_server/modules/sharing"
FORBIDDEN = (
    "subject.db",
    "index.db",
    "progress.db",
    "sqlalchemy",
    "sqlite",
    "infra.subject_db",
    "infra.progress_db",
    "modules.practice",
)


def _offenders(root: Path) -> list[tuple[str, str]]:
    return [
        (f.name, word)
        for f in sorted(root.rglob("*.py"))
        for word in FORBIDDEN
        if word in f.read_text().lower()
    ]


def test_sharing_never_names_a_database():
    assert list(SHARING.rglob("*.py"))
    assert _offenders(SHARING) == []


def test_the_check_sees_a_planted_name(tmp_path):
    shutil.copytree(SHARING, tmp_path / "sharing")
    (tmp_path / "sharing/_probe.py").write_text('PATH = "progress.db"\n')
    assert _offenders(tmp_path / "sharing") == [("_probe.py", "progress.db")]
