"""Private weekly music playlists from favorite and frequently played artists."""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from itertools import zip_longest
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, selectinload

from streamarr.modules.collections.models.list import (
    RELEASE_RADAR,
    List,
    ListItem,
    ListItemType,
    ListVisibility,
)
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.collections.services.playlists import PLAYLIST_TAG
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_access import (
    can_access_library,
    visible_items,
)
from streamarr.modules.metadata.providers.recordings import (
    NewRecording,
    RecordingProvider,
)
from streamarr.modules.music.services.listening import Album, Artist, _library, _plays
from streamarr.modules.music.services.popularity import primary_artist
from streamarr.modules.music.services.tracks import music_key, song_title_key
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.permission import PermissionService
from streamarr.shared.extra_data import load_extra_data

_MIN_PLAYS = 3
_TRACK_LIMIT = 30
_PER_ARTIST = 3


def release_friday(today: date) -> date:
    return today - timedelta(days=(today.weekday() - 4) % 7)


async def radar_artists(db, user, permissions, now: datetime) -> list[MediaItem]:
    """Only explicit artist favorites and complete plays with a primary credit."""
    favorites = select(ListItem.item_guid).where(
        ListItem.list_guid == ListService.favorites_id(user.guid).scalar_subquery(),
    )
    library = await _library(db, user, permissions, local_only=False)
    plays = _plays(user.guid, since=now - timedelta(days=90), until=now)
    rows = await db.execute(
        library.join(plays, plays.c.song == MediaItem.guid)
        .with_only_columns(MediaItem, Artist.guid, Artist.title, plays.c.plays)
        .options(load_only(MediaItem.extra_data))
    )
    counts: Counter[UUID] = Counter()
    for song, guid, artist, count in rows:
        if primary_artist(song, music_key(artist)):
            counts[guid] += count
    frequent = [guid for guid, count in counts.items() if count >= _MIN_PLAYS]
    query = (
        select(MediaItem)
        .options(
            load_only(MediaItem.extra_data),
            selectinload(MediaItem.external_ids),
        )
        .where(
            MediaItem.media_type == MediaType.ARTISTS,
            MediaItem.guid.not_in(ListService.excluded_media(user.guid)),
            or_(MediaItem.guid.in_(favorites), MediaItem.guid.in_(frequent)),
        )
    )
    artists = await db.scalars(visible_items(query, user, permissions))
    return sorted(artists, key=lambda a: (-counts[a.guid], a.guid))


class Candidate(NamedTuple):
    domain: str
    artist_id: str
    recording: NewRecording


class WeeklyReleases:
    """Share only public artist lookups. Keep each listener's selections private."""

    def __init__(self, sources: dict[str, RecordingProvider], friday: date):
        self.sources = sources
        self.friday = friday
        self.start = friday - timedelta(days=6)
        self.results: dict[tuple[str, str], list[NewRecording]] = {}
        self.failed: set[tuple[str, str]] = set()

    async def artist(self, domain: str, artist: str) -> list[NewRecording]:
        key = (domain, artist)
        if key in self.failed:
            raise ConnectionError("Recording lookup unavailable this run")
        if key not in self.results:
            try:
                self.results[key] = await self.sources[domain].new_recordings(
                    artist,
                    self.start,
                    self.friday,
                )
            except ConnectionError:
                self.failed.add(key)
                raise
        return self.results[key]

    async def _artist_candidates(self, artist: MediaItem) -> list[Candidate]:
        ids = {e.provider: e.external_id for e in artist.external_ids}
        extra = load_extra_data(artist)
        hits: list[Candidate] = []
        for domain, source in self.sources.items():
            external_id = source.artist_id(
                ids.get(source.artist_key)
            ) or source.artist_id(extra.get(source.artist_key))
            if external_id:
                hits.extend(
                    Candidate(domain, external_id, hit)
                    for hit in await self.artist(domain, external_id)
                    if self.start <= hit.first_release_date <= self.friday
                )
        hits.sort(key=lambda hit: hit.recording.first_release_date, reverse=True)
        songs: dict[str, Candidate] = {}
        for candidate in hits:
            if key := song_title_key(candidate.recording.title):
                songs.setdefault(key, candidate)
            if len(songs) == _PER_ARTIST:
                break
        return list(songs.values())

    async def candidates(self, artists: list[MediaItem]) -> list[Candidate]:
        groups = []
        for artist in artists:
            if songs := await self._artist_candidates(artist):
                groups.append(songs)
            if len(groups) == _TRACK_LIMIT:
                break
        # One song per artist before considering a second or third.
        return [entry for rank in zip_longest(*groups) for entry in rank if entry][
            :_TRACK_LIMIT
        ]


async def _catalog_tracks(
    db, library, candidates: list[Candidate], sources
) -> list[UUID]:
    if not candidates:
        return []
    ids = defaultdict(set)
    for domain, _, row in candidates:
        ids[sources[domain].recording_key].add(row.recording_id)
    # The same recording can be on several releases. Prefer a local copy.
    query = library.where(
        or_(
            *(
                MediaItem.extra_data[key].as_string().in_(values)
                for key, values in ids.items()
            )
        )
    ).order_by(MediaItem.files.any().desc(), MediaItem.guid)
    songs: dict[tuple[str, str], UUID] = {}
    for track in await db.scalars(query.options(load_only(MediaItem.extra_data))):
        extra = load_extra_data(track)
        for key in ids:
            if isinstance(rid := extra.get(key), str):
                songs.setdefault((key, rid), track.guid)
    selected = []
    for domain, artist, row in candidates:
        source = sources[domain]
        key_and_id = (source.recording_key, row.recording_id)
        guid = songs.get(key_and_id)
        if guid is None:
            guid = await source.catalog_recording(db, artist, row)
            if guid is None:
                continue
            songs[key_and_id] = guid
        if guid not in selected:
            selected.append(guid)
    if not selected:
        raise ConnectionError("No matching editions were available")
    return selected


async def refresh_listener(
    db: AsyncSession,
    user: User,
    week: WeeklyReleases,
    now: datetime,
) -> int | None:
    if not user.is_active or not week.sources:
        return None
    permissions = await PermissionService(db).resolve_user_permissions(user.guid)
    if not can_access_library(user, permissions, MediaType.SONGS):
        return None

    last = await db.scalar(
        select(List.last_auto_update).where(
            List.owner_guid == user.guid,
            List.update_source == RELEASE_RADAR,
        )
    )
    if last and last.date() >= week.friday:
        return None
    artists = await radar_artists(db, user, permissions, now)
    # Release the session's connection while waiting for the provider budget.
    await db.commit()
    candidates = await week.candidates(artists)
    library = await _library(db, user, permissions, local_only=False)
    guids = await _catalog_tracks(db, library, candidates, week.sources)
    service = ListService(db, viewer=user)
    playlist = await service.get_or_create_system_list(
        user.guid,
        RELEASE_RADAR,
        name="Release Radar",
        description="New recordings from your favorite and most-played artists. Updated every Friday.",
    )
    if guids:
        # Feedback can change during the network calls. Recheck under the same
        # short owner lock as set_media_feedback, after the list upsert commits.
        await db.scalar(
            select(User.guid)
            .where(User.guid == user.guid)
            .with_for_update(key_share=True)
        )
        hidden = service.excluded_media(user.guid)
        permitted = set(
            await db.scalars(
                library.with_only_columns(MediaItem.guid).where(
                    MediaItem.guid.in_(guids),
                    Artist.guid.not_in(hidden),
                    Album.guid.not_in(hidden),
                    MediaItem.guid.not_in(hidden),
                )
            )
        )
        guids = [guid for guid in guids if guid in permitted]
    playlist.visibility = ListVisibility.PRIVATE
    playlist.tags = PLAYLIST_TAG
    await service.replace_items(
        playlist.guid,
        [(guid, ListItemType.MUSIC.value, pos) for pos, guid in enumerate(guids)],
    )
    return len(guids)
