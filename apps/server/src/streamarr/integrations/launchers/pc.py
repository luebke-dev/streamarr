"""Per-title settings for direct games. Never copy a complete game installation."""

from __future__ import annotations

import filecmp
import hashlib
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import private_data
from .install import SetupError

_MODULES = {".exe", ".dll"}
_CONFIG = {".ini", ".cfg", ".txt", ".json"}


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
        # A published configuration is read-only. Its private copy is editable.
        if src.suffix.lower() in _CONFIG:
            staged.chmod(0o600)
        staged.replace(dst)


def _workspace(
    source: Path,
    home: Path,
    *,
    private: dict[Path, Path] | None = None,
    split: tuple[Path, ...] = (),
    writable: tuple[str, ...] = (),
    writable_bytes: int = 0,
) -> Path:
    if not os.statvfs(source).f_flag & os.ST_RDONLY or home.is_relative_to(source):
        raise SetupError("The private working copy needs a read-only game directory.")
    key = hashlib.sha256(os.fsencode(source))
    seeds: set[Path] = set()
    for name in sorted(writable):
        if any(part in {"", ".", ".."} for part in name.split("/")):
            raise SetupError("Invalid private data path.")
        seeds.add(source / name)
        key.update(b"\0" + os.fsencode(name))
    folder = home / f".streamarr-game-{key.hexdigest()[:24]}"
    workspace = _Workspace(private or {}, split, home, seeds)
    if seeds and not folder.exists():
        workspace.create(source, folder, writable_bytes)
    else:
        workspace.populate(source, folder)
    return folder


class _Workspace:
    """Materialize only ancestors of declared writable branches and small settings."""

    def __init__(
        self,
        branches: dict[Path, Path],
        split: tuple[Path, ...],
        home: Path,
        seeds: set[Path],
    ):
        self.home = home
        self.branches = branches
        self.split = (*branches, *split, *seeds)
        self.seeds = seeds
        self.remaining = private_data.MAX_BYTES
        self.entries = 0
        self.seeding = False
        self.pending = seeds.copy()
        self.copied = 0

    def create(self, source: Path, folder: Path, size: int) -> None:
        # The runner holds the profile lock. A failed first run leaves no
        # half-populated workspace that could be mistaken for player changes.
        self.remaining = min(
            self.remaining, shutil.disk_usage(self.home).free - private_data.RESERVE
        )
        if folder.is_symlink() or size < 0 or self.remaining < size:
            raise SetupError("Check available space for private game data.")
        self.seeding = True
        with tempfile.TemporaryDirectory(dir=self.home) as stage:
            build = Path(stage) / "workspace"
            self.populate(source, build)
            if self.pending or self.copied != size:
                raise SetupError("The selected game data has changed.")
            build.rename(folder)

    def populate(self, base: Path, out: Path, *, seed: bool = False) -> None:
        if (
            out.is_symlink()
            or base.is_symlink()
            or (base.exists() and not base.is_dir())
        ):
            raise SetupError("Check the private game folder.")
        out.mkdir(mode=0o700, exist_ok=True)
        names = {
            p.parts[len(base.parts)]
            for p in self.branches
            if p != base and p.is_relative_to(base)
        }
        if base.exists():
            for child in base.iterdir():
                self.entries += 1
                if (
                    self.entries > private_data.MAX_ENTRIES
                    or child.is_symlink()
                    or not (child.is_dir() or child.is_file())
                ):
                    raise SetupError(
                        "Unsupported entry in the read-only game directory."
                    )
                names.add(child.name)
        for name in sorted(names):
            src, dst = base / name, out / name
            self._entry(src, dst, seed)

    def _entry(self, src: Path, dst: Path, seed: bool) -> None:
        if src in self.seeds:
            # Even an intentional deletion in the private folder persists.
            if not self.seeding:
                return
            self.pending.remove(src)
            seed = True
        if src in self.branches:
            self._private(src, dst)
        elif (seed and src.is_dir()) or (
            not seed and any(path.is_relative_to(src) for path in self.split)
        ):
            self.populate(src, dst, seed=seed)
        elif seed or (src.is_file() and src.suffix.lower() in _MODULES | _CONFIG):
            self._materialize(src, dst, seed)
        elif not (dst.is_symlink() and dst.readlink() == src):
            if dst.is_symlink() or dst.exists():
                raise SetupError("Check the private game folder for conflicting files.")
            dst.symlink_to(src, target_is_directory=src.is_dir())

    def _materialize(self, src: Path, dst: Path, seed: bool) -> None:
        size = src.stat().st_size
        self.remaining -= size
        if self.remaining < 0:
            raise SetupError("Private game modules exceed the working copy limit.")
        if seed:
            private_data.copy_seed(src, dst)
            self.copied += size
        else:
            _copy_file(src, dst)

    def _private(self, src: Path, dst: Path) -> None:
        # A reset only replaces this player's link to the mod directory.
        replacement = self.branches[src]
        if src.exists() and not src.is_dir():
            raise SetupError("Private game paths must be directories.")
        base = self.home
        for part in replacement.relative_to(self.home).parts:
            base = base / part
            if part in {"", ".", ".."} or base.is_symlink():
                raise SetupError("Unsafe player folder.")
            base.mkdir(mode=0o700, exist_ok=True)
        if dst.is_symlink() and dst.readlink() != replacement:
            old = dst.readlink()
            if not old.is_relative_to(self.home / "streamarr-mods"):
                raise SetupError("Check the private game folder for conflicting files.")
            dst.unlink()
        if not dst.is_symlink():
            dst.symlink_to(replacement, target_is_directory=True)


def working_directory(command: list[str], runner: str, home: Path) -> Path:
    index = 1 if runner in {"wine", "proton"} else 0
    exe = Path(command[index])
    folder = Path(os.environ.get("GAME_WORKING_DIR") or exe.parent)
    if not folder.is_absolute() or not folder.is_dir():
        raise SetupError("Select an existing, absolute game working directory.")
    if os.environ.get("STREAMARR_BUILD_PHASE") in {"test", "play"}:
        from .managed import prepare_player

        return prepare_player(command, runner, home, folder)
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
