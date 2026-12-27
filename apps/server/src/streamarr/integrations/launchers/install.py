"""Provision a private launcher profile from a read-only server package."""

from __future__ import annotations

import contextlib
import hashlib
import os
import subprocess
import sys
import tarfile
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from .recipes import Installer

PACKAGE_DIR = Path("/run/streamarr-packages/runner")
MAX_UNPACKED = 2 * 1024**3


class SetupError(Exception):
    """A message safe to display in the game window."""


def _unpack(archive: Path, folder: Path) -> None:
    folder.mkdir()
    with tarfile.open(archive) as tar:
        remaining = MAX_UNPACKED
        for index, member in enumerate(tar):
            remaining -= member.size
            if index >= 50000 or remaining < 0:
                raise SetupError("Unexpected installer contents.")
            tar.extract(member, folder, filter="data")


def _steam_archive(package: Path, work: Path) -> Path:
    """Extract just the redistributable client from the official Debian package."""
    source = package
    for part in ("data.tar.xz", "./usr/lib/steam/bootstraplinux_ubuntu12_32.tar.xz"):
        output = work / Path(part).name
        with output.open("xb") as stream:
            subprocess.run(
                ["bsdtar", "-xOf", str(source), part],
                stdout=stream,
                check=True,
                timeout=60,
            )
        source = output
    return source


def _executable(spec: Installer, folder: Path) -> Path | None:
    for name in spec.executables:
        path = folder / name
        if path.is_file() and path.resolve().is_relative_to(folder.resolve()):
            return path
    return None


def _native(spec: Installer, package: Path, folder: Path) -> None:
    folder.parent.mkdir(parents=True, exist_ok=True)
    if folder.is_symlink() or (folder.exists() and any(folder.iterdir())):
        raise SetupError(
            "The existing launcher folder is incomplete. It was left untouched."
        )
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        work = Path(tmp)
        stage = work / "app"
        if spec.package == "appimage":
            # Extract the pinned filesystem without FUSE or executing the
            # image's own loader. Neither root nor a device mount is needed.
            if not spec.squashfs_offset:
                raise SetupError("This runner needs a verified AppImage build.")
            subprocess.run(
                [
                    "unsquashfs",
                    "-no-progress",
                    "-processors",
                    "2",
                    "-o",
                    str(spec.squashfs_offset),
                    "-d",
                    str(stage),
                    str(package),
                ],
                stdout=subprocess.DEVNULL,
                check=True,
                timeout=180,
            )
        else:
            archive = (
                _steam_archive(package, work) if spec.package == "steam" else package
            )
            _unpack(archive, stage)
        executable = _executable(spec, stage)
        if not executable or not os.access(executable, os.X_OK):
            raise SetupError(
                "The downloaded package does not contain a runnable launcher."
            )
        stage.rename(folder)


@contextmanager
def progress_dialog(message: str = "Preparing launcher…"):
    """Give the player feedback while the first package is being installed."""
    progress = None
    if os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"):
        progress = subprocess.Popen(
            [
                "zenity",
                "--progress",
                "--title=Streamarr",
                "--width=450",
                "--no-markup",
                "--pulsate",
                "--auto-close",
                "--no-cancel",
                f"--text={message}",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            env={**os.environ, "GSK_RENDERER": "cairo"},
        )
    try:
        yield progress
    finally:
        if progress is not None:
            progress.terminate()
            try:
                progress.wait(timeout=2)
            except subprocess.TimeoutExpired:
                progress.kill()
                progress.wait()
            if progress.stdin:
                with contextlib.suppress(BrokenPipeError):
                    progress.stdin.close()


def _finish_install(spec: Installer, folder: Path) -> Path | None:
    """A Wine bootstrapper may leave its interactive installer in a child."""
    target = _executable(spec, folder)
    if target or spec.package != "exe":
        return target
    if not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
        return None
    waiter = subprocess.Popen(["wineserver", "-w"])
    try:
        until = time.monotonic() + 600
        while waiter.poll() is None and time.monotonic() < until:
            if target := _executable(spec, folder):
                return target
            time.sleep(0.5)
        return _executable(spec, folder)
    finally:
        if waiter.poll() is None:
            waiter.terminate()
        waiter.wait()


def _package(spec: Installer) -> Path:
    path = PACKAGE_DIR / spec.filename
    if path.is_file() and not path.is_symlink():
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() == spec.sha256:
                return path
    raise SetupError(
        "The server package is unavailable or invalid. Retry from Streamarr."
    )


def ensure_installed(spec: Installer, folder: Path) -> Path:
    if spec.package == "tool":
        return _package(spec)
    target = _executable(spec, folder)
    if target:
        return target
    sys.stdout.write("Preparing launcher for first use\n")
    sys.stdout.flush()
    package = _package(spec)
    if spec.package == "exe":
        # The installer can ask for licence approval and private sign-in.
        subprocess.run(["wine", str(package)], check=True)
    else:
        with progress_dialog():
            _native(spec, package, folder)
    target = _finish_install(spec, folder)
    if not target:
        raise SetupError("Installation incomplete. Use the default location and retry.")
    return target
