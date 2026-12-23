from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REVIEW = ROOT / ".claude/skills/review"
AGENTS = ROOT / ".claude/agents"

ROLES = {
    f"{name}-reviewer"
    for name in (
        "correctness",
        "architecture",
        "security",
        "simplicity",
        "testing",
        "reliability",
        "performance",
        "grounding",
        "usability",
        "requirements",
    )
}


def test_review_briefs():
    assert {p.stem for p in AGENTS.glob("*-reviewer.md")} == ROLES
    protocol = (REVIEW / "protocol.md").read_text()
    for status in ("reviewed", "no applicable change", "partial", "failed"):
        assert status in protocol
    for role in ROLES:
        brief = (AGENTS / f"{role}.md").read_text()
        for heading in ("## Checks", "## Optional guidance", "## Evidence"):
            assert heading in brief, role
        assert "docs/v1/" not in brief


def test_review_registrations():
    for role in ROLES:
        _, meta, body = (AGENTS / f"{role}.md").read_text().split("---", 2)
        assert f"name: {role}" in meta.splitlines()
        # Without a model of its own, a reviewer runs on whatever the session uses.
        assert "model: opus" in meta.splitlines(), role
        assert ".claude/skills/review/protocol.md" in body


def test_retired_reviewer_names():
    paths = [ROOT / "AGENTS.md", ROOT / "CLAUDE.md"]
    paths.extend((ROOT / ".claude/skills").glob("*/SKILL.md"))
    for old in ("adversarial-reviewer", "spec-guardian", "performance-specialist"):
        assert not (ROOT / f".claude/agents/{old}.md").exists()
        assert all(old not in path.read_text() for path in paths)


def test_review_entry_points():
    procedure = (REVIEW / "SKILL.md").read_text()
    assert "name: review" in procedure.split("---", 2)[1].splitlines()
    assert ".claude/skills/review/protocol.md" in procedure
    assert all(role in procedure for role in ROLES)
    for verdict in ("Block", "Incomplete", "Ready with advice", "Ready"):
        assert f"**{verdict}**" in procedure


def test_shadowed_command_fallback():
    fallback = "follow `.claude/skills/review/SKILL.md` and dispatch all ten"
    for path in (ROOT / "AGENTS.md", REVIEW / "smoke.md"):
        assert fallback in path.read_text()
