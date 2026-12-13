"""Confined file opening for linked PDFs: every path segment is stepped with O_NOFOLLOW."""

import os
import stat
from pathlib import Path
from typing import BinaryIO, cast

from groundly_server.modules.subjects.ports import MaterialUnreadable

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class LocalMaterialFiles:
    def open_pdf(self, root: Path, relative_path: str) -> tuple[BinaryIO, int]:
        parts = relative_path.split("/")
        if any(not p or p in (".", "..") or "\x00" in p for p in parts):
            raise MaterialUnreadable("unknown material")
        *dirs, filename = parts
        dir_fd: int | None = None
        try:
            dir_fd = os.open(root, _DIR_FLAGS)
            for name in dirs:
                next_fd = os.open(name, _DIR_FLAGS, dir_fd=dir_fd)
                old_fd = dir_fd
                dir_fd = next_fd
                os.close(old_fd)
            file_fd = os.open(filename, _FILE_FLAGS, dir_fd=dir_fd)
        except (OSError, ValueError) as exc:
            raise MaterialUnreadable("unknown material") from exc
        finally:
            if dir_fd is not None:
                os.close(dir_fd)

        try:
            st = os.fstat(file_fd)
            if not stat.S_ISREG(st.st_mode):
                raise MaterialUnreadable("unknown material")
            fh = os.fdopen(file_fd, "rb")
        except OSError as exc:
            os.close(file_fd)
            raise MaterialUnreadable("unknown material") from exc
        except BaseException:
            os.close(file_fd)
            raise

        try:
            if fh.read(5) != b"%PDF-":
                raise MaterialUnreadable("unknown material")
            fh.seek(0)
        except OSError as exc:
            fh.close()
            raise MaterialUnreadable("unknown material") from exc
        except BaseException:
            fh.close()
            raise
        return cast("BinaryIO", fh), st.st_size
