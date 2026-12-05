"""CLI: `groundly backup` and `groundly restore` over the core modules."""

import json

from typer.testing import CliRunner

from groundly.cli import app
from groundly.core.paths import groundly_home
from tests.conftest import seed_course, use

runner = CliRunner()


def test_backup_without_folder_names_both_ways(home):
    result = runner.invoke(app, ["backup"])
    assert result.exit_code == 1
    assert "no backup folder — pass --to DIR or run: groundly config set backup.dir DIR" in (
        result.output.replace("\n", " ")
    )


def test_backup_to_dir_then_restore_round_trip(two_homes, tmp_path):
    _a, b = two_homes
    dest = tmp_path / "bk"
    seed_course("os")
    result = runner.invoke(app, ["backup", "--to", str(dest)])
    assert result.exit_code == 0, result.output
    assert "os" in result.output
    use(b)
    result = runner.invoke(app, ["restore", str(dest), "-y"])
    assert result.exit_code == 0, result.output
    assert (groundly_home() / "os" / "store.db").is_file()
    assert "os" in result.output


def test_backup_foreign_prompt_and_yes(two_homes, tmp_path):
    _a, b = two_homes
    dest = tmp_path / "bk"
    seed_course("os")
    assert runner.invoke(app, ["backup", "--to", str(dest)]).exit_code == 0
    use(b)
    seed_course("db")
    before = (dest / "backup.json").read_text()
    result = runner.invoke(app, ["backup", "--to", str(dest)], input="n\n")
    assert result.exit_code == 1
    assert (dest / "backup.json").read_text() == before
    assert "replace it with this computer's 1 courses?" in result.output.replace("\n", " ")
    result = runner.invoke(app, ["backup", "--to", str(dest), "-y"])
    assert result.exit_code == 0, result.output
    assert "db" in json.loads((dest / "backup.json").read_text())["courses"]


def test_restore_skips_existing_without_replace(two_homes, tmp_path):
    _a, b = two_homes
    dest = tmp_path / "bk"
    seed_course("os")
    assert runner.invoke(app, ["backup", "--to", str(dest)]).exit_code == 0
    use(b)
    seed_course("os", content=b"other")
    result = runner.invoke(app, ["restore", str(dest), "-y"])
    assert result.exit_code == 0, result.output
    assert "skipped" in result.output and "os" in result.output
    assert (groundly_home() / "os" / "materials" / "lec.pdf").read_bytes() == b"other"


def test_restore_exit_code_1_when_a_course_fails(two_homes, tmp_path):
    _a, b = two_homes
    dest = tmp_path / "bk"
    seed_course("os")
    assert runner.invoke(app, ["backup", "--to", str(dest)]).exit_code == 0
    with open(dest / "os" / "store.db", "ab") as f:
        f.write(b"changed after the backup")
    use(b)
    result = runner.invoke(app, ["restore", str(dest), "-y"])
    assert result.exit_code == 1
    assert "failed" in result.output


def test_restore_output_escapes_hostile_course_text(two_homes, tmp_path):
    _a, b = two_homes
    dest = tmp_path / "bk"
    seed_course("os")
    assert runner.invoke(app, ["backup", "--to", str(dest)]).exit_code == 0
    index = json.loads((dest / "backup.json").read_text())
    index["machine"] = "evil\x1b[31mhost"
    (dest / "backup.json").write_text(json.dumps(index))
    use(b)
    seed_course("db")
    result = runner.invoke(app, ["backup", "--to", str(dest)], input="n\n")
    assert "\x1b" not in result.output
    assert "evil" in result.output
    result = runner.invoke(app, ["restore", str(dest), "-y"])
    assert "\x1b" not in result.output
