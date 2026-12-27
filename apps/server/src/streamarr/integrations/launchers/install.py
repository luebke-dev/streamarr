"""Download and provision one store inside the unprivileged game session."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlsplit

from .recipes import Installer

MAX_PACKAGE = 512 * 1024 * 1024
MAX_UNPACKED = 2 * 1024**3


class SetupError(Exception):
    """A message safe to display in the game window."""


def _check_url(spec: Installer, url: str) -> None:
    target = urlsplit(url)
    allowed = (urlsplit(spec.url).hostname, *spec.redirects)
    if (
        target.scheme != "https"
        or not target.hostname
        or target.hostname not in allowed
        or target.port not in (443, None)
        or target.username is not None
        or target.fragment
    ):
        raise SetupError("The installer redirected to an unexpected address.")


class _VendorRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, spec: Installer):
        self.spec = spec

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(self.spec, newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(spec: Installer, package: Path) -> None:
    _check_url(spec, spec.url)
    # Do not inherit a proxy supplied in a game's environment.
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _VendorRedirect(spec)
    )
    request = urllib.request.Request(
        spec.url, headers={"User-Agent": "Streamarr-Runner/1"}
    )
    deadline = time.monotonic() + 900
    digest = hashlib.sha256()
    remaining = MAX_PACKAGE
    with opener.open(request, timeout=30) as response, package.open("xb") as out:
        _check_url(spec, response.geturl())
        if (
            response.status != 200
            or int(response.headers.get("Content-Length", 0)) > remaining
        ):
            raise SetupError("The installer could not be downloaded safely.")
        while chunk := response.read(256 * 1024):
            remaining -= len(chunk)
            if remaining < 0 or time.monotonic() >= deadline:
                raise SetupError("Installer size or download time limit reached.")
            digest.update(chunk)
            out.write(chunk)
    if remaining == MAX_PACKAGE or digest.hexdigest() != spec.sha256:
        raise SetupError(
            "The installer has changed. Update the runner before retrying."
        )


def fetch(spec: Installer, cache: Path) -> Path:
    """The home is player-writable. Recheck even a previously cached installer."""
    cache.mkdir(parents=True, exist_ok=True)
    package = cache / f"{spec.sha256}.{spec.package}"
    if (
        package.is_file()
        and not package.is_symlink()
        and package.stat().st_size <= MAX_PACKAGE
    ):
        with package.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() == spec.sha256:
                return package
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        pending = Path(tmp) / "pending"
        try:
            _download(spec, pending)
        except (urllib.error.URLError, HTTPException, TimeoutError) as exc:
            raise SetupError(
                "Launcher download failed. Check your connection and retry."
            ) from exc
        pending.replace(package)
    return package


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
def _preparing():
    """Give the player feedback while the first package is downloading."""
    progress = None
    if os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"):
        progress = subprocess.Popen(
            [
                "zenity",
                "--progress",
                "--title=Streamarr",
                "--pulsate",
                "--auto-close",
                "--no-cancel",
                "--text=Preparing launcher…",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
        )
    try:
        yield
    finally:
        if progress is not None:
            progress.terminate()
            progress.wait()


def _finish_install(spec: Installer, folder: Path) -> Path | None:
    """A Wine bootstrapper may leave its interactive installer in a child."""
    target = _executable(spec, folder)
    if target or spec.package not in {"exe", "msi"}:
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


def ensure_installed(spec: Installer, folder: Path, cache: Path) -> Path:
    target = _executable(spec, folder)
    if target:
        return target
    sys.stdout.write("Preparing launcher for first use\n")
    sys.stdout.flush()
    with _preparing():
        package = fetch(spec, cache)
        if spec.package not in {"exe", "msi"}:
            _native(spec, package, folder)
    if spec.package in {"exe", "msi"}:
        # Keep the vendor's installer interactive, including licence and sign-in.
        args = ["msiexec", "/i"] if spec.package == "msi" else []
        subprocess.run(["wine", *args, str(package)], check=True)
    target = _finish_install(spec, folder)
    if not target:
        raise SetupError("Installation incomplete. Use the default location and retry.")
    package.unlink(missing_ok=True)
    return target
