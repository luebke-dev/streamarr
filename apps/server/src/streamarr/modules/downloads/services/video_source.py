"""Resolve video paths and opaque titles from the reported completion."""

import asyncio
import re
import stat
from collections.abc import Iterator
from pathlib import Path

from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.media.models.media import MediaItem, MediaRelease, MediaType
from streamarr.modules.media.services.media_hierarchy import is_episode_candidate

_OPAQUE = re.compile(r"(?:[a-fA-F0-9]{32}|[a-fA-F0-9]{40}|[a-fA-F0-9]{64})")


def listed_video_paths(folder: Path, names: set[Path]) -> Iterator[Path]:
    """Visit only the reported files, even for an archive with subdirectories."""
    if folder.is_symlink():
        return
    for name in sorted(names):
        if name.is_absolute() or ".." in name.parts or "\x00" in str(name):
            continue
        path = folder
        for part in name.parts:
            path /= part
            if path.is_symlink():
                break
        else:
            yield path


def opaque_video(file: Path) -> bool:
    return bool(_OPAQUE.fullmatch(file.stem))


def remember_archive(job: Download, payload: dict) -> None:
    """Attach the NZB evidence to the exact file list, including deferred imports."""
    source = payload.get("archive")
    receipt = job.import_receipt
    if not isinstance(source, dict) or not receipt:
        return
    title, size = source.get("title"), source.get("size")
    if (
        payload.get("id") != str(job.guid)
        or job.external_id != str(job.guid)
        or len(receipt.get("files") or []) != 1
        or not isinstance(title, str)
        or not 0 < len(title) <= 512
        or not title.isprintable()
        or any(c in title for c in "/\\:")
        or type(size) is not int
        or size <= 0
    ):
        return
    job.import_receipt = {**receipt, "archive": {"title": title, "size": size}}


def _same_title(source: str, *titles: str | None) -> bool:
    key = ReleaseParser.normalize_title(source)
    return bool(key) and any(
        key == ReleaseParser.normalize_title(title) for title in titles if title
    )


def matches_video(title: str, expected: str, item: MediaItem) -> bool:
    episodes = len(ReleaseParser.TV_EPISODE_PATTERN.findall(title)) + len(
        ReleaseParser.TV_EPISODE_ALT_PATTERN.findall(title)
    )
    if item.media_type == MediaType.MOVIES:
        if episodes:
            return False
        movie = ReleaseParser.parse_movie_release(title)
        if item.release_date and movie.year != item.release_date.year:
            return False
        return _same_title(movie.title, item.title, item.original_title)
    if episodes != 1 or not is_episode_candidate(item):
        return False
    actual = ReleaseParser.parse_show_release(title)
    target = ReleaseParser.parse_show_release(expected)
    return (
        actual.season is not None
        and actual.episode is not None
        and actual.episode_end is None
        and not actual.is_complete_series
        and not actual.is_season_pack
        and (actual.season, actual.episode) == (target.season, target.episode)
        and _same_title(actual.title, target.title)
    )


async def archive_matches(
    job: Download, release: MediaRelease, item: MediaItem, file: Path, expected: str
) -> bool:
    receipt = job.import_receipt or {}
    archive = receipt.get("archive")
    if (
        not isinstance(archive, dict)
        or not opaque_video(file)
        or job.external_id != str(job.guid)
        or receipt.get("files") != [file.name]
        or Path(receipt["path"]) != file.parent
        or not release.title
        or archive.get("title") != release.title
        or not matches_video(archive["title"], expected, item)
    ):
        return False
    info = await asyncio.to_thread(file.lstat)
    return stat.S_ISREG(info.st_mode) and info.st_size == archive.get("size")
