"""Local, admin-supplied system files shared by the library audit and runners."""

import hashlib
import os
import re
import stat
from collections.abc import AsyncIterable
from contextlib import contextmanager
from fnmatch import fnmatchcase
from pathlib import Path
from uuid import uuid4

import anyio

from .game_platforms import (
    OPERA_BIOS,
    SUPPORTED_PLATFORMS,
    firmware_requirements,
    platform_label,
    requires_bios,
    retro_core_for,
)

_MAX_BYTES = 1024**3
_DIR_FLAGS = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
_NAMES = re.compile(r"[A-Za-z0-9][A-Za-z0-9_ ()+-]{0,100}\.[A-Za-z0-9]{2,6}")


class FirmwareConflict(Exception):
    """The admin must confirm replacement of this exact file revision."""


def _check_data(platform, name, size, data):
    if not 0 < size <= _MAX_BYTES:
        return False
    if platform != "3do":
        return True
    if name not in OPERA_BIOS or size > 2 * 1024**2:
        return False
    # Match the published libretro ROM database (not a security primitive).
    return (
        hashlib.md5(data.read(2 * 1024**2), usedforsecurity=False).hexdigest()
        == OPERA_BIOS[name]
    )


def bios_file(platform: str, file: Path) -> bool:
    if file.resolve() != file or not file.is_file():
        return False
    fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        return stat.S_ISREG(info.st_mode) and _check_data(
            platform, file.name, info.st_size, f
        )


def _matches(folder: Path, pattern: str):
    parent = folder / Path(pattern).parent
    if parent.resolve() != parent or not parent.is_dir():
        return
    leaf = Path(pattern).name
    if "*" not in leaf:
        if (parent / leaf).is_file():
            yield parent / leaf
        return
    # Only match a leaf in a known directory. Never perform a recursive scan.
    for path in parent.iterdir():
        if _NAMES.fullmatch(path.name) and fnmatchcase(path.name.lower(), leaf.lower()):
            yield path


def inspect_platform(platform: str, folder: Path) -> dict:
    groups = []
    for rule in firmware_requirements(platform):
        present: set[str] = set()
        invalid: set[str] = set()
        for pattern in rule["paths"]:
            for path in _matches(folder, pattern):
                entry = path.relative_to(folder).as_posix()
                (present if bios_file(platform, path) else invalid).add(entry)
        required = rule["requirement"] == "required" or (
            rule["requirement"] == "conditional" and requires_bios(platform)
        )
        groups.append(
            {
                **rule,
                "present": sorted(present),
                "invalid": sorted(invalid),
                "missing": required and not present,
            }
        )
    return {
        "platform": platform,
        "title": platform_label(platform),
        "core": retro_core_for(platform),
        "groups": groups,
        "missing": any(group["missing"] for group in groups),
    }


def missing_system_files(platform: str, folder: Path) -> list[str]:
    groups = inspect_platform(platform, folder)["groups"]
    return [" or ".join(group["paths"]) for group in groups if group["missing"]]


def _parts(root: Path, subdir: str) -> tuple[str, ...]:
    parts = Path(subdir).parts
    if not root.is_absolute() or root.resolve() != root or not root.is_dir():
        raise OSError("Games mount unavailable")
    if not parts or Path(subdir).is_absolute() or ".." in parts:
        raise OSError("Invalid system directory")
    return parts


def inventory(root: Path, subdir: str):
    directory = root.joinpath(*_parts(root, subdir))
    return [
        inspect_platform(platform, directory / platform)
        for platform in sorted(SUPPORTED_PLATFORMS)
        if firmware_requirements(platform)
    ]


# Only names from the server manifest may contribute directory components.
# A wildcard can change one filename, never the directory that holds it.
_TARGETS = {
    slug: [
        Path(slug, pattern)
        for group in firmware_requirements(slug)
        for pattern in group["paths"]
    ]
    for slug in SUPPORTED_PLATFORMS
}


def _validate_target(platform: str, path: str) -> tuple[tuple[str, ...], str]:
    name = os.path.basename(path)
    for target in _TARGETS.get(platform, ()):
        relative = target.relative_to(platform)
        if "*" not in target.name:
            if path == relative.as_posix():
                return target.parent.parts, target.name
            continue
        if (
            _NAMES.fullmatch(name)
            and path == (relative.parent / name).as_posix()
            and fnmatchcase(name.lower(), target.name.lower())
            and (platform != "psx" or re.fullmatch(r"scph[0-9]{3,5}\.bin", name))
        ):
            return target.parent.parts, name
    raise ValueError("This platform does not accept that system file.")


@contextmanager
def _directory(root: Path, parts):
    fd = os.open(root, _DIR_FLAGS)
    try:
        for part in parts:
            try:
                os.mkdir(part, mode=0o755, dir_fd=fd)
            except FileExistsError:
                pass
            child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _revision(folder: int, name: str) -> str | None:
    # Wildcard slots accept an admin-supplied filename. Only inspect an exact
    # entry in the open firmware directory, even for replacement checks.
    with os.scandir(folder) as entries:
        entry = next(
            (candidate for candidate in entries if candidate.name == name), None
        )
        if entry is None:
            return None
        try:
            item = entry.stat(follow_symlinks=False)
        except FileNotFoundError:
            return None
    if not stat.S_ISREG(item.st_mode) or item.st_nlink != 1:
        raise ValueError("Only a regular system file can be replaced.")
    version = (name, item.st_dev, item.st_ino, item.st_size, item.st_ctime_ns)
    return hashlib.sha256(repr(version).encode()).hexdigest()


def _commit(directory, name, temporary, expected):
    # Serialize confirmation and publication across API workers. No reader
    # (including a currently mounted game) ever sees a partial upload.
    import fcntl

    fcntl.flock(directory, fcntl.LOCK_EX)
    if _revision(directory, name) != expected:
        raise FirmwareConflict
    if expected is None:
        os.link(
            temporary,
            name,
            src_dir_fd=directory,
            dst_dir_fd=directory,
            follow_symlinks=False,
        )
    else:
        os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
    os.fsync(directory)


async def install(
    root: Path,
    subdir: str,
    platform: str,
    path: str,
    stream: AsyncIterable[bytes],
    replace: str | None = None,
) -> None:
    directories, name = _validate_target(platform, path)
    parts = (*_parts(root, subdir), *directories)
    temporary = f".streamarr-{uuid4().hex}.part"
    with _directory(root, parts) as folder:
        version = _revision(folder, name)
        if version != replace:
            raise FirmwareConflict(version)
        flags = os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_RDWR
        fd = os.open(temporary, flags, 0o600, dir_fd=folder)
        try:
            with os.fdopen(fd, "w+b") as output:
                size = 0
                async for data in stream:
                    size += len(data)
                    if size > _MAX_BYTES or (platform == "3do" and size > 2 * 1024**2):
                        raise ValueError("System file exceeds the upload limit.")
                    if data:
                        await anyio.to_thread.run_sync(output.write, data)
                await anyio.to_thread.run_sync(output.seek, 0)
                if not await anyio.to_thread.run_sync(
                    _check_data, platform, name, size, output
                ):
                    raise ValueError("Empty or invalid system file.")
                os.fchmod(fd, 0o644)
                await anyio.to_thread.run_sync(os.fsync, fd)
                await anyio.to_thread.run_sync(
                    _commit, folder, name, temporary, version
                )
        finally:
            try:
                os.unlink(temporary, dir_fd=folder)
            except FileNotFoundError:
                pass
