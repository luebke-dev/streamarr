"""Local filesystem operations that must stay inside a pinned directory."""

import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO


@contextmanager
def pinned_directory(path: Path) -> Iterator[int]:
    """Keep the original directory open even if a scan races a rename."""
    if ".." in path.parts:
        raise ValueError("Invalid local directory")
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    parent = os.open(path.anchor or ".", flags)
    try:
        for part in path.parts[int(bool(path.anchor)) :]:
            child = os.open(part, flags, dir_fd=parent)
            os.close(parent)
            parent = child
        yield parent
    finally:
        os.close(parent)


def open_regular_file(path: Path) -> BinaryIO:
    """Reject links, directories and devices without blocking on FIFOs."""
    if not path.name or path.name == "..":
        raise ValueError("Invalid local file")
    with pinned_directory(path.parent) as parent:
        fd = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
        )
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Expected a regular file")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
