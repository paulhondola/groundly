"""Backup and restore from the page: settings, a backup job, the hourly timer, and a restore
that loads no model."""

import json
import time
from datetime import UTC, datetime, timedelta

import pytest
from starlette.testclient import TestClient

from groundly.core import backup
from groundly.core.backup import machine_lock, read_state, record_state
from groundly.core.config import config_path, load_settings, set_key
from groundly.core.paths import subject_dir
from groundly.web import backup as web_backup
from groundly.web.app import create_app
from groundly.web.backup import BackupService
from tests.conftest import seed_course, use

ORIGIN = {"Origin": "http://127.0.0.1"}
PAGE_PIN = (
    "built with a different embedding model — run `groundly restore` in a terminal to re-embed it"
)


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "user"))  # no real Drive folder is ever suggested
    (tmp_path / "user").mkdir()
    return TestClient(create_app(), base_url="http://127.0.0.1")


def _post(client, path, body):
    return client.post(path, json=body, headers=ORIGIN)


def _wait(client, path):
    deadline = time.monotonic() + 60
    while (body := client.get(path).json())["running"]:
        assert time.monotonic() < deadline, f"{path} still running: {body}"
        time.sleep(0.02)
    return body


def test_backup_info_and_settings_round_trip(client, home, tmp_path):
    info = client.get("/api/backup").json()
    assert info == {
        "dir": None,
        "auto": False,
        "suggested_dir": None,
        "courses": 0,
        "running": False,
        "error": None,
        "last": None,
    }

    drive = tmp_path / "user" / "Library" / "CloudStorage" / "GoogleDrive-a@b.c" / "My Drive"
    drive.mkdir(parents=True)
    seed_course("apd")
    info = client.get("/api/backup").json()
    assert info["suggested_dir"] == str(drive / "Groundly")
    assert info["courses"] == 1

    dest = tmp_path / "bk"
    r = _post(client, "/api/backup/settings", {"dir": str(dest), "auto": True})
    assert r.status_code == 200
    assert (r.json()["dir"], r.json()["auto"]) == (str(dest), True)
    assert load_settings().backup.dir == str(dest)

    r = _post(client, "/api/backup/settings", {"dir": None, "auto": False})
    assert (r.json()["dir"], r.json()["auto"]) == (None, False)
    assert load_settings().backup.dir is None


def test_backup_settings_refuses_relative_dir(client, home):
    r = _post(client, "/api/backup/settings", {"dir": "relative/bk", "auto": True})
    assert r.status_code == 400
    assert r.json() == {
        "error": "invalid_backup_dir",
        "detail": "backup folder must be an absolute path",
    }
    assert not config_path().exists()


def test_run_backup_then_info_shows_last(client, home, tmp_path):
    seed_course("apd")
    dest = tmp_path / "bk"
    r = _post(client, "/api/backup/run", {"replace_foreign": False})
    assert (r.status_code, r.json()["error"]) == (400, "no_backup_dir")

    _post(client, "/api/backup/settings", {"dir": str(dest), "auto": False})
    with machine_lock():  # a terminal's backup or restore holds the lock
        r = _post(client, "/api/backup/run", {"replace_foreign": False})
        assert (r.status_code, r.json()["error"]) == (409, "busy")

    r = _post(client, "/api/backup/run", {"replace_foreign": False})
    assert (r.status_code, r.json()) == (202, {"started": True})
    info = _wait(client, "/api/backup")
    assert info["last"]["ok"] is True
    assert info["last"]["error"] is None
    assert (dest / "backup.json").is_file()
    assert (dest / "apd" / "store.db").is_file()


def test_run_backup_refuses_a_missing_drive(client, home, tmp_path):
    seed_course("apd")
    _post(client, "/api/backup/settings", {"dir": str(tmp_path / "gone" / "bk"), "auto": False})
    r = _post(client, "/api/backup/run", {"replace_foreign": False})
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_backup_dir"
    assert "is the drive connected?" in r.json()["detail"]


def test_run_backup_foreign_returns_409_with_machine(client, two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    use(home_a)
    seed_course("apd")
    seed_course("gac")
    backup.run_backup(dest)
    made = backup.read_index(dest)

    use(home_b)
    seed_course("xyz")
    _post(client, "/api/backup/settings", {"dir": str(dest), "auto": False})
    r = _post(client, "/api/backup/run", {"replace_foreign": False})
    assert r.status_code == 409
    body = r.json()
    assert body["error"] == "foreign_backup"
    assert (body["machine"], body["courses"], body["created_at"]) == (
        made.machine,
        2,
        made.created_at,
    )
    assert backup.read_index(dest).install_id == made.install_id

    r = _post(client, "/api/backup/run", {"replace_foreign": True})
    assert r.status_code == 202
    assert _wait(client, "/api/backup")["last"]["ok"] is True
    assert list(backup.read_index(dest).courses) == ["xyz"]


def _backup_two(home_a, dest):
    use(home_a)
    seed_course("apd", content=b"apd lecture")
    seed_course("gac", content=b"gac lecture")
    backup.run_backup(dest)


def test_restore_inspect_and_restore_flow(client, two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup_two(home_a, dest)
    use(home_b)

    r = _post(client, "/api/restore/inspect", {"paths": [str(dest)]})
    assert r.status_code == 200
    body = r.json()
    assert body["machine"] == backup.read_index(dest).machine
    assert [(c["name"], c["status"], c["pin_matches"]) for c in body["courses"]] == [
        ("apd", "new", True),
        ("gac", "new", True),
    ]
    assert body["problems"] == []

    r = _post(
        client, "/api/restore", {"courses": ["apd", "gac"], "replace": [], "restore_config": False}
    )
    assert (r.status_code, r.json()) == (202, {"started": True})
    status = _wait(client, "/api/restore")
    assert status == {
        "running": False,
        "current": None,
        "restored": ["apd", "gac"],
        "skipped": {},
        "failed": {},
        "error": None,
    }
    assert (home_b / "apd" / "manifest.json").is_file()

    # the source is closed once a restore finishes: another restore needs a new inspect
    r = _post(client, "/api/restore", {"courses": ["apd"], "replace": [], "restore_config": False})
    assert (r.status_code, r.json()["error"]) == (409, "no_backup")

    r = _post(client, "/api/restore/inspect", {"paths": [str(tmp_path / "nothing")]})
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_backup"
    r = _post(client, "/api/restore/inspect", {"paths": ["relative/bk"]})
    assert (r.status_code, r.json()["error"]) == (400, "invalid_body")


def test_restore_on_page_skips_pin_mismatch_with_message(client, two_homes, tmp_path):
    home_a, home_b = two_homes
    dest = tmp_path / "bk"
    _backup_two(home_a, dest)
    manifest = dest / "apd" / "manifest.json"
    raw = json.loads(manifest.read_text())
    raw["embedding"]["hf_revision"] = "0" * 40
    manifest.write_text(json.dumps(raw))
    index = json.loads((dest / "backup.json").read_text())
    index["courses"]["apd"]["manifest"] = backup._sha256(manifest)
    (dest / "backup.json").write_text(json.dumps(index))
    use(home_b)

    body = _post(client, "/api/restore/inspect", {"paths": [str(dest)]}).json()
    assert [c["pin_matches"] for c in body["courses"]] == [False, True]
    _post(
        client, "/api/restore", {"courses": ["apd", "gac"], "replace": [], "restore_config": False}
    )
    status = _wait(client, "/api/restore")
    assert status["skipped"] == {"apd": PAGE_PIN}
    assert status["restored"] == ["gac"]
    assert not (home_b / "apd").exists()


@pytest.mark.parametrize(
    "path, body",
    [
        ("/api/backup/settings", {"dir": None, "auto": False}),
        ("/api/backup/run", {"replace_foreign": False}),
        ("/api/restore/inspect", {"paths": ["/tmp/bk"]}),
        ("/api/restore", {"courses": [], "replace": [], "restore_config": False}),
    ],
)
def test_write_routes_need_page_origin(client, home, path, body):
    r = client.post(path, json=body)
    assert (r.status_code, r.json()["error"]) == (403, "forbidden")


def _auto(dest):
    set_key("backup.dir", str(dest))
    set_key("backup.auto", "true")


def _ago(seconds):
    return (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat(timespec="seconds")


def test_timer_runs_only_when_last_backup_is_older_than_an_hour(home, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(web_backup, "run_backup", lambda dest, **kw: calls.append((dest, kw)))
    service = BackupService()
    dest = tmp_path / "bk"

    service.tick()  # auto is off
    assert calls == []

    _auto(dest)
    service.tick()  # never backed up
    assert calls == [(dest, {"replace_foreign": False})]

    record_state(finished_at=_ago(600), ok=True, error=None, blocked_machine=None, dir=str(dest))
    service.tick()
    assert len(calls) == 1

    record_state(finished_at=_ago(3600), ok=True, error=None, blocked_machine=None, dir=str(dest))
    service.tick()
    assert len(calls) == 2


def test_timer_records_failure_and_keeps_running(home, tmp_path):
    seed_course("apd")
    service = BackupService()
    _auto(tmp_path / "gone" / "bk")

    service.tick()
    state = read_state()
    assert state["ok"] is False
    assert "does not exist" in state["error"]

    # a hand-edited config the settings model refuses is skipped, never raised
    config_path().write_text('[backup]\ndir = "relative"\nauto = true\n')
    service.tick()

    # a terminal's backup holds the lock: this pass is skipped and records nothing
    _auto(tmp_path / "bk")
    record_state(finished_at=_ago(7200), ok=False, error="x", blocked_machine=None, dir="")
    with machine_lock():
        service.tick()
    assert read_state()["error"] == "x"

    service.tick()
    assert read_state()["ok"] is True
    assert (tmp_path / "bk" / "apd" / "store.db").is_file()
    assert subject_dir("apd").is_dir()


def test_timer_runs_after_a_clock_moved_back(home, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(web_backup, "run_backup", lambda dest, **kw: calls.append(dest))
    dest = tmp_path / "bk"
    _auto(dest)
    future = (datetime.now(UTC) + timedelta(days=2)).isoformat(timespec="seconds")
    record_state(finished_at=future, ok=True, error=None, blocked_machine=None, dir=str(dest))

    BackupService().tick()

    assert calls == [dest]


def test_a_timer_run_clears_an_earlier_error(home, tmp_path, monkeypatch):
    monkeypatch.setattr(web_backup, "run_backup", lambda dest, **kw: None)
    _auto(tmp_path / "bk")
    service = BackupService()
    service._backup_error = "a backup or restore is already running"

    service.tick()

    assert service.info()["error"] is None


def test_the_last_backup_to_another_folder_is_not_this_folders(home, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(web_backup, "run_backup", lambda dest, **kw: calls.append(dest))
    dest = tmp_path / "new"
    _auto(dest)
    record_state(
        finished_at=_ago(60), ok=True, error=None, blocked_machine=None, dir=str(tmp_path / "old")
    )
    service = BackupService()

    assert service.info()["last"] is None
    service.tick()
    assert calls == [dest]
