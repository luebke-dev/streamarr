"""ListenBrainz rankings matched to the listener's playable library."""

import re
from collections import defaultdict
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.integrations.musicbrainz.provider import valid_mbid
from streamarr.modules.media.models.media import AvailabilityStatus, MediaItem
from streamarr.modules.media.schemas.media import ArtistTopTracks, ArtistTrack
from streamarr.modules.metadata.services.metadata import MetadataService
from streamarr.modules.music.services.catalog import ARTIST, RECORDING
from streamarr.modules.music.services.tracks import music_key, song_title_key
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.shared.extra_data import load_extra_data

_LIMIT = 19
_CREDIT = re.compile(r"(?:\s+(?:feat(?:uring)?|ft)\.?\s+|;\s*|,\s+)", re.I)


def _mbid(item: MediaItem, provider: str) -> str | None:
    for entry in item.external_ids:
        if entry.provider == provider:
            return valid_mbid(entry.external_id)
    return valid_mbid(load_extra_data(item).get(provider))


def primary_artist(track: MediaItem, artist: str) -> bool:
    tags = load_extra_data(track)
    credit = tags.get("artist") or tags.get("album_artist")
    # Untagged tracks inherit their artist from the library hierarchy.
    if not credit:
        return True
    if not isinstance(credit, str):
        return False
    return (
        music_key(credit) == artist or music_key(_CREDIT.split(credit, 1)[0]) == artist
    )


def _matches_length(track: MediaItem, recording: dict) -> bool:
    local = load_extra_data(track).get("duration_ms")
    public = recording.get("duration_ms")
    if isinstance(local, int) and isinstance(public, int) and min(local, public) > 0:
        return abs(local - public) <= 3000
    return True


def _match_tagged(candidates: list[MediaItem], recording: dict) -> MediaItem | None:
    """Only fall back to unambiguous file tags in the absence of a recording ID."""
    matches = [song for song in candidates if _matches_length(song, recording)]
    album = recording.get("album")
    if len(matches) > 1 and isinstance(album, str) and album:
        matches = [
            song
            for song in matches
            if music_key(str(load_extra_data(song).get("album"))) == music_key(album)
        ]
    return matches[0] if len(matches) == 1 else None


def match_recordings(songs: list[MediaItem], recordings: list[dict]) -> list[MediaItem]:
    by_id: dict[str, MediaItem] = {}
    untagged = defaultdict(list)
    for song in songs:
        if recording_id := _mbid(song, RECORDING):
            by_id.setdefault(recording_id, song)
        else:
            untagged[song_title_key(song.title)].append(song)
    matched = []
    for row in recordings:
        hit = by_id.get(row["id"]) or _match_tagged(
            untagged.get(song_title_key(row["title"]), []), row
        )
        if hit:
            matched.append(hit)
    return matched


async def _most_played(
    db: AsyncSession, user_guid: UUID, songs: list[MediaItem]
) -> list[MediaItem]:
    by_id = {song.guid: song for song in songs}
    history = ViewingHistory
    rows = await db.scalars(
        select(history.media_item_guid)
        .where(
            history.user_guid == user_guid,
            history.media_item_guid.in_(list(by_id)),
            history.is_completed.is_(True),
        )
        .group_by(history.media_item_guid)
        .order_by(
            func.count().desc(),
            func.max(history.last_watched_at).desc(),
            history.media_item_guid,
        )
    )
    return [by_id[guid] for guid in rows]


def _unique_tracks(ranked: list[MediaItem]) -> list[ArtistTrack]:
    result = []
    seen = set()
    for song in ranked:
        title = song_title_key(song.title) or str(song.guid)
        if title in seen:
            continue
        seen.add(title)
        track = ArtistTrack.model_validate(song)
        # A local file was required by the query, even on recently scanned titles.
        track.availability_status = AvailabilityStatus.AVAILABLE
        result.append(track)
        if len(result) == _LIMIT:
            break
    return result


async def top_tracks(
    db: AsyncSession, user_guid: UUID, artist: MediaItem, songs: list[MediaItem]
) -> ArtistTopTracks:
    name = music_key(artist.title)
    local = [song for song in songs if primary_artist(song, name)]
    if not local:
        return ArtistTopTracks(source="personal", tracks=[])
    if mbid := _mbid(artist, ARTIST):
        rows = await MetadataService(db).artist_popularity(mbid)
        if rows and (matched := match_recordings(local, rows)):
            return ArtistTopTracks(
                source="listenbrainz", tracks=_unique_tracks(matched)
            )
    personal = await _most_played(db, user_guid, local)
    return ArtistTopTracks(source="personal", tracks=_unique_tracks(personal))
