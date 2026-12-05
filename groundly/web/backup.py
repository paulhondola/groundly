"""The page's backup and restore: one job at a time in this process, run in a thread, and the
hourly timer while the page serves.

`run_backup` records every outcome in backup-state.json itself; nothing here writes it. The
machine-wide lock in core/backup is the real guard against a terminal's backup or restore;
the job slot here only keeps this process to one job and tells the page what it is doing.
"""

import asyncio
import logging
import threading
from contextlib import ExitStack
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from groundly.core.backup import (
    BackupError,
    BusyError,
    check_destination,
    install_id,
    machine_lock,
    read_index,
    read_state,
    run_backup,
)
from groundly.core.config import ConfigKeyError, load_settings, set_key
from groundly.core.paths import discover_subjects
from groundly.core.restore import Source, inspect, open_source, restore

logger = logging.getLogger(__name__)

TIMER_SECONDS = 300
BACKUP_EVERY_SECONDS = 3600
_BUSY = "a backup or restore is already running"


class BackupRefused(Exception):
    """A page request refused before any job started; the route answers with it."""

    def __init__(self, status: int, error: str, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.status, self.error, self.detail, self.extra = status, error, detail, extra


def suggested_dir() -> str | None:
    """Google Drive for desktop's own folder, when this account has one."""
    drives = sorted(Path.home().glob("Library/CloudStorage/GoogleDrive-*/My Drive"))
    return str(drives[0] / "Groundly") if drives else None


class BackupService:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._job: str | None = None  # "backup", "restore" or "inspect"
        self._backup_error: str | None = None
        self._stack = ExitStack()  # holds the inspected source open until restore
        self._source: Source | None = None
        self._closed = False
        self._restore: dict[str, Any] = _restore_state()

    def _claim(self, job: str) -> bool:
        with self._lock:
            if self._job is not None:
                return False
            self._job = job
            return True

    def _release(self) -> None:
        with self._lock:
            self._job = None

    def _close_source(self) -> None:
        self._stack.close()
        self._stack, self._source = ExitStack(), None

    # --- backup ---

    def info(self) -> dict[str, Any]:
        settings = load_settings().backup
        state = _state_for(settings.dir)
        last = (
            {k: state.get(k) for k in ("finished_at", "ok", "error", "blocked_machine")}
            if state
            else None
        )
        return {
            "dir": settings.dir,
            "auto": settings.auto,
            "suggested_dir": suggested_dir(),
            "courses": len(discover_subjects()),
            "running": self._job == "backup",
            "error": self._backup_error,
            "last": last,
        }

    def save_settings(self, dir: str | None, auto: bool) -> None:
        try:
            # dir first: a refused folder leaves auto as it was
            set_key("backup.dir", "none" if dir is None else dir)
            set_key("backup.auto", "true" if auto else "false")
        except ConfigKeyError as exc:
            raise BackupRefused(400, "invalid_backup_dir", str(exc)) from None

    def start_backup(self, replace_foreign: bool) -> None:
        dir = load_settings().backup.dir
        if dir is None:
            raise BackupRefused(400, "no_backup_dir", "choose a backup folder first")
        dest = Path(dir)
        if not self._claim("backup"):
            raise BackupRefused(409, "busy", _BUSY)
        try:
            _precheck(dest, replace_foreign)
        except BaseException:
            self._release()
            raise
        self._backup_error = None
        # not a daemon, nor the restore's: a job in flight finishes before the process exits
        threading.Thread(
            target=self._backup_job, args=(dest, replace_foreign), name="groundly-backup"
        ).start()

    def _backup_job(self, dest: Path, replace_foreign: bool) -> None:
        try:
            run_backup(dest, replace_foreign=replace_foreign)
        except BusyError as exc:  # a terminal took the lock after the precheck
            self._backup_error = str(exc)
        except Exception:  # run_backup recorded it for the page
            logger.exception("backup to %s failed", dest)
        finally:
            self._release()

    def tick(self) -> None:
        """One timer pass: back up when auto is on and the last backup to this folder is an
        hour old. Never raises. A failed pass is recorded by run_backup with its finished_at,
        so the next try comes an hour later."""
        try:
            settings = load_settings().backup
        except (OSError, ValueError) as exc:  # a hand-edited config.toml the model refuses
            logger.warning("hourly backup skipped: config.toml is invalid: %s", exc)
            return
        if not (settings.auto and settings.dir):
            return
        if not _due(_state_for(settings.dir).get("finished_at")):
            return
        if not self._claim("backup"):
            return
        self._backup_error = None  # this run's outcome replaces the last one's
        try:
            # never replaces another machine's backup: run_backup records it as blocked
            run_backup(Path(settings.dir), replace_foreign=False)
        except (BackupError, OSError) as exc:
            logger.warning("hourly backup failed: %s", exc)
        finally:
            self._release()

    async def timer(self) -> None:
        while True:
            await asyncio.sleep(TIMER_SECONDS)
            try:
                await asyncio.to_thread(self.tick)
            except Exception:  # the timer outlives any one pass
                logger.exception("hourly backup pass failed")

    # --- restore ---

    def inspect(self, paths: list[Path]) -> dict[str, Any]:
        if not self._claim("inspect"):
            raise BackupRefused(409, "busy", _BUSY)
        try:
            with self._lock:
                self._close_source()
            stack = ExitStack()
            try:
                source = stack.enter_context(open_source(paths))
                previews, problems = inspect(source)
            except (BackupError, OSError) as exc:
                stack.close()
                raise BackupRefused(400, "invalid_backup", str(exc)) from None
            with self._lock:
                if self._closed:  # the page stopped while this was opening
                    stack.close()
                else:
                    self._stack, self._source = stack, source
            return {
                "machine": source.index.machine,
                "created_at": source.index.created_at,
                "courses": [asdict(p) for p in previews],
                "problems": problems,
            }
        finally:
            self._release()

    def start_restore(self, courses: list[str], replace: set[str], restore_config: bool) -> None:
        if not self._claim("restore"):
            raise BackupRefused(409, "busy", _BUSY)
        source = self._source
        if source is None:
            self._release()
            raise BackupRefused(409, "no_backup", "open a backup before restoring")
        self._restore = _restore_state()
        threading.Thread(
            target=self._restore_job,
            args=(source, courses, replace, restore_config),
            name="groundly-restore",
        ).start()

    def _restore_job(
        self, source: Source, courses: list[str], replace: set[str], restore_config: bool
    ) -> None:
        def on_course(name: str, _step: str) -> None:
            self._restore["current"] = name

        try:
            result = restore(
                source,
                courses,
                replace=replace,
                restore_config=restore_config,
                reembed=None,  # the page loads no model: a course on another pin is skipped
                on_course=on_course,
            )
            self._restore.update(asdict(result))
        except Exception as exc:
            logger.exception("restore failed")
            self._restore["error"] = str(exc) or type(exc).__name__
        finally:
            self._restore["current"] = None
            with self._lock:
                self._close_source()
                self._job = None

    def restore_status(self) -> dict[str, Any]:
        return {**self._restore, "running": self._job == "restore"}

    def close(self) -> None:
        """At shutdown: remove an inspected zip's extraction. A running restore closes its
        source itself when it ends."""
        with self._lock:
            self._closed = True
            if self._job != "restore":
                self._close_source()


def _restore_state() -> dict[str, Any]:
    return {"current": None, "restored": [], "skipped": {}, "failed": {}, "error": None}


def _precheck(dest: Path, replace_foreign: bool) -> None:
    """Refuse before the job starts, so the page can ask about another machine's backup."""
    try:
        check_destination(dest)
        index = read_index(dest)
        with machine_lock():  # a terminal's backup or restore: busy now, not in the job
            pass
    except BusyError as exc:
        raise BackupRefused(409, "busy", str(exc)) from None
    except (BackupError, OSError) as exc:
        raise BackupRefused(400, "invalid_backup_dir", str(exc)) from None
    if index and index.install_id != install_id() and not replace_foreign:
        raise BackupRefused(
            409,
            "foreign_backup",
            f"this folder holds a backup from {index.machine}",
            machine=index.machine,
            courses=len(index.courses),
            created_at=index.created_at,
        )


def _state_for(dir: str | None) -> dict[str, Any]:
    """The last recorded run, only when it went to this folder: a run to another folder says
    nothing about this one."""
    state = read_state()
    return state if dir and state.get("dir") == str(Path(dir)) else {}


def _due(finished_at: object) -> bool:
    if not isinstance(finished_at, str):
        return True
    try:
        last = datetime.fromisoformat(finished_at)
        age = (datetime.now(UTC) - last).total_seconds()
    except (ValueError, TypeError):  # unparseable or without a timezone
        return True
    return age < 0 or age >= BACKUP_EVERY_SECONDS  # a future time is a clock that moved back
