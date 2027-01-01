"""Compare release names and episode numbers before importing video."""

import re
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.services.media_hierarchy import (
    EPISODE,
    hierarchy_labels,
    show_level,
    show_parents,
)

_BOILERPLATE = frozenset(
    """ac3 dts web webrip bluray brrip bdrip hdtv dvd dvdrip 720p 1080p 2160p 480p 4320p german
       english multi dual sub subbed x264 x265 h264 h265 hevc avc av1 xvid dl rip web-dl
       remux sdr hdr dv ddp ac3d mkv mp4 avi""".split()
)


def _title_tokens(text: str) -> set[str]:
    """Lowercased alphanumeric tokens of length >= 3 from a release-style
    name. The trailing "-GROUP" release tag is stripped first — otherwise
    two unrelated releases that happen to share a release group (x265-FuN)
    would appear to "match"."""
    cleaned = ReleaseParser.RELEASE_GROUP_PATTERN.sub("", Path(text).stem)
    tokens = set()
    for token in re.split(r"[^A-Za-z0-9]+", cleaned.lower()):
        if len(token) < 3 or token.isdigit():
            continue
        # "s01e01" is not a title token: season/episode parity is checked
        # separately, and counting it here would make two different shows
        # look like the same release.
        if re.fullmatch(r"s\d{1,2}(e\d{1,3})?", token):
            continue
        tokens.add(token)
    return tokens


async def expected_release_title(db: AsyncSession, media_item: MediaItem) -> str:
    """The text a release name is expected to contain for this item.

    For an episode that is the *show* title plus SxxExx, not the episode
    title: episode titles are localized in the metadata (German "Freiheitstag"
    for "Freedom Day") while scene releases carry the English title, so
    comparing them rejects perfectly good imports.
    """
    fallback = media_item.title or ""
    parent, grandparent = await show_parents(db, media_item)
    if parent is None:
        return fallback
    labels = hierarchy_labels(media_item, parent, grandparent)
    title = labels["show_title"]
    if not title or show_level(media_item, parent) != EPISODE:
        return title or fallback
    return f"{title} S{labels['season_number'] or 0:02d}E{labels['episode_number'] or 0:02d}"


def content_mismatch(
    download_title: str,
    file_name: str,
    library_type: str,
) -> str | None:
    """Return a reason string if the file clearly belongs to a different
    release than the one we asked to download; None otherwise.

    Catches rclone cross-directory leaks: a Chicago Med download that
    somehow yields a Daredevil episode, an American Pie download that
    yields Daredevil, etc. Uses a simple token-overlap check + S##E##
    parity for shows.
    """
    if library_type == "SHOWS":
        dl = ReleaseParser.parse_show_release(download_title)
        f = ReleaseParser.parse_show_release(file_name)
        if (
            dl.season is not None
            and f.season is not None
            and (dl.season, dl.episode) != (f.season, f.episode)
        ):
            return (
                f"S{dl.season:02d}E{dl.episode or 0:02d} expected, "
                f"got '{file_name}' (S{f.season:02d}E{f.episode or 0:02d})"
            )

    # Token overlap: at least one alphabetic token of length >= 3 from the
    # release title must appear in the file name. "Chicago.Med...x265-FuN"
    # and "Daredevil.Born.Again...x265-FuN" still share "x265" / "FuN",
    # so drop the quality/codec/release-group boilerplate first.
    dl_tokens = _title_tokens(download_title) - _BOILERPLATE
    file_tokens = _title_tokens(file_name) - _BOILERPLATE
    if dl_tokens and file_tokens and not (dl_tokens & file_tokens):
        return (
            f"No overlapping title tokens between '{download_title}' and '{file_name}'"
        )
    return None
