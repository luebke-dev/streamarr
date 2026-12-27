"""Atomic, versioned package cache shared by all players and API workers."""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import shutil
import stat
import tempfile
import time
from pathlib import Path

from ..launchers.install import SetupError
from ..launchers.recipes import Installer
from .archives import prepare_program, verified_tree
from .cores import Core
from .download import MAX_PACKAGE, download

Package = Installer | Core
ROOT = Path("/cache/runner-packages")
_RETRY_AFTER = 30


def package_key(spec: Package) -> str:
    return spec.key if isinstance(spec, Core) else spec.sha256


def _verify(spec: Package, folder: Path) -> bool:
    if folder.is_symlink() or not folder.is_dir():
        return False
    if isinstance(spec, Installer) and spec.tree_digest:
        return verified_tree(spec, folder)
    expected_names = {spec.filename}
    if isinstance(spec, Core):
        expected_names.add("release.sig")
    if {p.name for p in folder.iterdir()} != expected_names:
        return False
    binary = folder / spec.filename
    if (
        not binary.is_file()
        or binary.is_symlink()
        or not 0 < binary.stat().st_size <= MAX_PACKAGE
    ):
        return False
    try:
        expected = spec.digest(folder) if isinstance(spec, Core) else spec.sha256
    except SetupError:
        return False
    with binary.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


def _publish(spec: Package, folder: Path) -> None:
    """Stage on the same filesystem. Even after a crash only complete files are bound."""
    pending = folder.with_suffix(".partial")
    # Only the holder of this package's lock can have staged these files.
    if pending.exists():
        shutil.rmtree(pending)
    pending.mkdir(mode=0o700)
    try:
        if isinstance(spec, Core):
            spec.stage(pending)
        elif spec.tree_digest:
            prepare_program(spec, pending)
        else:
            download(spec, pending / spec.filename)
        if not _verify(spec, pending):
            raise SetupError(
                "Package contents have changed. Check for a runner update."
            )
        executables = (
            set(spec.executables)
            if isinstance(spec, Installer) and spec.tree_digest
            else {spec.filename}
        )
        for path in pending.rglob("*"):
            if path.is_symlink():
                continue
            if path.is_dir():
                path.chmod(0o755)
                continue
            runnable = path.relative_to(pending).as_posix() in executables or bool(
                path.stat().st_mode & 0o111
            )
            path.chmod(0o555 if runnable else 0o444)
            with path.open("rb") as stream:
                os.fsync(stream.fileno())
        pending.chmod(0o755)
        # Replacing a damaged copy never disturbs any other pinned version.
        with tempfile.TemporaryDirectory(dir=folder.parent) as quarantine:
            if folder.exists() or folder.is_symlink():
                folder.rename(Path(quarantine) / "invalid")
            pending.rename(folder)
    finally:
        if pending.is_dir() and not pending.is_symlink():
            shutil.rmtree(pending)


def acquire(spec: Package, root: Path = ROOT) -> str:
    """Deduplicate first use across processes and revalidate offline on reuse."""
    key = package_key(spec)
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise SetupError("Invalid package identity.")
    root.mkdir(mode=0o755, parents=True, exist_ok=True)
    if root.is_symlink():
        raise SetupError("Unsafe runner cache.")
    folder = root / key
    lock = folder.with_suffix(".lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise SetupError("Invalid runner cache lock.")
        fcntl.flock(fd, fcntl.LOCK_EX)
        if _verify(spec, folder):
            return key
        # Collapse failed concurrent attempts too. Avoid hammering a failing
        # vendor until the next deliberate retry, even across API restarts.
        failed = os.fstat(fd)
        if failed.st_size and 0 <= time.time() - failed.st_mtime < _RETRY_AFTER:
            raise SetupError("Runner preparation failed recently. Retry in 30 seconds.")
        try:
            _publish(spec, folder)
        except (SetupError, OSError):
            os.write(fd, b"!")
            raise
        os.ftruncate(fd, 0)
        return key
    finally:
        os.close(fd)
