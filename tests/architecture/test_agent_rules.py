"""The agent rule files keep the v1 invariants the architecture spec carries over (§3)."""

from pathlib import Path

RULES = Path(__file__).parents[2] / ".claude" / "rules"


def test_rules_keep_local_exposure_and_code_question_invariants():
    text = (RULES / "architecture.md").read_text() + (
        RULES / "grounding-and-privacy.md"
    ).read_text()
    for phrase in (
        "binds 127.0.0.1",
        "0.0.0.0",
        "Host",
        "Origin",
        "per-socket perimeter",
        "Code questions",
    ):
        assert phrase in text, phrase
