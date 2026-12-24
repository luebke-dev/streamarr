"""Shared Coordinator inspection of a single media file."""

import json
import logging
import os
import stat
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)


def _open_without_links(path: Path, flags: int) -> int:
    """Open relative to pinned directories, even if a sidecar is replaced mid-scan."""
    if not path.name or ".." in path.parts:
        raise ValueError("Invalid local media path")
    directory = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    parent = os.open(path.anchor or ".", directory)
    try:
        for part in path.parent.parts[int(bool(path.anchor)) :]:
            child = os.open(part, directory, dir_fd=parent)
            os.close(parent)
            parent = child
        return os.open(path.name, flags | os.O_NOFOLLOW, dir_fd=parent)
    finally:
        os.close(parent)


def open_regular_file(path: str | os.PathLike, *, follow_symlinks: bool = True):
    """Open bounded media inputs without waiting on a pipe or reading a device."""
    # A FIFO replacing a scanned file must not block a worker.
    flags = os.O_RDONLY | os.O_NONBLOCK
    fd = (
        os.open(path, flags)
        if follow_symlinks
        else _open_without_links(Path(path), flags)
    )
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError("A local media probe requires a regular file")
    return os.fdopen(fd, "rb")


async def _inspect_file(
    path: str, kind: str, timeout_seconds: int, db=None, **options
) -> bytes | None:
    from streamarr.modules.computing.services import runners

    try:
        _, result = await runners.dispatch(
            "analysis",
            "analyze",
            {
                "input_path": str(path),
                "operation": {"kind": kind, **options},
            },
            db=db,
            timeout_seconds=timeout_seconds + 2,
        )
        return result.content
    except (httpx.HTTPError, runners.Unavailable, ValueError) as exc:
        logger.warning(
            "Coordinator media inspection unavailable (%s)", type(exc).__name__
        )
        return None


async def extract_cover(path: str, index: int) -> bytes | None:
    """Copy one attached picture without decoding the audio."""
    if type(index) is not int or index < 0:
        return None
    return await _inspect_file(path, "cover", 12, index=index)


async def probe_local_file(
    path: str, timeout_seconds: int = 30, *, db=None
) -> dict[str, Any] | None:
    """Inspect an item on shared storage through the selected analysis host."""
    output = await _inspect_file(path, "probe", min(timeout_seconds, 30), db=db)
    if not output:
        return None
    try:
        data = json.loads(output)
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("streams"), list)
            or not data["streams"]
            or any(not isinstance(stream, dict) for stream in data["streams"])
        ):
            return None
        if isinstance(data.get("format"), dict):
            data["format"]["filename"] = path
        return data
    except ValueError:
        logger.warning("Invalid media probe result")
        return None
