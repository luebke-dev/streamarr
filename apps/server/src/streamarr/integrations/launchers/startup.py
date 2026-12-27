"""Keep a status window in the stream until the launcher has a real window."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import time
from pathlib import Path

from .catalog import Launcher
from .install import progress_dialog

_UPDATE = re.compile(rb"Downloading update \((\d{1,12}) of (\d{1,12}) KB\)")


def _steam_status(log: Path, started: int) -> str:
    """Read only recent bootstrap events. Never display arbitrary log content."""
    fallback = "Starting Steam…"
    try:
        fd = os.open(log, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb", buffering=0) as stream:
            info = os.fstat(fd)
            if info.st_mtime_ns < started or not stat.S_ISREG(info.st_mode):
                return fallback
            stream.seek(max(0, info.st_size - 8192))
            lines = stream.read(8192).splitlines()
    except OSError:
        return fallback
    for line in reversed(lines):
        if b"Verifying installation" in line:
            return "Checking the Steam installation…"
        if b"Download complete" in line or b"Installing update" in line:
            return "Installing the Steam update…"
        if match := _UPDATE.search(line):
            done, total = map(int, match.groups())
            if 0 <= done <= total and total:
                return f"Updating Steam · {done * 100 // total}% · {done / 1024:.0f} / {total / 1024:.0f} MiB"
        if b"Startup -" in line or b"Checking for available updates" in line:
            return "Checking for Steam updates…"
    return fallback


def _window_ready(node: dict, dialog_pid: int) -> bool:
    if node.get("pid") not in (None, 0, dialog_pid) and node.get("visible", True):
        return True
    return any(
        _window_ready(child, dialog_pid)
        for group in ("nodes", "floating_nodes")
        for child in node.get(group, ())
    )


def _wait_for_window(process, launcher: Launcher, folder: Path, started: int) -> None:
    message = f"Starting {launcher.title}…"
    with progress_dialog(message) as dialog:
        while dialog and dialog.poll() is None and process.poll() is None:
            output = subprocess.check_output(
                ["swaymsg", "-r", "-t", "get_tree"],
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            if _window_ready(json.loads(output), dialog.pid):
                break
            if launcher.key == "steam":
                current = _steam_status(folder / "logs/bootstrap_log.txt", started)
                if current != message and dialog.stdin:
                    dialog.stdin.write(f"# {current}\n".encode())
                    dialog.stdin.flush()
                    message = current
            time.sleep(0.5)


def run_launcher(command: list[str], folder: Path, launcher: Launcher) -> int:
    started = time.time_ns()
    with subprocess.Popen(command, cwd=folder) as process:
        if os.getenv("SWAYSOCK"):
            try:
                _wait_for_window(process, launcher, folder, started)
            except (OSError, ValueError, subprocess.SubprocessError):
                # If the helper is unavailable the launcher can still start.
                pass
        return process.wait()
