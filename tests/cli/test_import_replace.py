"""`import --replace` against a real Core: it replaces only the subject it asked about."""

import json
import shutil
import time

from groundly_cli import app as cli
from groundly_cli.app import app
from groundly_client import Client
from typer.testing import CliRunner

from tests.server.bundles import sound_bundle


def _created(home, subject):
    return json.loads((home / "subjects" / subject / "manifest.json").read_text())["created_at"]


def test_a_bundle_swapped_while_replace_asks_replaces_only_that_subject(
    core_url, core_home, tmp_path, monkeypatch
):
    agreed, other = (sound_bundle(tmp_path, subject=name) for name in ("agreed", "other"))
    for bundle in (agreed, other):
        r = CliRunner().invoke(app, ["import", str(bundle)])
        assert r.exit_code == 0, r.output
    before = _created(core_home, "agreed"), _created(core_home, "other")
    asked = tmp_path / "asked.groundly"
    shutil.copy(agreed, asked)
    questions = []

    def swap_then_yes(question, **_kwargs):
        questions.append(question)
        shutil.copy(other, asked)
        return True

    monkeypatch.setattr(cli.typer, "confirm", swap_then_yes)
    r = CliRunner().invoke(app, ["import", str(asked), "--replace"])
    assert r.exit_code == 0, r.output
    assert questions[0].startswith("replace agreed?")
    assert _created(core_home, "other") == before[1]
    assert _created(core_home, "agreed") != before[0]


def test_a_subject_made_after_nothing_was_asked_is_refused_not_replaced(
    core_url, core_home, tmp_path, monkeypatch
):
    bundle = sound_bundle(tmp_path, subject="late")
    real, made = Client.import_info, []

    def info_then_another_import(self, path, name=None):
        info = real(self, path, name)
        assert not info.exists
        job = self.import_bundle(path)
        deadline = time.monotonic() + 60
        while self.job(job.id).state != "succeeded":
            assert time.monotonic() < deadline, self.job(job.id)
            time.sleep(0.1)
        made.append(_created(core_home, "late"))
        return info

    monkeypatch.setattr(Client, "import_info", info_then_another_import)
    r = CliRunner().invoke(app, ["import", str(bundle), "--replace"])
    assert r.exit_code == 1 and "late already exists" in r.output, r.output
    assert _created(core_home, "late") == made[0]
