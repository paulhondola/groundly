"""Filesystem boundaries shared by model installation and local readers."""

import stat
from pathlib import Path


def is_link(path: Path) -> bool:
    """Include Windows junctions, also on Python 3.11 without Path.is_junction()."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def check_directory(path: Path) -> None:
    if is_link(path):
        raise OSError(f"{path} is a link — Groundly uses only its own model folders")


def check_tree(path: Path) -> None:
    """Reject redirected descendants before reusing a revision or a partial download."""
    check_directory(path)
    if not path.is_dir():
        return
    for entry in path.iterdir():
        check_directory(entry)
        info = entry.lstat()
        if stat.S_ISDIR(info.st_mode):
            check_tree(entry)
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError(f"{entry} must be a regular file without other links")


def check_model(root: Path, name: str, folder: str) -> None:
    check_directory(root)
    check_directory(root / name)
    check_tree(root / name / folder)
