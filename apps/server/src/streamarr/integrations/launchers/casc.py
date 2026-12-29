"""Keep a Battle.net content store locked through Wine shutdown, including parking."""

from __future__ import annotations

import fcntl
import os
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .install import SetupError
from .scanner import game_directories

# Only a host binding can provide these mounts. Keep the directory containing
# Data stable across publications. The operator locks the very same inode.
LIVE = Path("/run/streamarr-casc")
GAME = Path("/opt/game")
RESERVE = 4 * 1024**3
_BUSY = (
    "This game data is in use. End the other session (including parked games) "
    "or wait for the Battle.net update to finish."
)


@contextmanager
def lease(directory: Path, *, writing: bool) -> Iterator[None]:
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(
                fd, (fcntl.LOCK_EX if writing else fcntl.LOCK_SH) | fcntl.LOCK_NB
            )
        except BlockingIOError as exc:
            raise SetupError(_BUSY) from exc
        yield
    finally:
        os.close(fd)


def check_space(directory: Path, required: int = 0) -> None:
    usage = os.statvfs(directory)
    if usage.f_bavail * usage.f_frsize < required + RESERVE:
        raise SetupError(
            "Not enough space for Battle.net. Free space on the game volume "
            f"to leave at least {(required + RESERVE) / 1024**3:.1f} GiB available."
        )


def _writable(directory: Path) -> bool:
    return not os.statvfs(directory).f_flag & os.ST_RDONLY and os.access(
        directory, os.W_OK | os.X_OK
    )


def _store(directory: Path, home: Path) -> Path:
    try:
        data = (directory / "Data").resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise SetupError(
            "Battle.net cannot find the game data. Check the game mount before retrying."
        ) from exc
    if not data.is_dir() or not (data.is_relative_to(home) or data == GAME / "Data"):
        raise SetupError("Check the private or read-only Battle.net game data path.")
    return data


def _is_launcher(key: str, exe: Path) -> bool:
    return key == "battlenet" or (
        not key and exe.name.casefold() in {"battle.net.exe", "battle.net launcher.exe"}
    )


def _stores(home: Path, prefix: Path, key: str, exe: Path) -> Iterator[Path]:
    if _is_launcher(key, exe):
        for folder in game_directories("battlenet", home, prefix=prefix):
            if (folder / ".build.info").is_file():
                yield _store(folder, home)
    elif not key and exe.is_absolute() and exe.is_relative_to(home):
        # Variant executables are one level below the common installation.
        for folder in (exe.parent, exe.parent.parent):
            if folder.is_relative_to(home) and (folder / ".build.info").is_file():
                yield _store(folder, home)
                break


def _lock_store(locks: ExitStack, data: Path, *, write: bool) -> None:
    if write:
        if not _writable(data) or (
            (data / "data").is_dir() and not _writable(data / "data")
        ):
            raise SetupError(
                "Battle.net cannot update read-only game data. Ask the administrator "
                "to stage the update or select a private, writable installation."
            )
        check_space(data)
    locks.enter_context(lease(data, writing=write))


@contextmanager
def session(runner: str, key: str, home: Path) -> Iterator[None]:
    managed = LIVE.is_dir()
    if runner != "wine" or (key and key != "battlenet"):
        if managed:
            raise SetupError("Select the Wine runner and a Battle.net profile.")
        yield
        return
    exe = Path(os.environ.get("GAME_EXE", ""))
    prefix = (
        home / ".wine" if key else Path(os.environ.get("WINEPREFIX") or home / ".wine")
    )
    with ExitStack() as locks:
        seen: set[tuple[int, int]] = set()
        if managed:
            updating = not LIVE.samefile(GAME)
            locks.enter_context(lease(LIVE, writing=updating))
            if not os.statvfs(LIVE).f_flag & os.ST_RDONLY:
                raise SetupError("The published game mount must be read-only.")
            if not (GAME / "Data").is_dir() or (GAME / "Data").is_symlink():
                raise SetupError(
                    "Ask the administrator to prepare a Battle.net update first."
                )
            if not updating and not os.statvfs(GAME).f_flag & os.ST_RDONLY:
                raise SetupError("The published game mount must be read-only.")
            _lock_store(locks, GAME / "Data", write=updating)
            info = (GAME / "Data").stat()
            seen.add((info.st_dev, info.st_ino))
        for data in _stores(home, prefix, key, exe):
            info = data.stat()
            identity = (info.st_dev, info.st_ino)
            if identity in seen:
                continue
            seen.add(identity)
            # Direct game executables may be able to play read-only. An
            # unmanaged store client can start a repair on its own.
            _lock_store(locks, data, write=_is_launcher(key, exe) or _writable(data))
        if not seen and _is_launcher(key, exe):
            # A first launch can download an installer before there is a game.
            check_space(home)
        yield
