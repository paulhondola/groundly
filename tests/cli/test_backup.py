"""`groundly backup` and `groundly restore`: what they ask, send and print. Core is faked."""

import re
from typing import ClassVar

import pytest
from groundly_cli import app as cli
from groundly_cli.app import app
from groundly_client import GroundlyError
from groundly_contracts.api import (
    BackupCourse,
    BackupReply,
    CourseRestore,
    FileOutcome,
    FileReason,
    JobDetail,
    JobList,
    OtherCopy,
    RestorableCourse,
    RestoreInfo,
    RestoreReply,
)
from typer.testing import CliRunner

HOSTILE = "a\x1b[31mb\u202ec\rd"
INERT = "a[31mbc d"


def _job(job_id, subject, state="succeeded", items=(), kind="backup", **fields):
    base = {
        "id": job_id,
        "kind": kind,
        "subject": subject,
        "sources": None,
        "state": state,
        "created_at": "t",
        "started_at": None,
        "finished_at": None,
        "retry_of": None,
        "error": None,
        "reason": None,
        **fields,
    }
    return JobDetail(**base, items=list(items))


def _item(path, status, error=None, source="corpus"):
    return FileOutcome(
        source=source, relative_path=path, status=status, pages=None, chunks=0, error=error
    )


def _course(subject, state="unchanged", **fields):
    base = {
        "job": None,
        "cause": None,
        "other": None,
        "missing": [],
        "key_files": [],
        "skipped": [],
        "unread": [],
        **fields,
    }
    return BackupCourse(subject=subject, state=state, **base)


def _jobbed(subject, job_id, **fields):
    return _course(subject, "job", job=_job(job_id, subject, "queued"), **fields)


def _other(subject, digest="d1", written="2027-01-01T10:00:00", questions=40, tests=3):
    copy = OtherCopy(digest=digest, written_at=written, questions=questions, tests=tests)
    return _course(subject, "other", other=copy)


def _listed(subject, **fields):
    base = {
        "cause": None,
        "digest": f"{subject}-digest",
        "written_at": "2027-01-01T10:00:00",
        "size": 1_200_000,
        "files": 2,
        "questions": 5,
        "tests": 3,
        "missing": [],
        "exists": False,
        "existing_questions": 0,
        "existing_tests": 0,
        **fields,
    }
    return RestorableCourse(subject=subject, **base)


class Fake:
    replies: ClassVar[list] = []  # what back_up answers, in turn
    info: ClassVar[list] = []  # what restore_info answers
    restored: ClassVar[list] = []  # what restore answers
    finished: ClassVar[dict] = {}  # job id -> its last state
    calls: ClassVar[list] = []

    def __init__(self, base_url=None):
        pass

    def back_up(self, folder, confirmed=None):
        self.calls.append(("back_up", folder, dict(confirmed or {})))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def restore_info(self, folder):
        self.calls.append(("restore_info", folder))
        return RestoreInfo(courses=list(self.info))

    def restore(self, folder, courses):
        self.calls.append(("restore", folder, [(c.subject, c.digest, c.replace) for c in courses]))
        return self.restored.pop(0)

    def job(self, job_id):
        self.calls.append(("job", job_id))
        step = self.finished[job_id]
        if isinstance(step, BaseException):
            raise step
        return step

    def jobs(self, backups=False):
        self.calls.append(("jobs", backups))
        return JobList(jobs=sorted(self.finished.values(), key=lambda j: -j.id))  # as Core does

    def import_info(self, path, name=None):
        raise GroundlyError("this is a backup, not a bundle — only `groundly restore` takes it")


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(cli, "Client", Fake)
    monkeypatch.setattr(cli, "POLL_SECONDS", 0)
    for name in ("replies", "info", "restored", "calls"):
        getattr(Fake, name).clear()
    Fake.finished.clear()
    return Fake


def run(*argv, answers=None):
    return CliRunner().invoke(app, list(argv), input=answers)


def backup(*argv, answers=None):
    return run("backup", "--to", "bk", *argv, answers=answers)


def restore(*argv, answers=None):
    return run("restore", "bk", *argv, answers=answers)


def sent(fake, verb):
    return [c for c in fake.calls if c[0] == verb]


def test_backup_needs_a_folder(fake):
    r = run("backup")
    plain = re.sub(r"\x1b\[[0-9;]*m", "", r.output)  # CI colors the usage text
    assert r.exit_code == 2 and "--to" in plain
    assert not fake.calls


def test_backup_sends_the_folder_made_absolute(fake, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fake.replies.append(BackupReply(courses=[], left=[]))
    assert backup().exit_code == 0
    assert fake.calls == [("back_up", tmp_path / "bk", {})]


def test_backup_names_every_outcome(fake):
    extras = {
        "key_files": ["corpus/keys.pem"],
        "skipped": [
            FileReason(file="corpus/plot.svg", reason="a generated file"),
            FileReason(file="corpus/big.bin", reason=None),
        ],
        "unread": ["slides"],
    }
    gone = [FileReason(file="corpus/old.md", reason="gone")]
    fake.replies.append(
        BackupReply(
            courses=[
                _jobbed("apd", 1, **extras),
                _course("passc", "unchanged", missing=gone, **extras),
                _course("so", "busy"),
                _course("pc", "failed", cause="the drive is full"),
                _jobbed("lft", 2),
            ],
            left=["os"],
        )
    )
    fake.finished[1] = _job(
        1,
        "apd",
        items=[
            _item("a.md", "failed", "unplugged"),
            _item("b.md", "failed", "changed"),
            _item("c.md", "failed", "unreadable"),
        ],
    )
    fake.finished[2] = _job(2, "lft", "cancelled")
    r = backup()
    assert r.exit_code == 1, r.output
    lines = r.output.splitlines()

    def under(head):
        start = lines.index(head) + 1
        block = []
        while start < len(lines) and lines[start].startswith("  "):
            block.append(lines[start].strip())
            start += 1
        return block

    left_out = [
        "corpus/keys.pem looks like a key or credentials file, so it isn't in the backup",
        "corpus/plot.svg isn't in the backup: a generated file",
        "corpus/big.bin isn't in the backup: indexing skipped it",
        "no file of slides has been read yet, so none is in the backup — run `groundly index {}`",
    ]
    assert under("apd: backed up") == [
        "corpus/a.md couldn't be copied: its drive or folder isn't available",
        "corpus/b.md couldn't be copied: it has changed since it was last read",
        "corpus/c.md couldn't be copied: it can't be read",
        *left_out[:3],
        left_out[3].format("apd"),
    ]
    assert under("passc: unchanged") == [
        "corpus/old.md couldn't be copied: the file isn't there any more",
        *left_out[:3],
        left_out[3].format("passc"),
    ]
    assert "so: skipped — it is being read or imported, so it wasn't backed up this time" in lines
    assert "pc: failed — the drive is full" in lines
    assert "lft: failed — cancelled" in lines
    assert lines[-1] == "os is still in the backup — delete its folder there if you don't want it"


def test_backup_that_only_skips_and_keeps_exits_zero(fake):
    fake.replies.append(BackupReply(courses=[_course("so", "busy"), _course("pc")], left=[]))
    assert backup().exit_code == 0


def test_backup_shows_how_far_each_job_is(fake):
    fake.replies.append(BackupReply(courses=[_jobbed("apd", 1)], left=[]))
    fake.finished[1] = _job(1, "apd", progress={"done": 500, "total": 1000})
    assert "apd: copied 50% of 1.0 KB" in backup().output.splitlines()


def test_backup_asks_before_it_overwrites(fake):
    first = BackupReply(
        courses=[_other("apd"), _other("so", "d2", written=None, questions=None, tests=None)],
        left=[],
    )
    second = BackupReply(courses=[_jobbed("apd", 1), _other("so", "d2")], left=[])
    fake.finished[1] = _job(1, "apd")

    fake.replies.append(first)
    r = backup(answers="n\nn\n")
    assert r.exit_code == 0, r.output
    assert (
        "the folder holds another copy of apd, written 2027-01-01T10:00:00, with 40 questions "
        "and 3 tests — overwrite it?"
    ) in r.output
    assert "the folder holds another copy of so that can't be read — overwrite it?" in r.output
    assert len(sent(fake, "back_up")) == 1
    assert "apd: skipped — the other copy stays in the folder" in r.output

    fake.calls.clear()
    fake.replies += [first, second]
    r = backup(answers="y\nn\n")
    assert r.exit_code == 0, r.output
    assert [c[2] for c in sent(fake, "back_up")] == [{}, {"apd": "d1"}]
    assert "apd: backed up" in r.output.splitlines()
    assert "so: skipped — the other copy stays in the folder" in r.output.splitlines()

    fake.calls.clear()
    # The list of `so` changed after it was agreed to: it is not overwritten, nor asked again.
    fake.replies += [first, second]
    r = backup("-y")
    assert r.exit_code == 0 and "overwrite it?" not in r.output
    assert [c[2] for c in sent(fake, "back_up")] == [{}, {"apd": "d1", "so": "d2"}]
    assert (
        "so: skipped — another copy came into the folder meanwhile; run the backup again"
        in r.output.splitlines()
    )


def test_a_refused_second_request_still_sums_up_the_first(fake):
    fake.replies += [
        BackupReply(courses=[_jobbed("passc", 1), _other("apd")], left=[]),
        GroundlyError("the drive is not there"),
    ]
    fake.finished[1] = _job(1, "passc")
    r = backup(answers="y\n")
    assert r.exit_code == 1, r.output
    assert "passc: backed up" in r.output.splitlines()
    assert "apd: failed — the drive is not there" in r.output.splitlines()


def test_a_course_backed_up_before_the_question_is_not_called_unchanged(fake):
    fake.replies += [
        BackupReply(courses=[_jobbed("passc", 1), _other("apd")], left=[]),
        BackupReply(courses=[_course("passc", "unchanged"), _jobbed("apd", 2)], left=[]),
    ]
    fake.finished[1] = _job(1, "passc")
    fake.finished[2] = _job(2, "apd")
    r = backup(answers="y\n")
    assert r.exit_code == 0, r.output
    assert "passc: backed up" in r.output.splitlines()
    assert "passc: unchanged" not in r.output


def test_a_key_file_is_named_after_a_second_request(fake):
    keys = {"key_files": ["corpus/keys.pem"]}
    fake.replies += [
        BackupReply(courses=[_jobbed("passc", 1, **keys), _other("apd")], left=[]),
        # The first job still works, so the course comes back with it.
        BackupReply(courses=[_jobbed("passc", 1, **keys), _jobbed("apd", 2)], left=[]),
    ]
    fake.finished[1] = _job(1, "passc")
    fake.finished[2] = _job(2, "apd")
    r = backup(answers="y\n")
    lines = r.output.splitlines()
    assert lines[lines.index("passc: backed up") + 1].strip().startswith("corpus/keys.pem looks")


def test_ctrl_c_at_the_question_names_the_jobs_already_working(fake):
    fake.replies.append(BackupReply(courses=[_jobbed("passc", 7), _other("apd")], left=[]))
    r = backup(answers="")
    assert r.exit_code == 1, r.output
    assert "still running — groundly jobs cancel 7" in r.output.splitlines()
    assert len(sent(fake, "back_up")) == 1


def test_jobs_are_followed_in_the_order_they_run(fake):
    fake.replies += [
        BackupReply(courses=[_other("apd"), _jobbed("passc", 1)], left=[]),
        BackupReply(courses=[_jobbed("apd", 2)], left=[]),
    ]
    fake.finished[1] = _job(1, "passc")
    fake.finished[2] = _job(2, "apd")
    assert backup("-y").exit_code == 0
    assert sent(fake, "job") == [("job", 1), ("job", 2)]


def test_ctrl_c_leaves_the_backup_jobs_working(fake):
    fake.replies.append(BackupReply(courses=[_jobbed("apd", 1), _jobbed("so", 2)], left=[]))
    fake.finished[1] = KeyboardInterrupt()
    r = backup()
    assert r.exit_code == 130
    assert "still running — groundly jobs cancel 1" in r.output.splitlines()
    assert "still running — groundly jobs cancel 2" in r.output.splitlines()


def test_restore_lists_every_course_and_asks_once_for_the_new_ones(fake):
    fake.info += [
        _listed("apd"),
        _listed("so", tests=1),
        _listed("pc", cause="its list is damaged"),
    ]
    fake.restored.append(
        RestoreReply(
            courses=[
                CourseRestore(subject="apd", job=_job(1, "apd", kind="import"), cause=None),
                CourseRestore(subject="so", job=None, cause="so is being read"),
            ]
        )
    )
    fake.finished[1] = _job(1, "apd", kind="import")
    r = restore(answers="y\n")
    assert r.exit_code == 1, r.output
    lines = r.output.splitlines()
    assert "apd: written 2027-01-01T10:00:00, 1.2 MB, 3 tests, 0 files missing, new" in lines
    assert "so: written 2027-01-01T10:00:00, 1.2 MB, 1 test, 0 files missing, new" in lines
    assert "pc: its list is damaged" in lines
    assert r.output.count("[y/N]") == 1 and "restore apd and so?" in r.output
    assert sent(fake, "restore")[0][2] == [
        ("apd", "apd-digest", False),
        ("so", "so-digest", False),
    ]
    assert "apd: restored" in lines
    assert "so: failed — so is being read" in lines
    assert "pc: failed — its list is damaged" in lines


def test_restore_that_has_nothing_to_restore_says_so(fake):
    r = restore()
    assert r.exit_code == 0 and "nothing to restore" in r.output
    fake.info.append(_listed("apd", exists=True))
    r = restore()
    assert r.exit_code == 0 and "nothing to restore" in r.output
    assert not sent(fake, "restore")
    fake.info.clear()
    fake.info.append(_listed("apd"))
    r = restore(answers="n\n")
    assert r.exit_code == 0 and "apd: skipped" in r.output and not sent(fake, "restore")


def test_yes_never_replaces_without_replace(fake):
    fake.info.append(_listed("apd", exists=True))
    r = restore("-y")
    assert r.exit_code == 0, r.output
    assert "apd: skipped — it is already here; add --replace to restore it" in r.output
    assert not sent(fake, "restore")


def test_replace_asks_for_each_course(fake):
    here = {"exists": True, "existing_questions": 40}
    fake.info += [_listed("apd", **here), _listed("so", **here)]
    reply = RestoreReply(
        courses=[CourseRestore(subject="so", job=_job(1, "so", kind="import"), cause=None)]
    )
    fake.restored.append(reply)
    fake.finished[1] = _job(1, "so", "failed", kind="import", error="the disk is full")
    r = restore("--replace", answers="n\ny\n")
    assert r.exit_code == 1, r.output
    for name in ("apd", "so"):
        assert (
            f"replace {name}? Its 40 questions, its test history and any copied files on this "
            "computer are deleted"
        ) in r.output
    assert sent(fake, "restore")[0][2] == [("so", "so-digest", True)]
    assert "apd: skipped" in r.output and "so: failed — the disk is full" in r.output

    fake.calls.clear()
    fake.restored.append(reply)
    r = restore("--replace", "-y")
    assert "[y/N]" not in r.output
    assert sent(fake, "restore")[0][2] == [("apd", "apd-digest", True), ("so", "so-digest", True)]


def test_restore_takes_only_the_named_courses(fake):
    fake.info += [_listed("apd"), _listed("so"), _listed("pc", cause="its list is damaged")]
    fake.restored.append(
        RestoreReply(
            courses=[CourseRestore(subject="so", job=_job(1, "so", kind="import"), cause=None)]
        )
    )
    fake.finished[1] = _job(1, "so", kind="import")
    r = restore("so", "so", "-y")
    assert r.exit_code == 0, r.output
    assert sent(fake, "restore")[0][2] == [("so", "so-digest", False)]

    fake.calls.clear()
    r = restore("so", "nope")
    assert r.exit_code == 1 and "nope" in r.output and "[y/N]" not in r.output
    assert not sent(fake, "restore")


def test_restore_names_missing_and_waiting_files(fake):
    missing = [FileReason(file="corpus/gone.md", reason="unplugged")]
    fake.info.append(_listed("apd", missing=missing))
    fake.restored.append(
        RestoreReply(
            courses=[CourseRestore(subject="apd", job=_job(1, "apd", kind="import"), cause=None)]
        )
    )
    fake.finished[1] = _job(
        1,
        "apd",
        kind="import",
        items=[
            _item("a.md", "indexed"),
            _item("w.md", "skipped"),
            _item("gone.md", "skipped"),
        ],
    )
    r = restore("-y")
    assert r.exit_code == 0, r.output
    lines = [line.strip() for line in r.output.splitlines()]
    assert "corpus/gone.md is missing from the backup: its drive or folder isn't available" in lines
    assert "1 file waits to be indexed" in lines
    assert lines.count("run `groundly index apd`") == 1


def test_text_from_a_backup_is_printed_inert(fake):
    def clean(result):
        assert result.output.count(INERT) >= 1, result.output
        assert "\x1b" not in result.output and "\r" not in result.output

    fake.info += [
        _listed(HOSTILE, exists=True, missing=[FileReason(file=HOSTILE, reason=HOSTILE)]),
        _listed("pc", cause=HOSTILE),
    ]
    r = restore("--replace", answers="n\n")
    clean(r)
    assert f"replace {INERT}?" in r.output and f"pc: {INERT}" in r.output

    fake.replies.append(
        BackupReply(
            courses=[
                _course("apd", "failed", cause=HOSTILE),
                _course("so", missing=[FileReason(file=HOSTILE, reason=HOSTILE)]),
                _other("pc", written=HOSTILE),
            ],
            left=[HOSTILE],
        )
    )
    r = backup(answers="n\n")
    clean(r)
    assert f"written {INERT}" in r.output and f"apd: failed — {INERT}" in r.output


def test_jobs_shows_backups(fake):
    fake.finished[3] = _job(3, "apd", items=[_item("a.md", "failed", "gone")])
    fake.finished[9] = _job(9, "so", "failed", error="the drive is full")
    for n in range(10, 30):
        fake.finished[n] = _job(n, "pc")
    fake.finished[30] = _job(30, "apd", items=[_item("a.md", "failed", "gone")])
    r = run("jobs")
    assert r.exit_code == 0, r.output
    assert sent(fake, "jobs") == [("jobs", True)]
    lines = r.output.splitlines()
    assert len(lines) == 20 and lines[0] == "30  backup  apd  succeeded  1 file not copied"
    assert lines[1] == "29  backup  pc  succeeded"
    assert [line.split()[0] for line in lines] == [str(n) for n in range(30, 10, -1)]


def test_import_of_a_backup_shows_cores_message(fake):
    r = run("import", "bk")
    assert r.exit_code == 1 and "only `groundly restore` takes it" in r.output


def test_backup_with_no_course_says_so(fake, tmp_path):
    fake.replies = [BackupReply(courses=[], left=[])]
    r = CliRunner().invoke(app, ["backup", "--to", str(tmp_path)])
    assert r.exit_code == 0 and "nothing to back up" in r.output


def test_replace_says_when_the_questions_cannot_be_counted(fake):
    fake.info = [_listed("apd", exists=True, existing_questions=None, existing_tests=None)]
    r = CliRunner().invoke(app, ["restore", "/drive", "--replace"], input="n\n")
    assert "replace apd? Its questions (they can't be counted), its test history" in r.output
