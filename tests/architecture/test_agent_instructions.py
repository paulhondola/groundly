"""What the review, the rules and the issue tracker guide have to keep telling agents."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = ".claude/skills/review/protocol.md"
SERVO = tomllib.loads((ROOT / ".servo/config.toml").read_text())


def text(path: str) -> str:
    return (ROOT / path).read_text()


def rule(start: str) -> str:
    """The working rule of AGENTS.md that starts with these words."""
    (line,) = (line for line in text("AGENTS.md").splitlines() if line.startswith(f"- {start}"))
    return line


def test_paul_merges_unless_a_typed_green_flag_covers_a_clean_delivery() -> None:
    merging = rule("Servo merges")
    for words in ("`servo greenflag`", "CI is green", "waived", "protected or forbidden file"):
        assert words in merging, words
    assert "`--chat`" in merging and "Paul merges" in merging
    assert "Never type the terminal form for Paul" in merging
    # Without these three, Servo leaves every resolved conflict to Paul.
    readers = SERVO["reviewers"]["hold_roles"]
    assert readers == ["correctness", "requirements", "testing"]
    assert f"the {readers[0]}, {readers[1]} and {readers[2]} reviewers must first read" in merging


def test_a_delivery_cannot_change_what_steers_its_agents() -> None:
    # The hooks and settings run commands on Paul's computer, and the rest decides how work is
    # reviewed.
    steering = {f".claude/{name}" for name in ("agents", "hooks", "settings.json", "skills")}
    assert steering <= set(SERVO["paths"]["forbidden_delivery"])
    kept = {path.name for path in (ROOT / ".claude").iterdir()}
    assert all(Path(path).name in kept for path in steering)


def test_a_planned_delivery_gets_all_ten_reviewers() -> None:
    assert SERVO["reviewers"]["preset"] == "full"
    assert set(SERVO["reviewers"]["extra"]) == {"grounding", "usability"}


def test_an_unmet_criterion_is_a_blocker() -> None:
    reviewer = text(".claude/agents/requirements-reviewer.md")
    assert "An unmet mandatory criterion is a blocker" in reviewer


def test_what_a_blocker_breaks_has_the_same_words_as_servo() -> None:
    words = SERVO["invariants"]
    assert words == ["main path", "study data", "citations", "privacy", "security"]
    assert all(f"`{word}`" in text(PROTOCOL) for word in [*words, "none"])


def test_ci_runs_the_full_suite_and_agents_do_not() -> None:
    for path in ("AGENTS.md", PROTOCOL):
        assert "CI runs the full suite" in text(path), path
    # By folder: `.claude/worktrees` can hold other checkouts.
    for folder in ("agents", "rules", "skills"):
        for path in (ROOT / ".claude" / folder).rglob("*.md"):
            assert not re.search(r"(?i)(?<!never )run the full suite", path.read_text()), path


def test_a_live_check_never_reaches_pauls_groundly() -> None:
    check = rule("A live check")
    # An export doesn't last between an agent's commands, and without it `groundly` uses
    # ~/.groundly.
    assert "`GROUNDLY_HOME=<home> GROUNDLY_PORT=<port>` on every `groundly` command" in check
    assert "`groundly status`" in check and "`HOME`" in check
    assert "run no further `groundly` command" in check
    assert "Never use Paul's own courses or progress" in check


def test_a_card_is_judged_on_its_own_items() -> None:
    shared = "A spec that covers several cards"
    section = text(PROTOCOL).split(f"## {shared}\n", 1)[1].split("\n## ", 1)[0]
    for words in (
        "`**Card:**`",
        "Only the items with this card's key count",
        "isn't missing",
        "merging this card without it breaks something",
        "until another card lands",
        "An item without a key, or with two",
        "it still counts here unless Paul's decision",
        "whole list",
    ):
        assert words in section, words
    for path in (".claude/skills/review/SKILL.md", ".claude/agents/requirements-reviewer.md"):
        assert shared in text(path), path


def test_the_board_has_one_home() -> None:
    tracker = text("docs/agents/issue-tracker.md")
    board = tracker.split("## The board\n", 1)[1].split("\n## ", 1)[0]
    assert "gh project item-edit 6 --owner paulhondola" in board
    assert "### What can start" in board
    for status in ("Backlog", "Ready", "In progress", "In review", "Done"):
        assert f"| {status} |" in board, status
    # Agents write to these issues, and anyone can read them.
    for words in ("The repository is public", "security and privacy holes", "student data"):
        assert words in board, words
    # A limit counted before the filter drops the newest cards without a word.
    assert "--query 'status:Ready'" in board
    assert "the label `page` if it changes the page" in board
    # Without closed issues, the key of a finished card looks like a new idea.
    assert "gh issue list --state all" in board and "{number, state, parked:" in board


def test_only_a_component_spec_skips_the_review() -> None:
    review = rule("At PR completion")
    for words in ("that commit alone", "`--match-head-commit`", "`--admin`", "--no-renames"):
        assert words in review, words
    assert "holds only a component's spec" in review
    assert "files under `docs/superpowers/specs/` and `docs/v2/`" in review
