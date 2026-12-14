"""OS process memory measurement: physical footprint on macOS, resident size elsewhere."""

import ctypes
import sys

import psutil

_MB = 1024 * 1024
_RUSAGE_INFO_V4 = 4
_PHYS_FOOTPRINT_INDEX = 9


def _load_libproc() -> ctypes.CDLL | None:
    if sys.platform != "darwin":
        return None
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    lib.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    lib.proc_pid_rusage.restype = ctypes.c_int
    return lib


_LIBPROC = _load_libproc()


def _memory_bytes(pid: int) -> int | None:
    if pid <= 0:
        return None
    if _LIBPROC is not None:
        info = (ctypes.c_uint64 * 64)()  # rusage_info_v4: 16-byte uuid, then uint64 fields
        if _LIBPROC.proc_pid_rusage(pid, _RUSAGE_INFO_V4, ctypes.byref(info)) != 0:
            return None
        return int(info[_PHYS_FOOTPRINT_INDEX])
    try:
        return int(psutil.Process(pid).memory_info().rss)
    except psutil.Error:
        return None


def memory_mb(pid: int) -> int | None:
    """Memory held by `pid` in MB, or None when the process is gone or unreadable."""
    total = _memory_bytes(pid)
    return None if total is None else round(total / _MB)


def children_mb(pid: int) -> int | None:
    """Total memory held by descendants of `pid` in MB, or None when none are readable."""
    if pid <= 0:
        return None
    try:
        descendants = psutil.Process(pid).children(recursive=True)
    except psutil.Error:
        return None
    if not descendants:
        return None
    total = 0
    measured = 0
    for child in descendants:
        child_bytes = _memory_bytes(child.pid)
        if child_bytes is not None:
            total += child_bytes
            measured += 1
    return None if measured == 0 else round(total / _MB)


class SystemProcessMemory:
    """Adapter implementing the system module's ProcessMemory port."""

    def memory_mb(self, pid: int) -> int | None:
        return memory_mb(pid)

    def children_mb(self, pid: int) -> int | None:
        return children_mb(pid)
