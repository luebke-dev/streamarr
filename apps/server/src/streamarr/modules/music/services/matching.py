"""Require independent, consistent evidence before binding a downloaded song."""

from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

from streamarr.modules.music.services.tracks import (
    compatible_credits,
    disc_number,
    music_key,
    positive_number,
    same_recording_without_guest,
    similar_duration,
    track_tag_items,
)
from streamarr.shared.extra_data import load_extra_data


def _consistent(value, *ids) -> bool:
    """Reject malformed or contradictory identifiers, including tag aliases."""
    try:
        return len({UUID(str(ref)) for ref in (value, *ids) if ref}) <= 1
    except ValueError:
        return False


_ALIASES = {
    "tracknumber": "track",
    "discnumber": "disc",
    "tsrc": "isrc",
    "musicbrainzrecordingid": "musicbrainztrackid",
    "musicbrainzreleaseid": "musicbrainzalbumid",
}
_CREDITS = {"musicbrainzartistid", "musicbrainzalbumartistid"}


def _ids(field: str, value: str) -> frozenset[str]:
    parts = re.split(r"[,;/\x00]\s*", value)
    if field == "isrc":
        return frozenset(code.strip().replace("-", "").upper() for code in parts)
    return frozenset(str(UUID(code.strip())) for code in parts)


def _identity_value(field: str, value: str):
    if field in {"artist", "title", "albumartist", "album"}:
        return music_key(value)
    if field in {"disc", "track"}:
        return positive_number(value)
    if field in _CREDITS or field == "isrc":
        return _ids(field, value)
    if field in {
        "musicbrainztrackid",
        "musicbrainzreleasetrackid",
        "musicbrainzalbumid",
        "musicbrainzreleasegroupid",
    }:
        return str(UUID(value))
    return None


def _identity_tags(probe) -> dict[str, str] | None:
    """Check all copies of a field before merging format and stream tags."""
    tags: dict[str, str] = {}
    seen: dict[str, object] = {}
    try:
        for key, raw in track_tag_items(probe):
            field = _ALIASES.get(key, key)
            value = _identity_value(field, raw)
            if value != seen.setdefault(field, value):
                return None
            tags[field] = raw
    except ValueError:
        return None
    return tags


def _compatible(tags, field, expected):
    if not tags.get(field) or not expected:
        return True
    known = {value for value in expected if isinstance(value, str)}
    return _ids(field, tags[field]) <= known


@dataclass(frozen=True)
class TrackEvidence:
    """Only original tags count as evidence. Fallback paths help manual imports."""

    tags: dict[str, str]
    info: dict
    track: int | None
    disc: int | None

    @classmethod
    def from_probe(cls, probe, info):
        tags = _identity_tags(probe)
        if tags is None:
            return None
        return cls(
            tags,
            info,
            positive_number(tags.get("track")),
            positive_number(tags.get("disc")),
        )

    def belongs_to(self, album, artist: str, *, manual=False) -> bool:
        tags = self.tags
        if not manual and not (
            tags.get("title") and tags.get("artist") and tags.get("album")
        ):
            return False
        if any(
            key in tags and not positive_number(tags[key]) for key in ("track", "disc")
        ):
            return False
        if (
            tags.get("albumartist")
            and artist
            and music_key(tags["albumartist"]) != music_key(artist)
        ):
            return False
        if not album:
            return True
        extra = load_extra_data(album)
        return (
            music_key(self.info["album"]) == music_key(album.title)
            and _compatible(
                tags, "musicbrainzalbumartistid", extra.get("musicbrainz_artist_ids")
            )
            and _consistent(
                extra.get("musicbrainz_release"), tags.get("musicbrainzalbumid")
            )
            and _consistent(
                extra.get("musicbrainz_album"), tags.get("musicbrainzreleasegroupid")
            )
        )

    def recording_ids_agree(self, extra) -> bool:
        tags = self.tags
        # Picard's MUSICBRAINZ_TRACKID identifies the recording. The release
        # track identifies its appearance on this particular edition.
        if not _consistent(
            extra.get("musicbrainz_recording"),
            tags.get("musicbrainztrackid"),
        ) or not _consistent(
            extra.get("musicbrainz_track"), tags.get("musicbrainzreleasetrackid")
        ):
            return False
        return _compatible(
            tags, "musicbrainzartistid", extra.get("musicbrainz_artist_ids")
        )

    def matches(self, song, artist: str, *, manual=False) -> bool:
        extra = load_extra_data(song)
        info = self.info
        tags = self.tags
        if not self.recording_ids_agree(extra) or not _compatible(
            tags, "isrc", extra.get("isrcs")
        ):
            return False
        if self.disc and self.disc != disc_number(song):
            return False
        if song.sequence_number and self.track and self.track != song.sequence_number:
            return False
        if (
            not manual
            and song.sequence_number
            and not self.track
            and not (
                extra.get("musicbrainz_track") and tags.get("musicbrainzreleasetrackid")
            )
        ):
            return False
        if extra.get("duration_ms") and not similar_duration(
            extra["duration_ms"], info.get("duration_ms")
        ):
            return False
        credit = extra.get("artist") or song.description or artist
        if credit and not compatible_credits(credit, song.title, info):
            return False
        if music_key(song.title) == music_key(info["title"]):
            return True
        return bool(
            self.track
            and self.track == song.sequence_number
            and info["disc_number"] == disc_number(song)
            and same_recording_without_guest(song, info)
        )
