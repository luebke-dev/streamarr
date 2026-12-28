"""Report local installations and explicitly requested library observations."""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

from .catalog import BY_KEY
from .inventory import (
    FILENAME,
    LIBRARY_FILE,
    LIBRARY_LIMIT,
    LIBRARY_TITLES,
    MAX_BYTES,
    encode,
)
from .scanner import scan

OUTBOX = Path("/run/streamarr-launcher")
HOME = Path("/home/retro")


def write_report(folder: Path, data: bytes, *, library=False) -> None:
    if len(data) > (LIBRARY_LIMIT if library else MAX_BYTES):
        raise ValueError("Too many installations")
    fd, temp = tempfile.mkstemp(dir=folder, prefix=".games-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            os.fchmod(stream.fileno(), 0o640)
        os.replace(temp, folder / (LIBRARY_FILE if library else FILENAME))
    finally:
        Path(temp).unlink(missing_ok=True)


def report_library(
    store: str, games, *, status: str = "ready", new_login: bool = False
) -> None:
    """Only store IDs and titles cross the private report mount, never store credentials."""
    if not os.getenv("STREAMARR_LAUNCHER_BINDING") or not OUTBOX.is_dir():
        return
    request = os.getenv("STREAMARR_LAUNCHER_SYNC")
    watch = os.getenv("STREAMARR_LAUNCHER_REVOKE")
    try:
        if not request and watch:
            # No sync requested. Only tell the server if the old login is gone.
            # Do not overwrite that event with titles from the next account.
            if status not in {"signed_out", "login"}:
                return
            request, status, games = watch, "signed_out", []
        if not request:
            # Drop a previous receipt on the first launch after disconnect.
            (OUTBOX / LIBRARY_FILE).unlink(missing_ok=True)
            return
        rows = [[game.ref, game.title] for game in games[:LIBRARY_TITLES]]
        body = {
            "store": store,
            "request": request,
            "games": rows,
            "new_login": new_login,
            "status": "partial" if len(games) > LIBRARY_TITLES else status,
        }
        write_report(
            OUTBOX, json.dumps(body, ensure_ascii=False).encode(), library=True
        )
        if status != "login":
            # The next refresh must be requested by the player. Keep only the
            # ability to revoke the current snapshot when signing out.
            os.environ.pop("STREAMARR_LAUNCHER_SYNC", None)
            os.environ["STREAMARR_LAUNCHER_REVOKE"] = request
    except (OSError, ValueError):
        # A failed export must never prevent access to the user's launcher.
        return


def main(runtime: str) -> None:
    if os.getuid() == 0:
        # Match the game's user, never parse a player-controlled file as root.
        os.setgroups([])
        os.setgid(1000)
        os.setuid(1000)
    if os.geteuid() != 1000:
        return
    launcher = BY_KEY.get(os.environ.get("STREAMARR_LAUNCHER", ""))
    if not launcher or launcher.runner != runtime or not OUTBOX.is_dir():
        return
    os.environ.clear()
    os.chdir("/")
    last = pending = None
    while True:
        try:
            data = encode(launcher, scan(launcher, HOME))
            # The launcher may be replacing manifests at startup. Confirm
            # changes on a second pass instead of wiping a good inventory.
            if data == pending and (data != last or not (OUTBOX / FILENAME).exists()):
                write_report(OUTBOX, data)
                last = data
            pending = data
        except (OSError, ValueError, RecursionError):
            pending = None
        time.sleep(2 if pending != last else 10)
