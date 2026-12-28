"""Opt-in GE-Proton for the Linux runner. No network installers here."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .install import PACKAGE_DIR, SetupError, progress_dialog


@dataclass(frozen=True)
class Build:
    """A pinned GE release and the matching container runtime required by UMU."""

    version: str
    ge: str
    runtime: str
    platform: str
    umu: str

    @property
    def tool(self) -> Path:
        return PACKAGE_DIR.parent / "proton" / self.ge

    @property
    def root(self) -> Path:
        return PACKAGE_DIR.parent / "runtime" / self.runtime


DEFAULT = Build(
    "11-20",
    "GE-Proton11-20-x86_64",
    "SteamLinuxRuntime_4",
    "steamrt4_platform_4.0.20261110.268882",
    "steamrt4",
)
SNIPER = Build(
    "10-28",
    "GE-Proton10-28",
    "SteamLinuxRuntime_sniper",
    "sniper_platform_3.0.20261110.268881",
    "steamrt3",
)
BUILDS = {item.version: item for item in (DEFAULT, SNIPER)}


def selected(env: Mapping[str, str]) -> Build:
    try:
        return BUILDS[env.get("STREAMARR_PROTON_VERSION", DEFAULT.version)]
    except KeyError as exc:
        raise SetupError("Select an available GE-Proton version.") from exc


def expose_to_steam(steam: Path, *, enabled: bool = True) -> None:
    """Only maintain links owned by Streamarr, preserving other tools."""
    directory = steam / "compatibilitytools.d"
    if directory.is_symlink():
        if not enabled:
            return
        raise SetupError("Check the Steam compatibility tools directory.")
    chosen = selected(os.environ) if enabled else None
    if chosen:
        directory.mkdir(exist_ok=True)
        target = directory / chosen.ge
        if not target.is_symlink() and not target.exists():
            target.symlink_to(chosen.tool, target_is_directory=True)
        elif not target.is_symlink() or target.readlink() != chosen.tool:
            raise SetupError(
                "This GE-Proton version is already managed by your Steam profile."
            )
    for build in BUILDS.values():
        stale = directory / build.ge
        if build != chosen and stale.is_symlink() and stale.readlink() == build.tool:
            stale.unlink()


def _runtime(work: Path, build: Build) -> None:
    """Give pressure-vessel a writable lock and private scratch files.

    Its runtime uses hard links into files/ and writes a per-session .ref
    lock. Use copy-on-write where available and never modify the shared files.
    """
    folder = work / "umu" / build.umu
    source = build.root / build.platform
    platform = folder / build.platform
    platform.mkdir(parents=True)
    for name in ("_v2-entry-point", "run"):
        subprocess.run(
            ["cp", "--", str(build.root / name), str(folder / name)], check=True
        )
    (folder / "umu").symlink_to("_v2-entry-point")
    for name in ("pressure-vessel", "toolmanifest.vdf", "VERSIONS.txt", "mtree.txt.gz"):
        (folder / name).symlink_to(build.root / name)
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
            str(build.root / "pressure-vessel/bin/pv-verify"),
            "--quiet",
            "--minimized-runtime",
            str(platform / "files"),
        ],
        check=True,
    )
    (folder / ".installed.ok").write_text("ok\n")


@contextmanager
def environment(executable: Path, home: Path) -> Iterator[dict[str, str]]:
    """One validated, private runtime across all steps in the same attempt."""
    build = selected(os.environ)
    if executable.suffix.lower() != ".exe" or (home / ".proton").is_symlink():
        raise SetupError("Select a Windows executable and a private GE-Proton profile.")
    # Temporary files are never shared between accounts. Both software
    # packages are shared read-only by all concurrent sessions on this server.
    with tempfile.TemporaryDirectory(prefix="streamarr-proton-") as directory:
        work = Path(directory)
        variable = work / "var"
        variable.mkdir()
        with progress_dialog("Preparing GE-Proton…"):
            _runtime(work, build)
        yield {
            "UMU_FOLDERS_PATH": str(work),
            "UMU_RUNTIME_UPDATE": "0",
            "GAMEID": "umu-default",
            "PROTONPATH": str(build.tool),
            "WINEPREFIX": str(home / ".proton"),
            "PRESSURE_VESSEL_VARIABLE_DIR": str(variable),
            "STEAM_LINUX_RUNTIME_LOG_DIR": str(variable),
            "PROTONFIXES_DISABLE_UPSCALERS": "1",
            # Xalia requires a physical display. Coordinator provides input.
            "PROTON_USE_XALIA": "0",
        }


def run_game(command: list[str], home: Path, *, cwd: Path | None = None) -> int:
    executable = Path(command[0])
    with environment(executable, home) as env:
        return subprocess.run(
            ["umu-run", *command],
            cwd=cwd or executable.parent,
            env={**os.environ, **env},
        ).returncode
