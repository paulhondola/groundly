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


def _backed_up(two_homes, tmp_path, **seed):
    """Home A's course 'os' backed up; home B active with its own 'os'."""
    _a, b = two_homes
    dest = tmp_path / "bk"
    seed_course("os", **seed)
    assert runner.invoke(app, ["backup", "--to", str(dest)]).exit_code == 0
    use(b)
    seed_course("os", content=b"other")
    return dest, groundly_home() / "os" / "materials" / "lec.pdf"


def test_restore_replace_declined_leaves_course_untouched(two_homes, tmp_path):
    dest, material = _backed_up(two_homes, tmp_path)
    result = runner.invoke(app, ["restore", str(dest), "--replace"], input="n\nn\n")
    assert result.exit_code == 0, result.output
    out = result.output.replace("\n", " ")
    assert "replace it? Replacing deletes this course's questions and test history" in out
    assert "skipped" in result.output and "os" in result.output
    assert material.read_bytes() == b"other"


def test_restore_replace_yes_replaces(two_homes, tmp_path):
    dest, material = _backed_up(two_homes, tmp_path)
    result = runner.invoke(app, ["restore", str(dest), "--replace", "-y"])
    assert result.exit_code == 0, result.output
    assert "restored" in result.output
    assert material.read_bytes() == b"lecture bytes"


def test_restore_replace_config_confirmation(two_homes, tmp_path):
    dest, _ = _backed_up(two_homes, tmp_path)
    (dest / "config.toml").write_text("[retrieval]\ntop_k = 7\n")
    config = groundly_home() / "config.toml"
    config.write_text("[retrieval]\ntop_k = 3\n")
    runner.invoke(app, ["restore", str(dest), "--replace"], input="y\nn\n")
    assert "top_k = 3" in config.read_text()
    runner.invoke(app, ["restore", str(dest), "--replace"], input="y\ny\n")
    assert "top_k = 7" in config.read_text()


def _pin_mismatched(two_homes, tmp_path):
    from groundly.core.manifest import Embedding, Manifest

    _a, b = two_homes
    seed_course("os")
    path = groundly_home() / "os" / "manifest.json"
    manifest = Manifest.load(path)
    manifest.embedding = Embedding(model="other/model")
    manifest.save(path)
    dest = tmp_path / "bk"
    assert runner.invoke(app, ["backup", "--to", str(dest)]).exit_code == 0
    use(b)
    return dest


def test_restore_pin_mismatch_declined_is_skipped(two_homes, tmp_path):
    dest = _pin_mismatched(two_homes, tmp_path)
    result = runner.invoke(app, ["restore", str(dest)], input="n\nn\n")
    assert "re-embed os locally now?" in result.output
    assert "skipped" in result.output and "different embedding model" in result.output
    assert not (groundly_home() / "os").exists()


def test_restore_pin_mismatch_accepted_reembeds(two_homes, tmp_path, monkeypatch):
    from groundly.core import bundle
    from groundly.llm import embeddings

    dest = _pin_mismatched(two_homes, tmp_path)
    calls = []
    monkeypatch.setattr(embeddings, "shared_embedder", lambda: "stub-embedder")
    monkeypatch.setattr(
        bundle, "re_embed", lambda path, emb, on_step=None: calls.append((path.name, emb))
    )
    result = runner.invoke(app, ["restore", str(dest)], input="y\nn\n")
    assert result.exit_code == 0, result.output
    assert calls == [("store.db", "stub-embedder")]
    assert "restored" in result.output
    assert (groundly_home() / "os" / "store.db").is_file()


def test_restore_summary_prints_hostile_backup_text_visibly(two_homes, tmp_path, monkeypatch):
    from groundly.core import restore as core

    dest, _ = _backed_up(two_homes, tmp_path)
    hostile = "bad\x1b[31m\x07thing" + chr(0x202E) + "txt"
    monkeypatch.setattr(
        core,
        "restore",
        lambda *a, **k: core.RestoreResult(skipped={"s\x1bk": hostile}, failed={"f\x1bl": hostile}),
    )
    monkeypatch.setattr(core, "inspect", lambda source: ([], [f"p\x1b: {hostile}"]))
    result = runner.invoke(app, ["restore", str(dest), "-y"])
    assert result.exit_code == 1
    for bad in ("\x1b", "\x07", chr(0x202E)):
        assert bad not in result.output
    assert "bad" in result.output and "thing" in result.output
    assert "failed" in result.output and "skipped" in result.output


def test_restore_lists_each_course_before_asking(two_homes, tmp_path):
    dest, _ = _backed_up(two_homes, tmp_path)
    seed_course("db")
    use(two_homes[0])
    seed_course("new1")
    assert runner.invoke(app, ["backup", "--to", str(dest)]).exit_code == 0
    use(two_homes[1])

    result = runner.invoke(app, ["restore", str(dest)], input="n\n")

    lines = result.output.splitlines()
    assert any(line.startswith("new1 — new · ") and line.endswith(" · 0 tests") for line in lines)
    assert any(line.startswith("os — already here · ") for line in lines)


def test_restore_asks_before_merging_settings_on_a_fresh_home(two_homes, tmp_path):
    _a, b = two_homes
    dest = tmp_path / "bk"
    seed_course("os")
    assert runner.invoke(app, ["config", "set", "retrieval.top_k", "7"]).exit_code == 0
    assert runner.invoke(app, ["backup", "--to", str(dest)]).exit_code == 0
    use(b)

    result = runner.invoke(app, ["restore", str(dest)], input="n\n")
    assert "also restore course settings ([ingestion], [retrieval])?" in result.output
    assert (
        not (groundly_home() / "config.toml").exists()
        or "top_k = 7" not in (groundly_home() / "config.toml").read_text()
    )

    assert runner.invoke(app, ["restore", str(dest), "-y"]).exit_code == 0
    assert "top_k = 7" in (groundly_home() / "config.toml").read_text()


def test_backup_names_a_failed_course_and_exits_1(home, tmp_path):
    seed_course("bad")
    seed_course("os")
    store_db = groundly_home() / "bad" / "store.db"
    for side in ("-wal", "-shm"):
        store_db.with_name(store_db.name + side).unlink(missing_ok=True)
    store_db.write_bytes(b"not a database" * 100)

    result = runner.invoke(app, ["backup", "--to", str(tmp_path / "bk")])

    assert result.exit_code == 1
    assert "backed up os" in result.output
    assert "failed bad:" in result.output


def test_foreign_prompt_shows_local_time(two_homes, tmp_path):
    from datetime import datetime

    _a, b = two_homes
    dest = tmp_path / "bk"
    seed_course("os")
    assert runner.invoke(app, ["backup", "--to", str(dest)]).exit_code == 0
    index = json.loads((dest / "backup.json").read_text())
    index["created_at"] = "2026-12-05T10:00:00+00:00"
    (dest / "backup.json").write_text(json.dumps(index))
    use(b)

    result = runner.invoke(app, ["backup", "--to", str(dest)], input="n\n")

    local = datetime.fromisoformat(index["created_at"]).astimezone()
    assert f"made {local.strftime('%d %b %Y, %H:%M')}" in result.output.replace("\n", " ")
