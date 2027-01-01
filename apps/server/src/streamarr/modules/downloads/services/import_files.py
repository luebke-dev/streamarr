"""Discover the files in one delivery, respecting its manifest and mount latency."""

import asyncio
import logging
import re
from collections.abc import Iterator
from pathlib import Path
from xml.etree.ElementTree import ParseError

from streamarr.modules.libraries.types import get_library_type_for_media_item_type
from streamarr.modules.libraries.types.book_formats import (
    ALL_EXTENSIONS as BOOK_EXTENSIONS,
)
from streamarr.modules.libraries.types.video_helpers import is_import_video
from streamarr.modules.music.services.tracks import AUDIO_EXTENSIONS

logger = logging.getLogger(__name__)
MOUNT_RETRY_DELAYS = (1, 2, 4, 8, 8, 8)


def is_valid_audio_file(file_path: Path) -> bool:
    """Check if a file is a valid audio file."""
    if not file_path.is_file():
        return False
    return file_path.suffix.lower() in AUDIO_EXTENSIONS


def is_valid_book_file(file_path: Path) -> bool:
    """Check if a file is a valid ebook or audiobook file."""
    if not file_path.is_file():
        return False
    # Do not import generic release notes as books.
    suffix = file_path.suffix.lower()
    return suffix != ".txt" and suffix in BOOK_EXTENSIONS


def is_valid_media_file(file_path: Path, library_type: str | None) -> bool:
    """Validate using the same category across the entire delivery."""
    if library_type == "MUSIC":
        return is_valid_audio_file(file_path)
    if library_type == "BOOKS":
        return is_valid_book_file(file_path)
    if library_type == "GAMES":
        return is_valid_game_file(file_path)
    return is_import_video(file_path)


def is_valid_game_file(file_path: Path) -> bool:
    """A ROM/game file (console ROM, disc image, PC installer/archive).

    Console ROMs aren't videos, so the default video check wrongly rejected
    them (\"No valid media files found\"). RetroArch also loads zipped ROMs,
    so archives count too.
    """
    from streamarr.modules.gaming.services.game_platforms import (
        ROM_EXTENSIONS,
        pc_payload,
    )

    return file_path.suffix.lower() in ROM_EXTENSIONS or pc_payload(file_path)


def _listed_files(folder: Path, names: set[Path]) -> Iterator[Path]:
    """Visit only the reported files, even for an archive with subdirectories."""
    for name in sorted(names):
        if name.is_absolute() or ".." in name.parts or "\x00" in str(name):
            continue
        path = folder
        for part in name.parts:
            path /= part
            if path.is_symlink():
                break
        else:
            if path.is_file():
                yield path


def _unpacked_paths(folder: Path, kind: str | None, whitelist: set[Path]) -> list[Path]:
    if folder.is_symlink():
        return []
    if whitelist:
        return list(_listed_files(folder, whitelist))
    nested = kind in ("BOOKS", "MUSIC", "GAMES")
    candidates = folder.rglob("*") if nested else folder.iterdir()
    return [path for path in candidates if not path.is_symlink() and path.is_file()]


async def wait_for_mount(probe):
    # Retry folder.exists() a few times: the usenet downloader runs on a
    # remote host and its /downloads dir is rclone-sftp-mounted with a
    # ~30s dir cache. The webhook-triggered TaskIQ handler races ahead of
    # the cache, so the freshly-finished directory may not be visible yet.
    for delay in MOUNT_RETRY_DELAYS:
        if value := await asyncio.to_thread(probe):
            return value
        await asyncio.sleep(delay)
    return await asyncio.to_thread(probe)


async def completed_files(
    folder: Path, media_type: str, expected_files: list[str] | None
) -> list[Path]:
    kind = get_library_type_for_media_item_type(media_type)

    def single_file() -> list[Path] | None:
        if not folder.is_file():
            return None
        if folder.is_symlink() or not is_valid_media_file(folder, kind):
            return []
        return [folder]

    single = await asyncio.to_thread(single_file)
    if single is not None:
        return single

    whitelist = {Path(n) for n in (expected_files or []) if n}

    def scan() -> list[Path]:
        try:
            files = _unpacked_paths(folder, kind, whitelist)
            media = [path for path in files if is_valid_media_file(path, kind)]
            if kind == "BOOKS" and not media:
                from streamarr.modules.libraries.types.gutenberg import (
                    package_gutenberg,
                )

                editions = [
                    p for p in files if re.fullmatch(r"[0-9]+-h[.]html?", p.name)
                ]
                if len(editions) == 1:
                    try:
                        return [package_gutenberg(editions[0], set(files))]
                    except (ParseError, ValueError, RecursionError):
                        logger.warning("Unsupported Gutenberg document")
            return media
        except FileNotFoundError:
            return []

    return await wait_for_mount(scan)
