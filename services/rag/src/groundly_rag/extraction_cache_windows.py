"""Pin Windows cache directories and open entries without following reparse points."""

from __future__ import annotations

import contextlib
import ctypes
import errno
import os
import sys
from ctypes import wintypes
from functools import cache
from importlib import import_module
from pathlib import Path
from typing import Any

LOCK_NAME = ".publication.lock"

_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_SHARE_READ = 1
_SHARE_WRITE = 2
_SHARE_DELETE = 4
_OPEN_EXISTING = 3
_OPEN_ALWAYS = 4
_READ_ATTRIBUTES = 0x80
_DIRECTORY = 0x10
_REPARSE_POINT = 0x400
_OPEN_REPARSE_POINT = 0x00200000
_BACKUP_SEMANTICS = 0x02000000
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_BINARY = getattr(os, "O_BINARY", 0)
_NO_INHERIT = getattr(os, "O_NOINHERIT", 0)


class _FileInformation(ctypes.Structure):
    _fields_ = [
        ("attributes", wintypes.DWORD),
        ("created", wintypes.FILETIME),
        ("accessed", wintypes.FILETIME),
        ("written", wintypes.FILETIME),
        ("volume", wintypes.DWORD),
        ("size_high", wintypes.DWORD),
        ("size_low", wintypes.DWORD),
        ("links", wintypes.DWORD),
        ("index_high", wintypes.DWORD),
        ("index_low", wintypes.DWORD),
    ]


@cache
def _kernel() -> Any:
    if sys.platform != "win32":
        raise OSError(errno.ENOSYS, "Windows cache operations are unavailable")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # pyrefly: ignore [missing-attribute]
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.GetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_FileInformation),
    ]
    kernel.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


def _win_error() -> OSError:
    if sys.platform == "win32":
        return ctypes.WinError()
    return OSError(errno.ENOSYS, "Windows cache operations are unavailable")


def _checked_handle(
    path: Path,
    *,
    access: int,
    share: int,
    disposition: int = _OPEN_EXISTING,
    directory: bool = False,
) -> int:
    kernel = _kernel()
    flags = _OPEN_REPARSE_POINT | (_BACKUP_SEMANTICS if directory else 0)
    handle = kernel.CreateFileW(str(path), access, share, None, disposition, flags, None)
    if handle == _INVALID_HANDLE:
        raise _win_error()
    try:
        info = _FileInformation()
        if not kernel.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise _win_error()
        if info.attributes & _REPARSE_POINT:
            raise OSError(errno.ELOOP, "cache refuses reparse points", str(path))
        if bool(info.attributes & _DIRECTORY) != directory:
            raise OSError(
                errno.ENOTDIR if directory else errno.EISDIR, "unexpected cache entry", str(path)
            )
        if not directory and info.links != 1:
            raise OSError(errno.ELOOP, "cache refuses hard links", str(path))
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    return handle


def _to_fd(handle: int, flags: int) -> int:
    try:
        return import_module("msvcrt").open_osfhandle(handle, flags | _BINARY | _NO_INHERIT)
    except BaseException:
        _kernel().CloseHandle(handle)
        raise


def open_read(path: Path) -> int:
    handle = _checked_handle(path, access=_GENERIC_READ, share=_SHARE_READ | _SHARE_DELETE)
    return _to_fd(handle, os.O_RDONLY)


def lock_byte(fd: int) -> None:
    msvcrt = import_module("msvcrt")
    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)


def open_lock_file(path: Path, *, create: bool = False) -> int:
    handle = _checked_handle(
        path,
        access=_GENERIC_READ | _GENERIC_WRITE,
        share=_SHARE_READ | _SHARE_WRITE,
        disposition=_OPEN_ALWAYS if create else _OPEN_EXISTING,
    )
    return _to_fd(handle, os.O_RDWR)


class WindowsDirectory:
    def __init__(self, path: Path, handles: list[int]) -> None:
        self.path = path
        self._handles = handles
        self._lease: int | None = None

    def lock(self, *, publishing: bool) -> None:
        # A publisher and maintenance both need sole ownership of the bucket. A busy cache
        # remains optional and the next scan can retry maintenance.
        fd = open_lock_file(self.path / LOCK_NAME, create=True)
        try:
            lock_byte(fd)
        except OSError as exc:
            os.close(fd)
            raise BlockingIOError(errno.EAGAIN, "cache bucket is in use") from exc
        self._lease = fd

    def close(self) -> None:
        if self._lease is not None:
            with contextlib.suppress(OSError):
                os.close(self._lease)
        for handle in reversed(self._handles):
            _kernel().CloseHandle(handle)


def open_dir(
    path: str | Path, *, parent: WindowsDirectory | None = None, create: bool = False
) -> WindowsDirectory:
    if parent is None:
        full = Path(path).absolute()
        directories = (*reversed(full.parents), full)
    else:
        full = parent.path / path
        directories = (full,)

    handles: list[int] = []
    try:
        for directory in directories:
            if create:
                with contextlib.suppress(FileExistsError):
                    directory.mkdir(mode=0o700)
            # Suppressing delete sharing prevents every pinned ancestor from being renamed
            # or replaced while later operations address its children by path.
            handle = _checked_handle(
                directory,
                access=_READ_ATTRIBUTES,
                share=_SHARE_READ | _SHARE_WRITE,
                directory=True,
            )
            handles.append(handle)
    except BaseException:
        for handle in reversed(handles):
            _kernel().CloseHandle(handle)
        raise
    return WindowsDirectory(full, handles)
