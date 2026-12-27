"""progress.db belongs to `practice`; subject.db and `grounding` stay out of each other's way."""

import re
from pathlib import Path

SERVER = Path(__file__).parents[2] / "apps/server/src/groundly_server"
PRACTICE = SERVER / "modules" / "practice"
SUBJECT_TABLES = (
    "subject",
    "materials",
    "index_outcomes",
    "topics",
    "evidence",
    "evidence_confirmations",
    "evidence_handles",
    "topic_evidence",
    "questions",
    "question_options",
    "question_evidence",
)
RAW_SQL = re.compile(
    r"\b(FROM|JOIN|INTO|UPDATE)\s+[\"`\[]?(" + "|".join(SUBJECT_TABLES) + r")\b", re.IGNORECASE
)


def _importers(root: Path, module: str) -> set[Path]:
    pattern = re.compile(
        rf"^\s*(from|import)\s+groundly_server\.{re.escape(module)}\b", re.MULTILINE
    )
    return {f for f in root.rglob("*.py") if pattern.search(f.read_text())}


def test_only_practices_adapter_uses_progress_db():
    found = _importers(SERVER, "infra.progress_db")
    allowed = {SERVER / "container.py", *PRACTICE.rglob("adapters.py")}
    assert PRACTICE / "adapters.py" in found
    assert found <= allowed, sorted(str(f) for f in found - allowed)


def test_practice_never_touches_subject_db():
    files = sorted(PRACTICE.rglob("*.py"))
    assert not _importers(PRACTICE, "infra.subject_db")
    assert not [f.name for f in files if RAW_SQL.search(f.read_text())]


def test_grounding_never_imports_practice():
    assert not _importers(SERVER / "modules" / "grounding", "modules.practice")
