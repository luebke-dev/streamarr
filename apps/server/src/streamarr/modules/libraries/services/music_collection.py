"""Reconcile local music within the caller's library scan or download transaction."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.messaging.redis_event import get_redis_event_service
from streamarr.modules.artwork.services.artwork_storage import (
    store_embedded_cover,
    store_local_artwork,
)
from streamarr.modules.computing.services.media_probe import extract_cover
from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.music.services.tracks import (
    catalog_spellings,
    compatible_credits,
    disc_number,
    name_key,
    probe_track,
    same_recording_without_guest,
    tagged_track,
)
from streamarr.shared.extra_data import load_extra_data, load_json_object

logger = logging.getLogger(__name__)


async def children_changed(
    parent_guid, *, discography_updated: bool | None = None
) -> None:
    """Only signal the change. Clients fetch the list with their own permissions."""
    try:
        await get_redis_event_service().publish_media_item_updated(
            parent_guid,
            "children_updated",
            {}
            if discography_updated is None
            else {"discography_updated": discography_updated},
        )
    except Exception as exc:
        logger.warning(
            "Could not notify music subscribers for %s: %s", parent_guid, exc
        )


async def inspect_track(
    entry: dict, file: dict, path: Path, row: MediaFile | None
) -> dict:
    """Only inspect files after the scanner's path and ignore checks."""
    probe = None
    if (
        row
        and row.probe_data
        and row.modified_ns == file["modified_ns"]
        and (row.identity_key == file["identity_key"] and row.file_size == file["size"])
    ):
        probe = load_json_object(row.probe_data)
    if not isinstance(probe, dict) or not probe.get("audio_streams"):
        probe = await probe_track(path)
        if probe:
            file["probe"] = probe
    info = tagged_track(entry, probe)
    if probe and "cover_stream" in probe:
        info["_cover_stream"] = probe["cover_stream"]
    return info


def _locked_poster(item):
    return "poster_path" in (load_extra_data(item).get("locked_fields") or ())


def _inherit_cover(item, previous):
    return (
        not item.poster_path or item.poster_path == previous
    ) and not _locked_poster(item)


class MusicCollection:
    """Index artist names once per scan, then keep just the current artist and album."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.media = MediaService(db)
        self.genres = {}
        self.artists = None
        self.artist = None
        self.album = None
        self.albums = {}
        self.songs = {}
        self._positions = {}
        self._covered_albums = set()

    async def save_discography(
        self, artist: MediaItem, suggestions: list[dict]
    ) -> None:
        """Store suggestions on the artist without importing albums or tracks."""
        extra = load_extra_data(artist)
        artist.extra_data = {**extra, "release_groups": suggestions}
        artist.last_metadata_updated_at = datetime.now(UTC)
        await self.db.commit()

    async def reference(
        self, kind, provider, external_id, title, *, parent=None, date=None
    ):
        """Link a catalog artist or album without replacing a local identity."""
        existing = await self.media.get_by_external_id(provider, external_id, kind)
        if existing:
            return existing
        # A local tagged album may predate provider discovery. Only link an
        # unambiguous exact match, never a namesake with another provider ID.
        candidates = list(
            await self.db.scalars(
                select(MediaItem)
                .where(
                    MediaItem.media_type == kind,
                    MediaItem.parent_guid == (parent.guid if parent else None),
                    MediaItem.title.in_(catalog_spellings(title)),
                )
                .limit(2)
            )
        )
        item = candidates[0] if len(candidates) == 1 else None
        if item and date and item.release_date and date.year != item.release_date.year:
            item = None
        if item:
            linked = await self.db.scalar(
                select(MediaExternalId.guid)
                .where(
                    MediaExternalId.media_item_guid == item.guid,
                    MediaExternalId.provider == provider,
                )
                .limit(1)
            )
            if linked:
                item = None
        if not item:
            item = await self.media.create_media_item(
                kind,
                title,
                parent_guid=parent.guid if parent else None,
                commit=False,
            )
        await self.media.add_external_id(item.guid, provider, external_id, commit=False)
        return item

    async def _artist(self, name):
        if self.artists is None:
            rows = await self.db.execute(
                select(MediaItem.title, MediaItem.guid)
                .where(
                    MediaItem.media_type == MediaType.ARTISTS,
                    MediaItem.parent_guid.is_(None),
                )
                .order_by(MediaItem.created_at, MediaItem.guid)
            )
            self.artists = {}
            for title, guid in rows:
                self.artists.setdefault(name_key(title), guid)
        key = name_key(name)
        guid = self.artists.get(key)
        if self.artist is not None and self.artist.guid == guid:
            return self.artist
        if guid:
            self.artist = await self.db.get(MediaItem, guid)
        else:
            self.artist = await self.media.create_media_item(
                MediaType.ARTISTS, name, commit=False
            )
            self.artists[key] = self.artist.guid
        self.albums = {}
        for album in await self.media.get_children(self.artist.guid):
            if album.media_type == MediaType.ALBUMS:
                self.albums.setdefault(name_key(album.title), album)
        return self.artist

    async def _album(self, info):
        artist = await self._artist(info["album_artist"])
        key = name_key(info["album"])
        album = self.albums.get(key)
        if album is None:
            album = await self.media.create_media_item(
                MediaType.ALBUMS,
                info["album"],
                parent_guid=artist.guid,
                description=artist.title,
                commit=False,
            )
            self.albums[key] = album
        if info.get("year") and not album.release_date:
            album.release_date = datetime(int(info["year"]), 1, 1, tzinfo=UTC)
        await self.select_album(album)
        return album

    async def select_album(self, album):
        """Use an already resolved catalog album without a second name lookup."""
        if self.album is not album:
            self.album = album
            self.songs = {}
            self._positions = {}
            for song in await self.media.get_children(album.guid):
                if song.media_type == MediaType.SONGS:
                    position = (disc_number(song), song.sequence_number)
                    self.songs.setdefault((*position, name_key(song.title)), song)
                    # Conflicting catalog entries disable the guest-credit fallback.
                    self._positions[position] = (
                        None if position in self._positions else song
                    )

    def credit_variant(self, info):
        if not info.get("track"):
            return None
        song = self._positions.get((info["disc_number"], info["track"]))
        if song and same_recording_without_guest(song, info):
            return song
        return None

    async def apply_cover(self, song, path, *, source=None, index=None, changed=False):
        """Share album art across the album and tracks, respecting manual artwork."""
        album = self.album
        if album is None:
            return
        previous = album.poster_path
        artist = self.artist
        stored = None
        if album.guid not in self._covered_albums and not _locked_poster(album):
            if source:
                stored = await asyncio.to_thread(
                    store_local_artwork, album.guid, "poster", Path(source)
                )
            if (
                not stored
                and index is not None
                and (not previous or (changed and "-poster-embedded-" in previous))
            ):
                if content := await extract_cover(str(path), index):
                    stored = await asyncio.to_thread(
                        store_embedded_cover, album.guid, content
                    )
            if stored:
                self._covered_albums.add(album.guid)
                album.poster_path = stored
                # A later track may be the first file with a usable picture.
                for sibling in self.songs.values():
                    if _inherit_cover(sibling, previous):
                        sibling.poster_path = stored
        if album.poster_path:
            if _inherit_cover(song, previous):
                song.poster_path = album.poster_path
            if artist and _inherit_cover(artist, previous):
                artist.poster_path = album.poster_path

    async def resolve(self, info, *, current=None, shared=False):
        """One song can have several encodings, but position alone is not an identity."""
        await self._album(info)
        genre = info.get("genre")
        if isinstance(genre, str):
            # Tags may contain more than one genre. Keep slashes within a name.
            names = {
                name.strip() for name in genre.split(";") if 0 < len(name.strip()) <= 80
            }
            if names:
                for item in (self.artist, self.album):
                    if "genres" not in (
                        load_extra_data(item).get("locked_fields") or ()
                    ):
                        self.genres.setdefault(item.guid, set()).update(names)
        return await self.resolve_track(info, current=current, shared=shared)

    async def resolve_track(self, info, *, current=None, shared=False):
        album = self.album
        key = (info["disc_number"], info.get("track"), name_key(info["title"]))
        song = self.songs.get(key)
        if song is None:
            variant = self.credit_variant(info)
            if variant and (current is None or current.guid == variant.guid):
                self.merge_tags(variant, info)
                return variant
        if song is None and current is not None and not shared:
            # Keep references such as playlists when a local file is retagged.
            if current.parent_guid == album.guid:
                self.songs.pop(
                    (
                        disc_number(current),
                        current.sequence_number,
                        name_key(current.title),
                    ),
                    None,
                )
            current.parent_guid = album.guid
            current.sequence_number = info.get("track")
            if "title" not in (load_extra_data(current).get("locked_fields") or ()):
                current.title = info["title"]
            song = current
        if song is None:
            song = await self.media.create_media_item(
                MediaType.SONGS,
                info["title"],
                parent_guid=album.guid,
                sequence_number=info.get("track"),
                commit=False,
            )
        self.songs[key] = song
        self.merge_tags(song, info)
        return song

    @staticmethod
    def merge_tags(song, info):
        extra = dict(load_extra_data(song))
        locked = set(extra.get("locked_fields") or ())
        # A file can move the guest to TITLE. Keep the complete MusicBrainz
        # credit so that a later scan or playlist still shows both artists.
        if (
            extra.get("musicbrainz_recording")
            and (artist := extra.get("artist"))
            and compatible_credits(artist, song.title, info)
        ):
            info = {**info, "artist": artist}
        if "description" not in locked and (
            not song.description or song.description == extra.get("artist")
        ):
            song.description = info["artist"]
        # A retagged file may have lost ReplayGain entirely.
        extra.pop("replay_gain", None)
        song.extra_data = {
            **extra,
            **{
                k: info[k]
                for k in (
                    "artist",
                    "album",
                    "album_artist",
                    "disc_number",
                    "duration_ms",
                    "genre",
                    "replay_gain",
                )
                if k not in locked and info.get(k) is not None
            },
        }
