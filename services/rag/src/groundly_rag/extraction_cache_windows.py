"""Pin Windows private storage directories and open files without following reparse points."""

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
_READ_CONTROL = 0x20000
_READ_ATTRIBUTES = 0x80
_DIRECTORY = 0x10
_REPARSE_POINT = 0x400
_OPEN_REPARSE_POINT = 0x00200000
_BACKUP_SEMANTICS = 0x02000000
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_BINARY = getattr(os, "O_BINARY", 0)
_NO_INHERIT = getattr(os, "O_NOINHERIT", 0)
_OWNER_SECURITY_INFORMATION = 1
_DACL_SECURITY_INFORMATION = 4
_SE_FILE_OBJECT = 1
_SDDL_REVISION = 1
_TOKEN_USER = 1
_INSUFFICIENT_BUFFER = 122
# Owner Rights, Local System and built-in Administrators. Child files and directories inherit
# these grants. Protect the directory itself from inheriting grants from arbitrary parents.
_PRIVATE_ACES = ("A;OICI;FA;;;SY)", "A;OICI;FA;;;BA)", "A;OICI;FA;;;OW)")
_PRIVATE_DACL = "D:P" + "".join(f"({ace}" for ace in _PRIVATE_ACES)


class PrivateDirectoryError(PermissionError):
    """The directory ACL does not meet the private-storage policy."""


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.DWORD),
        ("descriptor", ctypes.c_void_p),
        ("inherit_handle", wintypes.BOOL),
    ]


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
    kernel.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_SecurityAttributes)]
    kernel.CreateDirectoryW.restype = wintypes.BOOL
    kernel.GetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_FileInformation),
    ]
    kernel.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    return kernel


@cache
def _security() -> Any:
    if sys.platform != "win32":
        raise OSError(errno.ENOSYS, "Windows storage operations are unavailable")
    security = ctypes.WinDLL("advapi32", use_last_error=True)  # pyrefly: ignore [missing-attribute]
    pointer = ctypes.c_void_p
    security.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(pointer),
        ctypes.POINTER(wintypes.DWORD),
    ]
    security.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    security.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        pointer,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(pointer),
        ctypes.POINTER(wintypes.DWORD),
    ]
    security.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL
    security.GetSecurityInfo.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        pointer,
        pointer,
        pointer,
        pointer,
        ctypes.POINTER(pointer),
    ]
    security.GetSecurityInfo.restype = wintypes.DWORD
    security.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        pointer,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    security.GetTokenInformation.restype = wintypes.BOOL
    security.ConvertSidToStringSidW.argtypes = [pointer, ctypes.POINTER(pointer)]
    security.ConvertSidToStringSidW.restype = wintypes.BOOL
    return security


def _win_error(code: int | None = None) -> OSError:
    if sys.platform == "win32":
        return ctypes.WinError(ctypes.get_last_error() if code is None else code)
    return OSError(errno.ENOSYS, "Windows cache operations are unavailable")


def create_private_dir(path: Path) -> None:
    """Create a new directory with a protected Windows DACL, independent of Python's mkdir."""
    kernel = _kernel()
    security = _security()
    descriptor = ctypes.c_void_p()
    if not security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        _PRIVATE_DACL, _SDDL_REVISION, ctypes.byref(descriptor), None
    ):
        raise _win_error()
    try:
        attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
        if not kernel.CreateDirectoryW(str(path), ctypes.byref(attributes)):
            raise _win_error()
    finally:
        kernel.LocalFree(descriptor)


@cache
def _process_user_sid() -> str:
    security = _security()
    # GetCurrentProcessToken returns the pseudo-handle (HANDLE)-4. TOKEN_USER is a
    # SID_AND_ATTRIBUTES structure whose first field points to the user's SID.
    token = wintypes.HANDLE(-4)
    size = wintypes.DWORD()
    if not security.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(size)):
        error = _win_error()
        if getattr(error, "winerror", None) != _INSUFFICIENT_BUFFER:
            raise error
    user = ctypes.create_string_buffer(size.value)
    if not security.GetTokenInformation(token, _TOKEN_USER, user, size, ctypes.byref(size)):
        raise _win_error()
    sid = ctypes.c_void_p.from_buffer(user)
    sid_text = ctypes.c_void_p()
    if not security.ConvertSidToStringSidW(sid, ctypes.byref(sid_text)):
        raise _win_error()
    try:
        return ctypes.wstring_at(sid_text)
    finally:
        _kernel().LocalFree(sid_text)


def _verify_private_dir(handle: int, directory: Path) -> None:
    kernel = _kernel()
    security = _security()
    descriptor = ctypes.c_void_p()
    flags = _OWNER_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION
    code = security.GetSecurityInfo(
        handle, _SE_FILE_OBJECT, flags, None, None, None, None, ctypes.byref(descriptor)
    )
    if code:
        raise _win_error(code)
    try:
        sddl = ctypes.c_void_p()
        if not security.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            descriptor, _SDDL_REVISION, flags, ctypes.byref(sddl), None
        ):
            raise _win_error()
        try:
            owner, _, dacl = ctypes.wstring_at(sddl).partition("D:")
        finally:
            kernel.LocalFree(sddl)
    finally:
        kernel.LocalFree(descriptor)
    control, *aces = dacl.split("(")
    if (
        owner not in ("O:BA", "O:SY", f"O:{_process_user_sid()}")
        or control not in ("P", "PAI", "PAR", "PARAI")
        or sorted(aces) != sorted(_PRIVATE_ACES)
    ):
        raise PrivateDirectoryError(
            errno.EACCES, "storage directory is not private", str(directory)
        )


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
            raise OSError(errno.ELOOP, "private storage refuses reparse points", str(path))
        if bool(info.attributes & _DIRECTORY) != directory:
            raise OSError(
                errno.ENOTDIR if directory else errno.EISDIR, "unexpected storage entry", str(path)
            )
        if not directory and info.links != 1:
            raise OSError(errno.ELOOP, "private storage refuses hard links", str(path))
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
    path: str | Path,
    *,
    parent: WindowsDirectory | None = None,
    create: bool = False,
    private: bool = False,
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
            needs_private_acl = private and directory == full
            # Suppressing delete sharing prevents every pinned ancestor from being renamed
            # or replaced while later operations address its children by path.
            access = _READ_ATTRIBUTES | (_READ_CONTROL if needs_private_acl else 0)
            share = _SHARE_READ | _SHARE_WRITE
            try:
                handle = _checked_handle(directory, access=access, share=share, directory=True)
            except FileNotFoundError:
                if not create:
                    raise
                with contextlib.suppress(FileExistsError):
                    create_private_dir(directory)
                handle = _checked_handle(directory, access=access, share=share, directory=True)
            handles.append(handle)
            if needs_private_acl:
                _verify_private_dir(handle, directory)
    except BaseException:
        for handle in reversed(handles):
            _kernel().CloseHandle(handle)
        raise
    return WindowsDirectory(full, handles)
