"""Per-title settings for direct games. Never copy a complete game installation."""

from __future__ import annotations

import filecmp
import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path

from .install import SetupError

_MODULES = {".exe", ".dll"}
_CONFIG = {".ini", ".cfg", ".txt", ".json"}
_MAX_COPY = 512 * 1024**2


def _copy_file(src: Path, dst: Path) -> None:
    if dst.is_symlink() or (dst.exists() and not dst.is_file()):
        raise SetupError("Check the private game folder for conflicting files.")
    if dst.exists() and (
        src.suffix.lower() not in _MODULES or filecmp.cmp(src, dst, shallow=False)
    ):
        return
    # Interrupted updates leave the last complete module available. Never
    # replace a player's configuration or write into the shared installation.
    with tempfile.TemporaryDirectory(dir=dst.parent) as temp:
        staged = Path(temp) / "file"
        shutil.copy(src, staged, follow_symlinks=False)
        staged.replace(dst)


def _workspace(source: Path, home: Path) -> Path:
    if not os.statvfs(source).f_flag & os.ST_RDONLY or home.is_relative_to(source):
        raise SetupError("The private working copy needs a read-only game directory.")
    key = hashlib.sha256(os.fsencode(source)).hexdigest()[:24]
    folder = home / f".streamarr-game-{key}"
    if folder.is_symlink():
        raise SetupError("Check the private game folder.")
    folder.mkdir(mode=0o700, exist_ok=True)
    remaining = _MAX_COPY
    for index, src in enumerate(source.iterdir()):
        if index >= 8192 or src.is_symlink() or not (src.is_dir() or src.is_file()):
            raise SetupError("Unsupported entry in the read-only game directory.")
        dst = folder / src.name
        if src.is_file() and src.suffix.lower() in _MODULES | _CONFIG:
            remaining -= src.stat().st_size
            if remaining < 0:
                raise SetupError("Private game modules exceed the working copy limit.")
            _copy_file(src, dst)
        elif not (dst.is_symlink() and dst.readlink() == src):
            if dst.is_symlink() or dst.exists():
                raise SetupError("Check the private game folder for conflicting files.")
            dst.symlink_to(src, target_is_directory=src.is_dir())
    return folder


def working_directory(command: list[str], runner: str, home: Path) -> Path:
    index = 1 if runner == "wine" else 0
    exe = Path(command[index])
    folder = Path(os.environ.get("GAME_WORKING_DIR") or exe.parent)
    if not folder.is_absolute() or not folder.is_dir():
        raise SetupError("Select an existing, absolute game working directory.")
    if os.environ.get("STREAMARR_GAME_WORKSPACE") == "1":
        if exe.parent != folder or exe.suffix.lower() != ".exe":
            raise SetupError(
                "Select a Windows executable in the read-only game directory."
            )
        folder = _workspace(folder.resolve(), home)
        command[index] = str(folder / exe.name)
    return folder


def configure_nvapi() -> None:
    if os.environ.get("DXVK_ENABLE_NVAPI") != "1":
        return
    os.environ.setdefault("DXVK_CONFIG", "dxgi.hideNvidiaGpu = False")
    if os.environ.get("DXVK_NVAPI_DRIVER_VERSION"):
        return
    try:
        version = Path("/proc/driver/nvidia/version").read_text()
    except OSError:
        return
    if match := re.search(r"\b(\d{3})\.(\d{2})\b", version):
        os.environ["DXVK_NVAPI_DRIVER_VERSION"] = "".join(match.groups())
