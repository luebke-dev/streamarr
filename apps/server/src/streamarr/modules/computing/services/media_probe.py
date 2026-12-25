"""Shared Coordinator inspection of a single media file."""

import json
import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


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
