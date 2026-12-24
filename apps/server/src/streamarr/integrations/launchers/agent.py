"""Watch a single mounted home and atomically publish only its installation list."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import time
from pathlib import Path

from .catalog import BY_KEY
from .inventory import FILENAME, MAX_BYTES, encode
from .scanner import scan

OUTBOX = Path("/run/streamarr-launcher")
HOME = Path("/home/retro")


def write_report(folder: Path, data: bytes) -> None:
    if len(data) > MAX_BYTES:
        raise ValueError("Too many installations")
    fd, temp = tempfile.mkstemp(dir=folder, prefix=".games-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            os.fchmod(stream.fileno(), 0o640)
        os.replace(temp, folder / FILENAME)
    finally:
        Path(temp).unlink(missing_ok=True)


def main(runtime: str) -> None:
    if os.getuid() == 0:
        # Match the game's user, never parse a player-controlled file as root.
        os.setgroups([])
        os.setgid(1000)
        os.setuid(1000)
    if os.geteuid() != 1000:
        return
    launcher = BY_KEY.get(os.environ.get("STREAMARR_LAUNCHER", ""))
    if not launcher or launcher.image != runtime or not OUTBOX.is_dir():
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
        except (OSError, sqlite3.Error, ValueError, RecursionError):
            pending = None
        time.sleep(2 if pending != last else 10)
