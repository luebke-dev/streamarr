"""Opt-in GE-Proton for the Linux runner. No network installers here."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from .install import PACKAGE_DIR, SetupError, progress_dialog

GE_VERSION = "GE-Proton11-20-x86_64"
STEAM_RUNTIME = "SteamLinuxRuntime_4"
PLATFORM = "steamrt4_platform_4.0.20261110.268882"
PROTON = PACKAGE_DIR.parent / "proton" / GE_VERSION
RUNTIME = PACKAGE_DIR.parent / "runtime" / STEAM_RUNTIME


def expose_to_steam(steam: Path, *, enabled: bool = True) -> None:
    """Let Steam select compatibility tools per title, without replacing user installs."""
    directory = steam / "compatibilitytools.d"
    if not enabled:
        # A player may have their own GE builds. Only remove our exact link.
        target = directory / GE_VERSION
        if (
            not directory.is_symlink()
            and target.is_symlink()
            and target.readlink() == PROTON
        ):
            target.unlink()
        return
    if directory.is_symlink():
        raise SetupError("Check the Steam compatibility tools directory.")
    directory.mkdir(exist_ok=True)
    target = directory / GE_VERSION
    if target.is_symlink() and target.readlink() == PROTON:
        return
    if target.exists() or target.is_symlink():
        raise SetupError(
            "This GE-Proton version is already managed by your Steam profile."
        )
    target.symlink_to(PROTON, target_is_directory=True)


def _runtime(work: Path) -> None:
    """Give pressure-vessel a writable lock and private scratch files.

    Its runtime uses hard links into files/ and writes a per-session .ref
    lock. Use copy-on-write where available and never modify the shared files.
    """
    folder = work / "umu" / "steamrt4"
    source = RUNTIME / PLATFORM
    platform = folder / PLATFORM
    platform.mkdir(parents=True)
    for name in ("_v2-entry-point", "run"):
        subprocess.run(
            ["cp", "--", str(RUNTIME / name), str(folder / name)], check=True
        )
    (folder / "umu").symlink_to("_v2-entry-point")
    for name in ("pressure-vessel", "toolmanifest.vdf", "VERSIONS.txt", "mtree.txt.gz"):
        (folder / name).symlink_to(RUNTIME / name)
    for name in ("metadata", "usr-mtree.txt.gz"):
        (platform / name).symlink_to(source / name)
    subprocess.run(
        [
            "cp",
            "-R",
            "--reflink=auto",
            "--",
            str(source / "files"),
            str(platform / "files"),
        ],
        check=True,
    )
    # The shared cache is immutable. Only the private lock is writable.
    lock = platform / "files" / ".ref"
    if lock.is_symlink() or not lock.is_file():
        raise SetupError("The Steam runtime is incomplete.")
    lock.chmod(0o600)
    subprocess.run(
        [
            str(RUNTIME / "pressure-vessel/bin/pv-verify"),
            "--quiet",
            "--minimized-runtime",
            str(platform / "files"),
        ],
        check=True,
    )
    (folder / ".installed.ok").write_text("ok\n")


def run_game(command: list[str], home: Path) -> int:
    executable = Path(command[0])
    if executable.suffix.lower() != ".exe" or (home / ".proton").is_symlink():
        raise SetupError("Select a Windows executable and a private GE-Proton profile.")
    # Temporary files are never shared between accounts. Both software
    # packages are shared read-only by all concurrent sessions on this server.
    with tempfile.TemporaryDirectory(prefix="streamarr-proton-") as directory:
        work = Path(directory)
        variable = work / "var"
        variable.mkdir()
        with progress_dialog("Preparing GE-Proton…"):
            _runtime(work)
        env = {
            **os.environ,
            "UMU_FOLDERS_PATH": str(work),
            "UMU_RUNTIME_UPDATE": "0",
            "GAMEID": "umu-default",
            "PROTONPATH": str(PROTON),
            "WINEPREFIX": str(home / ".proton"),
            "PRESSURE_VESSEL_VARIABLE_DIR": str(variable),
            "STEAM_LINUX_RUNTIME_LOG_DIR": str(variable),
            "PROTONFIXES_DISABLE_UPSCALERS": "1",
            # Xalia requires a physical display. Coordinator provides input.
            "PROTON_USE_XALIA": "0",
        }
        return subprocess.run(
            ["umu-run", *command], cwd=executable.parent, env=env
        ).returncode
