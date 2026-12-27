"""One permission-filtered source of playable tracks for mixes and queue recovery."""

from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import String, case, cast, func, or_, select
from sqlalchemy.orm import aliased

from streamarr.integrations.musicbrainz.provider import valid_mbid
from streamarr.modules.devices.models.device import Device
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaExternalId,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.schemas.media import ListeningTrack
from streamarr.modules.media.services.media_access import (
    require_library_access_for_media_type,
    visible_items,
)
from streamarr.modules.metadata.services.metadata import MetadataService
from streamarr.modules.music.services.catalog import ARTIST
from streamarr.modules.music.services.popularity import primary_artist
from streamarr.modules.music.services.tracks import music_key, song_title_key
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.shared.extra_data import load_extra_data
from streamarr.shared.remote_control import MAX_PLAY_QUEUE_ITEMS, MusicQueueSnapshot

Album = aliased(MediaItem, name="album")
Artist = aliased(MediaItem, name="artist")
_MIX_SIZE = 30


class MixRequest(BaseModel):
    mode: Literal["daily", "on_repeat", "rediscover", "unplayed", "radio"]
    seed: UUID | None = None
    exclude: list[UUID] = Field(default_factory=list, max_length=MAX_PLAY_QUEUE_ITEMS)


MixSource = Literal["personal", "listenbrainz", "library"]


class MusicMix(BaseModel):
    source: MixSource
    tracks: list[ListeningTrack]
    radio_seed: UUID | None = None


class SavedQueue(BaseModel):
    tracks: list[ListeningTrack]
    index: int
    order: list[int] | None = None
    repeat: Literal["one", "all", "off"] | None = None
    radio_seed: UUID | None = None


async def _library(db, user, permissions, *, local_only=True):
    require_library_access_for_media_type(user, permissions, MediaType.SONGS)
    if MediaType.SONGS.value in await LibraryService(db).get_disabled_media_types():
        raise HTTPException(404, "Music library disabled")
    query = (
        select(
            MediaItem,
            Album.title,
            Album.poster_path,
            Artist.guid,
            Artist.title,
        )
        .select_from(MediaItem)
        .join(Album, MediaItem.parent_guid == Album.guid)
        .join(Artist, Album.parent_guid == Artist.guid)
        .where(
            MediaItem.media_type == MediaType.SONGS,
            Album.media_type == MediaType.ALBUMS,
            Artist.media_type == MediaType.ARTISTS,
        )
    )
    if local_only:
        query = query.where(MediaItem.files.any())
    for model in (MediaItem, Album, Artist):
        query = visible_items(query, user, permissions, model=model)
    return query


def _track(row) -> ListeningTrack:
    song, album, poster, artist_id, artist = row[:5]
    tags = load_extra_data(song)
    return ListeningTrack(
        guid=song.guid,
        title=song.title,
        parent_guid=song.parent_guid,
        artist_guid=artist_id,
        artist=artist,
        album_title=album,
        sequence_number=song.sequence_number,
        poster_path=song.poster_path or poster,
        media_type=MediaType.SONGS,
        availability_status=AvailabilityStatus.AVAILABLE,
        extra_data={
            key: tags[key]
            for key in (
                "artist",
                "album",
                "album_artist",
                "duration_ms",
                "disc_number",
                "replay_gain",
            )
            if key in tags
        },
    )


def queue_snapshot(raw: dict, song_id: UUID) -> MusicQueueSnapshot | None:
    if not isinstance(raw, dict):
        return None
    try:
        snapshot = MusicQueueSnapshot(
            ids=[item["media_guid"] for item in raw["items"]],
            index=raw["current_index"],
            order=raw.get("order"),
            repeat=raw.get("repeat_mode"),
            radio_seed=raw.get("radio_seed"),
            local_only=raw.get("local_only") is True,
        )
    except (ValueError, KeyError, TypeError):
        return None
    return snapshot if snapshot.ids[snapshot.index] == song_id else None


async def saved_queue(
    db, user, permissions, song_id: UUID, *, device_guid: UUID | None = None
) -> SavedQueue | None:
    """Reuse the last durable device report. A WebSocket need not still be open."""
    query = await _library(db, user, permissions)
    reports = (
        select(Device.device_info["queue_state"])
        .where(Device.user_id == user.guid, Device.is_active.is_(True))
        .order_by(
            Device.device_info["queue_saved_at"].as_string().desc().nullslast(),
            Device.updated_at.desc(),
        )
    )
    if device_guid:
        reports = reports.where(
            Device.guid == device_guid,
            Device.current_media_guid == song_id,
            Device.current_media_type == "audio",
        )
    snapshots = await db.scalars(reports)
    saved = next((q for raw in snapshots if (q := queue_snapshot(raw, song_id))), None)
    if not saved:
        return None
    local = await db.execute(query.where(MediaItem.guid.in_(set(saved.ids))))
    by_id = {row[0].guid: _track(row) for row in local}
    if song_id not in by_id:
        return None

    # Slot numbers, not IDs, distinguish deliberately repeated songs.
    slots = [slot for slot, guid in enumerate(saved.ids) if guid in by_id]
    index = {slot: pos for pos, slot in enumerate(slots)}
    seed = saved.radio_seed
    if seed and not await db.scalar(
        query.with_only_columns(Artist.guid).where(Artist.guid == seed).limit(1)
    ):
        seed = None
    return SavedQueue(
        tracks=[by_id[saved.ids[slot]] for slot in slots],
        index=index[saved.index],
        order=[index[i] for i in saved.order if i in index] if saved.order else None,
        repeat=saved.repeat,
        radio_seed=seed,
    )


def _plays(user_id, *, since=None, until=None):
    query = (
        select(
            ViewingHistory.media_item_guid.label("song"),
            func.count().label("plays"),
            func.max(ViewingHistory.last_watched_at).label("last"),
        )
        .where(
            ViewingHistory.user_guid == user_id, ViewingHistory.is_completed.is_(True)
        )
        .group_by(ViewingHistory.media_item_guid)
    )
    if since is not None:
        query = query.where(ViewingHistory.last_watched_at >= since)
    if until is not None:
        query = query.where(ViewingHistory.last_watched_at < until)
    return query.subquery()


async def _radio(db, library, seed):
    if not seed:
        raise HTTPException(422, "A radio station needs a song or artist")
    sample = (
        await db.execute(
            library.where(or_(Artist.guid == seed, MediaItem.guid == seed)).limit(1)
        )
    ).first()
    if not sample:
        raise HTTPException(404, "Radio seed unavailable")
    artist_id = sample[3]
    mbid = valid_mbid(
        await db.scalar(
            select(MediaExternalId.external_id).where(
                MediaExternalId.media_item_guid == artist_id,
                MediaExternalId.provider == ARTIST,
            )
        )
    )
    related = await MetadataService(db).radio_artists(mbid) if mbid else []
    artist_ids = {artist_id}
    if related:
        artist_ids.update(
            await db.scalars(
                select(MediaExternalId.media_item_guid).where(
                    MediaExternalId.provider == ARTIST,
                    MediaExternalId.external_id.in_(related),
                )
            )
        )
    # A tag match works even without a configured provider or a catalog MBID.
    genre = func.lower(MediaItem.extra_data["genre"].as_string())
    genres = (
        library.with_only_columns(genre)
        .where(Artist.guid == artist_id, genre.is_not(None), genre != "")
        .distinct()
    )
    return artist_id, artist_ids, or_(Artist.guid.in_(artist_ids), genre.in_(genres))


def _ranked(query, mode, plays, tie, now):
    if mode == "on_repeat":
        return query.where(plays.c.plays.is_not(None)).order_by(
            plays.c.plays.desc(), plays.c.last.desc(), tie
        )
    if mode == "rediscover":
        return query.where(plays.c.last < now - timedelta(days=14)).order_by(
            plays.c.last, tie
        )
    if mode == "unplayed":
        return query.where(plays.c.plays.is_(None)).order_by(tie)
    # Rotate daily within each artist and interleave favorites and discoveries.
    rank = func.row_number().over(
        partition_by=Artist.guid,
        order_by=(case((plays.c.last > now - timedelta(days=1), 1), else_=0), tie),
    )
    affinity = func.sum(func.coalesce(plays.c.plays, 0)).over(partition_by=Artist.guid)
    return query.order_by(rank, affinity.desc(), tie)


async def music_mix(db, user, permissions, request: MixRequest) -> MusicMix:
    now = datetime.now(UTC)
    offset = 1 + (now.date().toordinal() + user.guid.int) % 20
    tie = func.substr(cast(MediaItem.guid, String), offset, 12)
    library = await _library(db, user, permissions)
    plays = _plays(user.guid)
    query = library.outerjoin(plays, plays.c.song == MediaItem.guid).where(
        MediaItem.guid.not_in(request.exclude)
    )
    seed = None
    related = set()
    if request.mode == "radio":
        seed, related, matches = await _radio(db, library, request.seed)
        query = query.where(matches, MediaItem.guid != request.seed)
    ranked = _ranked(query, request.mode, plays, tie, now)
    tracks = []
    seen = set()
    source: MixSource = "library" if seed else "personal"
    for row in await db.execute(ranked.limit(_MIX_SIZE * 5)):
        song, artist_id, artist = row[0], row[3], row[4]
        key = (artist_id, song_title_key(song.title))
        if key in seen or not primary_artist(song, music_key(artist)):
            continue
        if artist_id != seed and artist_id in related:
            source = "listenbrainz"
        seen.add(key)
        tracks.append(_track(row))
        if len(tracks) == _MIX_SIZE:
            break
    return MusicMix(source=source, tracks=tracks, radio_seed=seed)
