"""Shared ffprobe options and bounded local inspection of a single media file."""

import asyncio
import json
import logging
import os
import stat
from typing import Any

logger = logging.getLogger(__name__)

PROBE_OPTIONS = (
    "-v",
    "error",
    "-print_format",
    "json",
    "-show_format",
    "-show_streams",
    "-show_chapters",
)
_MAX_OUTPUT = 8 * 1024 * 1024


def open_regular_file(path: str | os.PathLike, *, follow_symlinks: bool = True):
    """Open bounded media inputs without waiting on a pipe or reading a device."""
    # A FIFO replacing a scanned file must not block a worker.
    flags = os.O_RDONLY | os.O_NONBLOCK
    if not follow_symlinks:
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError("A local media probe requires a regular file")
    return os.fdopen(fd, "rb")


async def _inspect_file(
    path: str,
    timeout_seconds: int,
    options: tuple[str, ...],
    output_options: tuple[str, ...] = (),
) -> bytes | None:
    """Bound both ffprobe JSON and embedded album covers to one file and output limit."""
    try:
        with await asyncio.to_thread(open_regular_file, path) as source:
            process = await asyncio.create_subprocess_exec(
                *options,
                "-protocol_whitelist",
                "fd",
                "-i",
                "fd:",
                *output_options,
                stdin=source,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
        try:
            async with asyncio.timeout(timeout_seconds):
                assert process.stdout is not None
                try:
                    await process.stdout.readexactly(_MAX_OUTPUT + 1)
                except asyncio.IncompleteReadError as eof:
                    output = eof.partial
                else:
                    raise ValueError("Media metadata exceeds the probe output limit")
                if await process.wait():
                    return None
        finally:
            if process.returncode is None:
                process.kill()
                await process.communicate()
        return output
    except (OSError, ValueError, TimeoutError) as exc:
        logger.warning("Local media inspection failed for %s: %s", path, exc)
        return None


async def extract_cover(path: str, index: int) -> bytes | None:
    """Copy one attached picture without decoding or transcoding the audio."""
    if type(index) is not int or index < 0:
        return None
    return await _inspect_file(
        path,
        12,
        ("ffmpeg", "-v", "error"),
        (
            "-map",
            f"0:{index}",
            "-frames:v",
            "1",
            "-c:v",
            "copy",
            "-f",
            "image2pipe",
            "pipe:1",
        ),
    )


async def probe_local_file(
    path: str, timeout_seconds: int = 30
) -> dict[str, Any] | None:
    """Read from a seekable descriptor. Playlists cannot fetch URLs or other files."""
    output = await _inspect_file(path, timeout_seconds, ("ffprobe", *PROBE_OPTIONS))
    if not output:
        return None
    try:
        data = json.loads(output)
        if not isinstance(data, dict) or not data.get("streams"):
            return None
        if isinstance(data.get("format"), dict):
            data["format"]["filename"] = path
        return data
    except ValueError as exc:
        logger.warning("Local media probe failed for %s: %s", path, exc)
        return None
