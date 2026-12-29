"""Bounded first-run data for games that edit files beside the program."""

from __future__ import annotations

import errno
import fcntl
import os
import shutil
from pathlib import Path

from .install import SetupError

MAX_BYTES = 512 * 1024**2
MAX_ENTRIES = 8192
RESERVE = 64 * 1024**2
# Only data may be seeded. A reviewed program and its modules must always
# come from the verified build, including on the second and later starts.
_PROGRAMS = {
    ".exe",
    ".com",
    ".dll",
    ".msi",
    ".scr",
    ".ocx",
    ".sys",
    ".so",
    ".sh",
    ".bat",
    ".cmd",
    ".ps1",
    ".py",
    ".vbs",
    ".desktop",
}


def data_file(path: Path) -> bool:
    return path.suffix.lower() not in _PROGRAMS and ".so." not in path.name.lower()


def _prefixes(paths: list[str]) -> dict[str, str]:
    # Only index declared paths. The verified build may have 100,000 files.
    prefixes: dict[str, str] = {}
    for value in paths:
        prefix = ""
        for part in value.split("/"):
            prefix = f"{prefix}/{part}" if prefix else part
            if prefixes.setdefault(prefix.casefold(), prefix) != prefix:
                raise ValueError("private_path_conflict")
    return prefixes


def _selection(path: str, prefixes: dict[str, str], editable: set[str]) -> str | None:
    prefix = ""
    for part in path.split("/"):
        prefix = f"{prefix}/{part}" if prefix else part
        canonical = prefixes.get(prefix.casefold())
        if canonical is None:
            return None
        # A differently cased directory creates a second path on Linux.
        if prefix != canonical:
            raise ValueError("private_path_conflict")
        if prefix in editable:
            return prefix
    # A file occupies a directory needed by a private branch.
    raise ValueError("private_path_conflict")


def validate(
    names: list[str], rows: list[dict], *, folders: list[str] | None = None
) -> int:
    """Check complete branches of the sealed manifest before testing a draft."""
    prefixes = _prefixes([*(folders or ()), *names])
    if not prefixes:
        return 0
    editable = set(names)
    size = count = 0
    found: set[str] = set()
    for row in rows:
        path = row["path"]
        selected = _selection(path, prefixes, editable)
        if selected is None:
            continue
        if row["kind"] != "data" or not data_file(Path(path)):
            raise ValueError("invalid_writable")
        found.add(selected)
        count += 1
        size += row["size"]
        if size > MAX_BYTES or count > MAX_ENTRIES:
            raise ValueError("writable_limit")
    if len(found) != len(names):
        raise ValueError("invalid_writable")
    return size


def try_reflink(source_fd: int, target_fd: int) -> bool:
    """Clone without linking the inode. Never hide space or I/O errors."""
    try:
        fcntl.ioctl(target_fd, getattr(fcntl, "FICLONE", 0x40049409), source_fd)
    except OSError as exc:
        if exc.errno not in {
            errno.EXDEV,
            errno.ENOTTY,
            errno.EINVAL,
            errno.EOPNOTSUPP,
            errno.ENOSYS,
        }:
            raise
        return False
    return True


def copy_seed(src: Path, dst: Path) -> None:
    """Try a reflink on a compatible filesystem, never a hard link."""
    if not data_file(src):
        raise SetupError("Select private data files only.")
    with src.open("rb") as reader, dst.open("xb") as writer:
        if reader.read(4).startswith((b"MZ", b"\x7fELF", b"#!")):
            raise SetupError("Select private data files only.")
        reader.seek(0)
        if not try_reflink(reader.fileno(), writer.fileno()):
            shutil.copyfileobj(reader, writer)
        os.fchmod(writer.fileno(), 0o600)
