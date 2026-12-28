"""Atomic exchange of one private working copy with its registered library file."""

from __future__ import annotations

import ctypes
import errno
import json
import os
import shutil
import stat
from pathlib import Path
from uuid import UUID

from streamarr.infrastructure.storage.files import open_regular_file, pinned_directory
from streamarr.modules.storage.services.retention_files import (
    file_identity,
    inspect_source,
    remove_source,
)

Identity = dict[str, int]
_RENAME_EXCHANGE = 2
_MAX_REPORT = 8 * 1024**2
TEMP = Path("/temp")


def output(token: str, container: str) -> Path:
    if container not in {"mp4", "mkv"}:
        raise ValueError("Invalid container")
    return TEMP / f".opt-{UUID(token).hex}.{container}"


def archive_path(path: Path, token: UUID) -> Path:
    return path.with_name(f".streamarr-{token.hex}.trash")


def check_space(folder: Path, needed: int) -> None:
    disk = shutil.disk_usage(folder)
    if disk.free - needed < max(1024**3, disk.total // 20):
        raise OSError(errno.ENOSPC, "Insufficient working space")


def report(result: Path) -> dict:
    with open_regular_file(Path(f"{result}.json")) as handle:
        raw = handle.read(_MAX_REPORT + 1)
    if len(raw) > _MAX_REPORT or not isinstance(data := json.loads(raw), dict):
        raise ValueError("Invalid output probe")
    return data


def discard_result(token: str, container: str) -> None:
    result = output(token, container)
    for artifact in (result, Path(f"{result}.json")):
        if identity := inspect_source(artifact):
            remove_source(artifact, identity)


def same_file(actual: Identity | None, expected: Identity) -> bool:
    # Exchanging two names changes ctime. Check every other identity component.
    return (
        actual is not None
        and bool(expected)
        and all(
            actual.get(k) is not None and actual[k] == expected.get(k)
            for k in (
                "filesystem_device",
                "filesystem_inode",
                "file_size",
                "modified_ns",
            )
        )
    )


def stage(
    result: Path, original: Path, token: UUID, expected: Identity, encoded: Identity
) -> Identity:
    """Copy to the original filesystem first, without giving FFmpeg write access to it."""
    backup = archive_path(original, token)
    with (
        pinned_directory(original.parent) as parent,
        open_regular_file(result) as source,
    ):
        if (
            file_identity(parent, original.name) != expected
            or inspect_source(result) != encoded
        ):
            raise ValueError("Source changed before copy")
        ref = os.stat(original.name, dir_fd=parent, follow_symlinks=False)
        if ref.st_nlink != 1 or ref.st_mode & (stat.S_ISUID | stat.S_ISGID):
            raise ValueError("Shared or special file")
        check_space(original.parent, encoded["file_size"])
        fd = os.open(
            backup.name,
            os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY,
            0o600,
            dir_fd=parent,
        )
        own = os.fstat(fd)
        try:
            with os.fdopen(fd, "wb") as target:
                if (own.st_uid, own.st_gid) != (ref.st_uid, ref.st_gid):
                    os.fchown(fd, ref.st_uid, ref.st_gid)
                shutil.copyfileobj(source, target, 1024**2)
                target.flush()
                os.fchmod(fd, stat.S_IMODE(ref.st_mode))
                with open_regular_file(original) as current:
                    for key in os.listxattr(current.fileno()):
                        if key.startswith("user.") or key == "system.posix_acl_access":
                            os.setxattr(fd, key, os.getxattr(current.fileno(), key))
                os.fsync(fd)
            copied = file_identity(parent, backup.name)
            if (
                not copied
                or copied["file_size"] != encoded["file_size"]
                or copied["filesystem_inode"] != own.st_ino
                or inspect_source(result) != encoded
            ):
                raise ValueError("Output changed while staging")
            os.fsync(parent)
            return copied
        except BaseException:
            if (
                os.stat(backup.name, dir_fd=parent, follow_symlinks=False).st_ino
                == own.st_ino
            ):
                os.unlink(backup.name, dir_fd=parent)
            raise


def _exchange(parent: int, first: str, second: str) -> None:
    # Linux renameat2 exchanges *both* existing entries or neither. If a
    # filesystem lacks support, leave the original in place.
    rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if rename is None:
        raise OSError(errno.ENOTSUP, "Atomic exchange is unavailable")
    rename.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    rename.restype = ctypes.c_int
    if rename(
        parent, os.fsencode(first), parent, os.fsencode(second), _RENAME_EXCHANGE
    ):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def exchange(
    original: Path, token: UUID, current: Identity, replacement: Identity
) -> tuple[Identity, Identity]:
    """Idempotent even if the worker stopped after rename and before DB commit."""
    stored = archive_path(original, token)
    with pinned_directory(original.parent) as parent:

        def inspect() -> tuple[Identity, Identity]:
            a, b = (
                file_identity(parent, original.name),
                file_identity(parent, stored.name),
            )
            if not a or not b:
                raise ValueError("Missing video or recovery copy")
            return a, b

        active, backup = inspect()
        if active == current and backup == replacement:
            _exchange(parent, original.name, stored.name)
            os.fsync(parent)
            active, backup = inspect()
        if not (same_file(active, replacement) and same_file(backup, current)):
            raise ValueError("Unexpected video or recovery copy")
        return active, backup
