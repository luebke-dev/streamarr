"""Paths shared by the API, worker and Coordinator containers."""

import re
from pathlib import Path

# Only the host mount changes. All runners write to the same container path.
HLS_ROOT = Path("/temp")

# Generated manifests, segments and writer leases share the same identifier.
HLS_SESSION_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
HLS_SEGMENT = re.compile(rf"({HLS_SESSION_ID.pattern})_[0-9]{{3,10}}\.ts")


def hls_owner(path: Path) -> str | None:
    """Match exactly the playlist or a numbered segment of one session."""
    if path.suffix == ".m3u8" and HLS_SESSION_ID.fullmatch(path.stem):
        return path.stem
    match = HLS_SEGMENT.fullmatch(path.name)
    return match[1] if match else None
