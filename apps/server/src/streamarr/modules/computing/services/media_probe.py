"""Shared Coordinator inspection of a single media file."""

import json
import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class InspectionUnavailable(RuntimeError):
    """Preserve the download receipt until an analysis worker can run."""


async def _inspect_file(
    path: str, kind: str, timeout_seconds: int, db=None, *, required=False, **options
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
        if required:
            if (
                isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code == 422
            ):
                return None
            raise InspectionUnavailable("Coordinator inspection unavailable") from exc
        logger.warning(
            "Coordinator media inspection unavailable (%s)", type(exc).__name__
        )
        return None


async def verified_audio(path: str, measured_ms: int, *, db=None) -> bool:
    """Require a complete, error-free decode as well as consistent container tags."""
    return await _verified_decode(path, measured_ms, "check_audio", db)


async def verified_trailer(path: str, measured_ms: int, *, db=None) -> bool:
    return await _verified_decode(path, measured_ms, "check_trailer", db)


async def _verified_decode(path: str, measured_ms: int, operation: str, db) -> bool:
    if type(measured_ms) is not int or measured_ms <= 0:
        return False
    progress = await _inspect_file(path, operation, 120, db=db, required=True)
    if not progress:
        return False
    fields = dict(line.split(b"=", 1) for line in progress.splitlines() if b"=" in line)
    count = fields.get(b"out_time_us", b"")
    if fields.get(b"progress") != b"end" or not count.isdigit() or len(count) > 18:
        return False
    # Encoder delay, padding and VBR duration estimates are not exact.
    decoded = int(count) / 1000
    tolerance = max(120, min(2000, measured_ms * 0.01))
    return decoded > 0 and abs(decoded - measured_ms) <= tolerance


async def extract_cover(path: str, index: int) -> bytes | None:
    """Copy one attached picture without decoding the audio."""
    if type(index) is not int or index < 0:
        return None
    return await _inspect_file(path, "cover", 12, index=index)


async def probe_local_file(
    path: str, timeout_seconds: int = 30, *, db=None, required=False
) -> dict[str, Any] | None:
    """Inspect an item on shared storage through the selected analysis host."""
    output = await _inspect_file(
        path, "probe", min(timeout_seconds, 30), db=db, required=required
    )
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
