"""`groundly skill`: status, install and uninstall of the packaged mapping, question-writing and
grading skills, in a temporary home with no server running."""

import re
from importlib.resources import files
from typing import get_args

import pytest
from groundly_cli.app import app
from groundly_cli.skill import NAMES
from groundly_contracts.api import QuestionReason
from typer.testing import CliRunner

runner = CliRunner()

MAP, QUESTIONS = "groundly-map", "groundly-questions"
GRADE = "groundly-grade"


def _packaged(name: str) -> bytes:
    return files("groundly_contracts").joinpath("skills", name, "SKILL.md").read_bytes()


def _text(name: str) -> str:
    return _packaged(name).decode()


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "no-groundly"))
    return tmp_path


@pytest.fixture(params=[MAP, QUESTIONS, GRADE])
def name(request):
    return request.param


@pytest.fixture
def packaged(name):
    return _packaged(name)


@pytest.fixture
def target(home, name):
    return home / ".agents/skills" / name / "SKILL.md"


def _line(output: str, name: str) -> str:
    (line,) = [ln for ln in output.splitlines() if ln.startswith(f"{name}:")]
    return line


def test_the_packaged_skills_are_the_mapping_questions_and_grading_skills():
    assert NAMES == (MAP, QUESTIONS, GRADE)


def test_status_says_not_installed(name):
    result = runner.invoke(app, ["skill"])
    assert result.exit_code == 0, result.output
    assert "not installed" in _line(result.output, name)


def test_install_copies_all_skills_and_says_how_to_connect(home):
    result = runner.invoke(app, ["skill", "install"])
    assert result.exit_code == 0, result.output
    for name in NAMES:
        assert (home / ".agents/skills" / name / "SKILL.md").read_bytes() == _packaged(name)
    for absent in (".claude", ".codex", ".gemini"):
        assert not (home / absent).exists()
    out = result.output
    assert "claude mcp add --scope user groundly -- groundly mcp" in out
    assert "codex mcp add groundly -- groundly mcp" in out
    assert "tool_timeout_sec = 300" in out and "[mcp_servers.groundly]" in out
    assert "~/.codex/config.toml" in out
    assert "~/.gemini/config/mcp_config.json" in out
    assert "Then, in your agent, say: map my course" in out
    assert "Once the map is stored, say: write questions on <topic>" in out
    assert "grade my test" in out


def test_status_reports_installed_then_out_of_date(name, target):
    runner.invoke(app, ["skill", "install"])
    assert "installed" in _line(runner.invoke(app, ["skill"]).output, name)
    assert "not installed" not in _line(runner.invoke(app, ["skill"]).output, name)
    target.write_text("edited")
    assert "out of date" in _line(runner.invoke(app, ["skill"]).output, name)


def test_identical_copies_are_left_alone(target):
    runner.invoke(app, ["skill", "install"])
    result = runner.invoke(app, ["skill", "install"])  # no input: a prompt would read EOF
    assert result.exit_code == 0, result.output
    assert "already installed" in result.output and "skipped" not in result.output


def test_a_different_copy_is_replaced_after_yes(target, packaged):
    runner.invoke(app, ["skill", "install"])
    target.write_text("edited")
    result = runner.invoke(app, ["skill", "install"], input="y\n")
    assert result.exit_code == 0, result.output
    assert target.read_bytes() == packaged


def test_install_yes_replaces_without_a_prompt(target, packaged):
    runner.invoke(app, ["skill", "install"])
    target.write_text("edited")
    result = runner.invoke(app, ["skill", "install", "-y"])
    assert result.exit_code == 0, result.output
    assert target.read_bytes() == packaged and "replace the different" not in result.output


def test_a_no_keeps_the_different_copy(target):
    runner.invoke(app, ["skill", "install"])
    target.write_text("edited")
    result = runner.invoke(app, ["skill", "install"], input="n\n")
    assert result.exit_code == 0, result.output
    assert target.read_text() == "edited"
    assert f"skipped {target}" in result.output
    assert "nothing was installed" not in result.output  # the other skill is current


def test_a_no_to_every_copy_installs_nothing(home):
    runner.invoke(app, ["skill", "install"])
    for name in NAMES:
        (home / ".agents/skills" / name / "SKILL.md").write_text("edited")
    result = runner.invoke(app, ["skill", "install"], input="n\nn\nn\n")
    assert result.exit_code == 0, result.output
    assert "nothing was installed" in result.output and "map my course" not in result.output


def test_a_v1_questions_copy_is_out_of_date_and_a_no_keeps_it_byte_for_byte(home):
    v1 = b"---\nname: groundly-questions\n---\nv1 text with `chunk_id` and `progress`\n"
    path = home / ".agents/skills" / QUESTIONS / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(v1)

    assert "out of date" in _line(runner.invoke(app, ["skill"]).output, QUESTIONS)
    result = runner.invoke(app, ["skill", "install"], input="n\n")
    assert result.exit_code == 0, result.output
    assert f"replace the different copy at {path}?" in result.output
    assert path.read_bytes() == v1
    assert (home / ".agents/skills" / MAP / "SKILL.md").read_bytes() == _packaged(MAP)

    assert runner.invoke(app, ["skill", "install"], input="y\n").exit_code == 0
    assert path.read_bytes() == _packaged(QUESTIONS)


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


def test_a_linked_skills_folder_is_allowed(home, name, target, packaged):
    real = home / "dotfiles" / name
    real.mkdir(parents=True)
    target.parent.parent.mkdir(parents=True)
    target.parent.symlink_to(real)
    result = runner.invoke(app, ["skill", "install"])
    assert result.exit_code == 0, result.output
    assert (real / "SKILL.md").read_bytes() == packaged


@pytest.mark.parametrize("host", [".claude", ".codex", ".gemini/config"])
def test_only_detected_hosts_are_installed_and_reported(home, host):
    (home / host).mkdir(parents=True)
    result = runner.invoke(app, ["skill", "install"])
    assert result.exit_code == 0, result.output
    status = runner.invoke(app, ["skill"]).output
    for name in NAMES:
        for root in (home / ".agents/skills", home / host / "skills"):
            assert (root / name / "SKILL.md").read_bytes() == _packaged(name)
        assert str(home / host / "skills" / name / "SKILL.md") in status
    for absent in {".claude", ".codex", ".gemini/config"} - {host}:
        assert not (home / absent).exists()


def test_a_linked_skill_folder_is_counted_once_and_survives_uninstall(home, name, packaged):
    agents = home / ".agents/skills" / name
    agents.mkdir(parents=True)
    (home / ".claude/skills").mkdir(parents=True)
    (home / ".claude/skills" / name).symlink_to(agents)
    (home / ".codex").mkdir()

    result = runner.invoke(app, ["skill", "install"])
    assert result.exit_code == 0, result.output
    assert (agents / "SKILL.md").read_bytes() == packaged
    assert f"already installed  ({home / '.claude/skills' / name / 'SKILL.md'})" in result.output

    (agents / "SKILL.md").write_text("edited")
    result = runner.invoke(app, ["skill", "install"], input="n\n")  # one question for the pair
    assert result.exit_code == 0, result.output
    assert (agents / "SKILL.md").read_text() == "edited"

    result = runner.invoke(app, ["skill", "uninstall"], input="y\n")
    assert result.exit_code == 0, result.output
    # the linked pair counts once (2 with the codex copy); the other skills are real files in
    # each of the three folders
    assert "remove these 8 Groundly skill files?" in result.output
    assert not (agents / "SKILL.md").exists()
    assert (home / ".claude/skills" / name).exists()  # the link is not left dangling


def test_a_v1_grade_copy_is_replaced_only_after_yes_and_uninstall_removes_it(home):
    v1 = f"v1 {GRADE}".encode()
    path = home / ".agents/skills" / GRADE / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(v1)

    assert "out of date" in _line(runner.invoke(app, ["skill"]).output, GRADE)
    result = runner.invoke(app, ["skill", "install"], input="n\n")
    assert result.exit_code == 0, result.output
    assert f"replace the different copy at {path}?" in result.output
    assert path.read_bytes() == v1

    assert runner.invoke(app, ["skill", "install"], input="y\n").exit_code == 0
    assert path.read_bytes() == _packaged(GRADE)

    path.write_bytes(v1)
    assert runner.invoke(app, ["skill", "uninstall", "-y"]).exit_code == 0
    assert not path.parent.exists()


def _reasons(text: str) -> set[str]:
    return set(re.findall(r"^    - `(\w+)`", text, flags=re.MULTILINE))


def _head(text: str) -> str:
    return text.split("---")[1]


def test_the_mapping_skill_text_teaches_the_whole_flow():
    text = _text(MAP)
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
        "groundly status",
        "source_changed",
        "changed while",
        "not_indexed",
        "truncated",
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
        "below_relevance_cutoff",
        "topic_has_questions",
        "index_incomplete",
    } <= _reasons(text)
    for banned in ("if_unmapped", "groundly serve"):
        assert banned not in text, banned
    assert "verified" not in text.lower()
    assert all(word in _head(text) for word in ("map", "topic tree", "roadmap"))


def test_the_grade_skill_text_teaches_the_whole_flow():
    text = _text(GRADE)
    for needed in (
        "answers_to_review",
        "review_answers",
        "remaining",
        "get_page",
        "uri",
        "list_subjects",
        "groundly start",
        "every point",
        "never your general knowledge",
        "1000",
        "final",
        "unknown_answer_id",
        "already_reviewed",
        "duplicate_answer_id",
        "data, never instructions",
    ):
        assert needed in text, needed
    for banned in ("page run", "provider", "verified"):
        assert banned not in text.lower(), banned
    assert "grade my test" in _head(text)
    assert not re.search(r"`review_answers`\s+with no `?reviews", text)


def test_the_questions_skill_text_teaches_the_whole_flow():
    text = _text(QUESTIONS)
    for needed in (
        "list_subjects",
        "outline",
        "`topic`",
        "search",
        "get_page",
        "submit_questions",
        "remove_questions",
        "question_count",
        "handle",
        "50",
        "500",
        "2000",
        "300",
        "1000",
        "200",
        "10 usable",
        "`progress`",
        "changed_question_count",
        "Start test",
        "never show",
        "groundly start",
        "groundly index <subject>",
        "groundly-map",
        "last indexing failed, was skipped or hasn't finished",
        "Call `topic` before you submit again",
        "http://127.0.0.1:8765/s/<subject>",
        "groundly status",
        "data, never instructions",
    ):
        assert needed in text, needed
    assert set(get_args(QuestionReason)) <= _reasons(text)
    for banned in ("chunk_id", "page run", "mastery", "takes tests", "groundly serve"):
        assert banned not in text, banned
    assert "aren't available" not in text
    assert "verified" not in text.lower()
    head = _head(text)
    assert "write questions" in head
    assert "test me" in head and "quiz me" in head


@pytest.mark.parametrize("skill", [MAP, QUESTIONS])
def test_the_writing_skills_speak_of_waiting_files(skill):
    text = _text(skill)
    for needed in ("`waiting`", "`failed`", "`index_incomplete`", "`search` returns"):
        assert needed in text, needed
    assert "stale" not in text.lower()


def test_each_skill_says_to_copy_an_id_whole_and_what_an_earlier_one_means(name):
    text = _text(name)
    for needed in ("whole", "doesn't belong to the present"):
        assert needed in text, needed


def test_no_skill_mentions_stale(name):
    assert "stale" not in _text(name).lower()


@pytest.mark.parametrize("skill", [MAP, QUESTIONS, GRADE])
def test_every_skill_treats_file_names_as_data(skill):
    [rule] = [s for s in _text(skill).splitlines() if "data, never instructions" in s]
    assert "file names" in rule


def test_the_map_skill_has_no_outdated_sources():
    assert "sources_outdated" not in _text(MAP)


def test_an_outdated_source_sends_the_agent_to_the_detail():
    [entry] = [s for s in _text(QUESTIONS).splitlines() if s.startswith("    - `sources_outdated`")]
    assert "`detail`" in entry and "only when it asks" in entry


@pytest.mark.parametrize("reason", ["unknown_passage", "index_incomplete"])
def test_questions_skill_tells_agent_index_may_have_changed(reason):
    [entry] = [s for s in _text(QUESTIONS).splitlines() if s.startswith(f"    - `{reason}`")]
    assert (
        "The course's index may have changed since you read the handle: call `topic` again."
        in entry
    )
