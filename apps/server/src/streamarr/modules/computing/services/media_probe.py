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


def _open_regular_file(path: str):
    # A FIFO replacing a scanned file must not block a worker.
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError("A local media probe requires a regular file")
    return os.fdopen(fd, "rb")


async def probe_local_file(
    path: str, timeout_seconds: int = 30
) -> dict[str, Any] | None:
    """Read from a seekable descriptor. Playlists cannot fetch URLs or other files."""
    try:
        with await asyncio.to_thread(_open_regular_file, path) as source:
            process = await asyncio.create_subprocess_exec(
                "ffprobe",
                *PROBE_OPTIONS,
                "-protocol_whitelist",
                "fd",
                "-i",
                "fd:",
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
        data = json.loads(output)
        if not isinstance(data, dict) or not data.get("streams"):
            return None
        if isinstance(data.get("format"), dict):
            data["format"]["filename"] = path
        return data
    except (OSError, ValueError, TimeoutError) as exc:
        logger.warning("Local media probe failed for %s: %s", path, exc)
        return None
