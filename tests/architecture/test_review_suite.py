import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REVIEW = ROOT / "docs/agents/review"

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
    assert {p.stem for p in (REVIEW / "roles").glob("*.md")} == ROLES
    protocol = (REVIEW / "protocol.md").read_text()
    for status in ("reviewed", "no applicable change", "partial", "failed"):
        assert status in protocol
    for role in ROLES:
        brief = (REVIEW / "roles" / f"{role}.md").read_text()
        for heading in ("## Checks", "## Optional guidance", "## Evidence"):
            assert heading in brief, role
        assert "docs/v1/" not in brief


def test_review_registrations():
    for role in ROLES:
        codex = tomllib.loads((ROOT / f".codex/agents/{role}.toml").read_text())
        claude = (ROOT / f".claude/agents/{role}.md").read_text()
        _, meta, body = claude.split("---", 2)
        assert codex["name"] == role
        assert f"name: {role}" in meta.splitlines()
        for prompt in (codex["developer_instructions"], body):
            assert "docs/agents/review/protocol.md" in prompt
            assert f"docs/agents/review/roles/{role}.md" in prompt


def test_retired_reviewer_names():
    paths = [ROOT / "AGENTS.md", ROOT / "CLAUDE.md"]
    for host in (".claude", ".agents"):
        paths.append(ROOT / host / "skills/implement-uc/SKILL.md")
    for old in ("adversarial-reviewer", "spec-guardian", "performance-specialist"):
        assert not (ROOT / f".claude/agents/{old}.md").exists()
        assert not (ROOT / f".codex/agents/{old}.toml").exists()
        assert all(old not in path.read_text() for path in paths)


def test_review_entry_points():
    for host in (".agents", ".claude"):
        entry = (ROOT / host / "skills/review/SKILL.md").read_text()
        assert "name: review" in entry.split("---", 2)[1].splitlines()
        assert "docs/agents/review/orchestrator.md" in entry
    procedure = (REVIEW / "orchestrator.md").read_text()
    assert "docs/agents/review/protocol.md" in procedure
    assert all(role in procedure for role in ROLES)
    for verdict in ("Block", "Incomplete", "Ready with advice", "Ready"):
        assert f"**{verdict}**" in procedure


def test_shadowed_command_fallback():
    fallback = "follow `docs/agents/review/orchestrator.md` and dispatch all ten"
    for path in (ROOT / "AGENTS.md", REVIEW / "smoke.md"):
        assert fallback in path.read_text()
