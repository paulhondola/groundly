from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENTS = ("implementer", "ci-fixer", "review-fixer")
STEPS = (
    "check-task",
    "check-fix",
    "task",
    "publish",
    "ci",
    "fix-ci",
    "review",
    "fix-review",
    "ready",
    "ask",
    "done",
)


def test_delivery_agents_cannot_delegate():
    for name in AGENTS:
        meta = (ROOT / f".claude/agents/{name}.md").read_text().split("---", 2)[1].splitlines()
        assert f"name: {name}" in meta
        assert "model: sonnet" in meta
        assert "disallowedTools: Agent" in meta


def test_deliver_is_started_by_a_person_and_handles_every_step():
    _, meta, body = (ROOT / ".claude/skills/deliver/SKILL.md").read_text().split("---", 2)
    assert "disable-model-invocation: true" in meta.splitlines()
    assert all(f"| `{step}` |" in body for step in STEPS)
    done = next(line for line in body.splitlines() if line.startswith("| `done` |"))
    assert "Auto-fix" in done


def test_phase_is_started_by_a_person_and_ends_where_deliver_begins():
    _, meta, body = (ROOT / ".claude/skills/phase/SKILL.md").read_text().split("---", 2)
    assert "disable-model-invocation: true" in meta.splitlines()
    assert "node factory/src/cli.ts plan <plan>" in body
    assert "`/deliver <plan>`" in body
