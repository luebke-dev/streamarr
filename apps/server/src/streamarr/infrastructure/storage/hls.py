"""HLS writer leases and session-local file cleanup."""

import logging
from pathlib import Path

from streamarr.infrastructure.storage import HLS_ROOT, HLS_SESSION_ID, hls_owner

logger = logging.getLogger(__name__)


def runner_writers(directory: Path) -> set[str]:
    """Take one snapshot per sweep, even with thousands of HLS segments."""
    return {
        path.stem.removeprefix(".runner-")
        for path in directory.glob(".runner-*")
        if path.suffix in (".lock", ".writer")
    }


def runner_owns(directory: Path, owner: str) -> bool:
    # Check immediately before cleanup as a writer can start after a scan.
    for extension in ("lock", "writer"):
        try:
            (directory / f".runner-{owner}.{extension}").lstat()
        except FileNotFoundError:
            continue
        return True
    return False


def cleanup_session_temp_files(session_id: str, temp_path: str | None = None) -> dict:
    """Remove only this session's playlist and numbered segments."""
    result: dict = {"deleted": 0, "errors": 0}
    if not HLS_SESSION_ID.fullmatch(session_id):
        logger.warning("Rejecting cleanup for invalid session_id: %r", session_id)
        return result

    directory = Path(temp_path) if temp_path is not None else HLS_ROOT
    try:
        if runner_owns(directory, session_id):
            return result
        files = [directory / f"{session_id}.m3u8"]
        files.extend(
            f
            for f in directory.glob(f"{session_id}_*.ts")
            if hls_owner(f) == session_id
        )
        for path in files:
            try:
                if runner_owns(directory, session_id):
                    break
                if path.is_file() and not path.is_symlink():
                    path.unlink()
                    result["deleted"] += 1
            except FileNotFoundError:
                continue
            except OSError as exc:
                result["errors"] += 1
                result.setdefault("details", []).append(str(exc))
    except OSError as exc:
        result["errors"] += 1
        result.setdefault("details", []).append(str(exc))
    return result
