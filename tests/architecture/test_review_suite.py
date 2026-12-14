from pathlib import Path
import tomllib

ROOT = Path(__file__).resolve().parents[2]
REVIEW = ROOT / "docs/agents/review"

ROLES = {f"{name}-reviewer" for name in (
    "correctness", "architecture", "security", "simplicity", "testing",
    "reliability", "performance", "grounding", "usability", "requirements",
)}

def test_review_briefs():
    assert {p.stem for p in (REVIEW / "roles").glob("*.md")} == ROLES
    protocol = (REVIEW / "protocol.md").read_text()
    for status in ("reviewed", "no applicable change", "partial", "failed"):
        assert status in protocol
    for role in ROLES:
        brief = (REVIEW / "roles" / f"{role}.md").read_text()
        for heading in ("## Checks", "## Optional guidance", "## Evidence"):
            assert heading in brief, role
        assert "docs/v1/" not in brief
