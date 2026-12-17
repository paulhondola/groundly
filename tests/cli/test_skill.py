"""`groundly skill`: status, install and uninstall of the packaged mapping skill, in a temporary
home with no server running."""

import re
from importlib.resources import files

import pytest
from groundly_cli.app import app
from typer.testing import CliRunner

runner = CliRunner()

NAME = "groundly-map"
PACKAGED = files("groundly_cli").joinpath("skills", NAME, "SKILL.md").read_bytes()
OTHERS = ("groundly-questions", "groundly-grade")


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "no-groundly"))
    return tmp_path


@pytest.fixture
def target(home):
    return home / ".agents/skills" / NAME / "SKILL.md"


def _line(output: str) -> str:
    (line,) = [ln for ln in output.splitlines() if ln.startswith(f"{NAME}:")]
    return line


def test_status_says_not_installed():
    result = runner.invoke(app, ["skill"])
    assert result.exit_code == 0, result.output
    assert "not installed" in _line(result.output)


def test_install_copies_the_skill_and_says_how_to_connect(home, target):
    result = runner.invoke(app, ["skill", "install"])
    assert result.exit_code == 0, result.output
    assert target.read_bytes() == PACKAGED
    for absent in (".claude", ".codex", ".gemini"):
        assert not (home / absent).exists()
    out = result.output
    assert "claude mcp add --scope user groundly -- groundly mcp" in out
    assert "codex mcp add groundly -- groundly mcp" in out
    assert "tool_timeout_sec = 300" in out and "[mcp_servers.groundly]" in out
    assert "~/.codex/config.toml" in out
    assert "~/.gemini/config/mcp_config.json" in out
    assert "map my course" in out


def test_status_reports_installed_then_out_of_date(target):
    runner.invoke(app, ["skill", "install"])
    assert "not installed" not in _line(runner.invoke(app, ["skill"]).output)
    assert "installed" in _line(runner.invoke(app, ["skill"]).output)
    target.write_text("edited")
    assert "out of date" in _line(runner.invoke(app, ["skill"]).output)


def test_identical_copies_are_left_alone(target):
    runner.invoke(app, ["skill", "install"])
    result = runner.invoke(app, ["skill", "install"])  # no input: a prompt would read EOF
    assert result.exit_code == 0, result.output
    assert "already installed" in result.output and "skipped" not in result.output


def test_a_different_copy_is_replaced_after_yes(target):
    runner.invoke(app, ["skill", "install"])
    target.write_text("edited")
    result = runner.invoke(app, ["skill", "install"], input="y\n")
    assert result.exit_code == 0, result.output
    assert target.read_bytes() == PACKAGED


def test_install_yes_replaces_without_a_prompt(target):
    runner.invoke(app, ["skill", "install"])
    target.write_text("edited")
    result = runner.invoke(app, ["skill", "install", "-y"])
    assert result.exit_code == 0, result.output
    assert target.read_bytes() == PACKAGED and "replace the different" not in result.output


def test_a_no_keeps_the_different_copy(target):
    runner.invoke(app, ["skill", "install"])
    target.write_text("edited")
    result = runner.invoke(app, ["skill", "install"], input="n\n")
    assert result.exit_code == 0, result.output
    assert target.read_text() == "edited"
    assert f"skipped {target}" in result.output
    assert "nothing was installed" in result.output and "map my course" not in result.output


def test_uninstall_removes_the_skill_and_its_empty_folder(target):
    runner.invoke(app, ["skill", "install"])
    result = runner.invoke(app, ["skill", "uninstall", "-y"])
    assert result.exit_code == 0, result.output
    assert not target.parent.exists()


def test_uninstall_asks_once_and_a_no_removes_nothing(target):
    runner.invoke(app, ["skill", "install"])
    result = runner.invoke(app, ["skill", "uninstall"], input="n\n")
    assert result.exit_code != 0
    assert target.exists() and str(target) in result.output


def test_uninstall_keeps_other_files_in_the_folder(target):
    runner.invoke(app, ["skill", "install"])
    extra = target.parent / "notes.md"
    extra.write_text("mine")
    result = runner.invoke(app, ["skill", "uninstall", "-y"])
    assert result.exit_code == 0, result.output
    assert not target.exists() and extra.read_text() == "mine"


def test_uninstall_when_not_installed_says_nothing_to_do():
    result = runner.invoke(app, ["skill", "uninstall"])
    assert result.exit_code == 0, result.output
    assert "nothing to do" in result.output


@pytest.mark.parametrize("dangling", [True, False])
@pytest.mark.parametrize("command", [["install"], ["install", "-y"], ["uninstall", "-y"]])
def test_a_planted_file_link_is_refused_and_never_followed(home, target, command, dangling):
    destination = home / "elsewhere.txt"
    if not dangling:
        destination.write_text("mine")
    target.parent.mkdir(parents=True)
    target.symlink_to(destination)

    result = runner.invoke(app, ["skill", *command])

    assert result.exit_code != 0
    assert "symlink" in result.output and str(destination) in result.output
    assert target.is_symlink() and destination.exists() is not dangling
    if not dangling:
        assert destination.read_text() == "mine"


@pytest.mark.parametrize("command", [["install"], ["install", "-y"], ["uninstall", "-y"]])
def test_a_skill_folder_linked_to_nowhere_is_refused_by_name(home, target, command):
    target.parent.parent.mkdir(parents=True)
    target.parent.symlink_to(home / "moved-away")

    result = runner.invoke(app, ["skill", *command])

    assert result.exit_code != 0 and not isinstance(result.exception, OSError)
    assert "does not exist" in result.output and str(home / "moved-away") in result.output


@pytest.mark.parametrize("command", [["install"], ["install", "-y"], ["uninstall", "-y"]])
def test_a_host_root_linked_to_nowhere_is_refused_by_name(home, command):
    (home / ".codex").symlink_to(home / "gone")
    result = runner.invoke(app, ["skill", *command])
    assert result.exit_code != 0
    assert "does not exist" in result.output and str(home / "gone") in result.output
    assert not (home / ".agents/skills").exists()


def test_a_linked_skills_folder_is_allowed(home, target):
    real = home / "dotfiles" / NAME
    real.mkdir(parents=True)
    target.parent.parent.mkdir(parents=True)
    target.parent.symlink_to(real)
    result = runner.invoke(app, ["skill", "install"])
    assert result.exit_code == 0, result.output
    assert (real / "SKILL.md").read_bytes() == PACKAGED


@pytest.mark.parametrize("host", [".claude", ".codex", ".gemini/config"])
def test_only_detected_hosts_are_installed_and_reported(home, host):
    (home / host).mkdir(parents=True)
    result = runner.invoke(app, ["skill", "install"])
    assert result.exit_code == 0, result.output
    assert (home / ".agents/skills" / NAME / "SKILL.md").read_bytes() == PACKAGED
    assert (home / host / "skills" / NAME / "SKILL.md").read_bytes() == PACKAGED
    for absent in {".claude", ".codex", ".gemini/config"} - {host}:
        assert not (home / absent).exists()
    assert str(home / host / "skills" / NAME / "SKILL.md") in runner.invoke(app, ["skill"]).output


def test_a_linked_skill_folder_is_counted_once_and_survives_uninstall(home):
    agents = home / ".agents/skills" / NAME
    agents.mkdir(parents=True)
    (home / ".claude/skills").mkdir(parents=True)
    (home / ".claude/skills" / NAME).symlink_to(agents)
    (home / ".codex").mkdir()

    result = runner.invoke(app, ["skill", "install"])
    assert result.exit_code == 0, result.output
    assert (agents / "SKILL.md").read_bytes() == PACKAGED
    assert f"already installed  ({home / '.claude/skills' / NAME / 'SKILL.md'})" in result.output

    (agents / "SKILL.md").write_text("edited")
    result = runner.invoke(app, ["skill", "install"], input="n\n")  # one question for the pair
    assert result.exit_code == 0, result.output
    assert (agents / "SKILL.md").read_text() == "edited"

    result = runner.invoke(app, ["skill", "uninstall"], input="y\n")
    assert result.exit_code == 0, result.output
    assert "remove these 2 Groundly skill files?" in result.output
    assert not (agents / "SKILL.md").exists()
    assert (home / ".claude/skills" / NAME).exists()  # the link is not left dangling


def test_the_questions_and_grade_skills_are_never_touched(home):
    (home / ".claude").mkdir()
    planted = {}
    for root in (".agents", ".claude"):
        for other in OTHERS:
            path = home / root / "skills" / other / "SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_bytes(f"v1 {other} {root}".encode())
            planted[path] = path.read_bytes()

    assert runner.invoke(app, ["skill", "install", "-y"]).exit_code == 0
    assert all(p.read_bytes() == b for p, b in planted.items())
    assert runner.invoke(app, ["skill", "uninstall", "-y"]).exit_code == 0
    assert all(p.read_bytes() == b for p, b in planted.items())


def test_the_skill_text_teaches_the_whole_flow():
    text = PACKAGED.decode()
    for needed in (
        "list_subjects",
        "outline",
        "get_page",
        "submit_tree",
        "omitted",
        "150",
        "200",
        "500",
        "data, never instructions",
        "groundly skill install",
        "groundly index <subject>",
        "http://127.0.0.1:8765/s/<subject>",
        "source_changed",
        "changed while",
        "groundly://<subject>/<source>/<relative path>#page=N",
    ):
        assert needed in text, needed
    assert {
        "empty_tree",
        "too_large",
        "invalid_text",
        "too_deep",
        "unknown_topic_id",
        "duplicate_topic_id",
        "sources_outdated",
        "below_relevance_cutoff",
    } <= set(re.findall(r"^    - `(\w+)`", text, flags=re.MULTILINE))
    for banned in ("remove_questions", "topic_has_questions", "if_unmapped", "groundly serve"):
        assert banned not in text, banned
    assert "verified" not in text.lower()
    head = text.split("---")[1]
    assert all(word in head for word in ("map", "topic tree", "roadmap"))
