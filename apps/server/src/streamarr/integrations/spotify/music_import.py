"""Spotify metadata for the shared, provider-independent music collection."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.integrations.spotify.provider import Spotify
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.libraries.services.music_collection import (
    MusicCollection,
    children_changed,
)
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.settings.services.store import SettingsService
from streamarr.shared.dates import parse_partial_date
from streamarr.shared.extra_data import load_extra_data


def _poster(data):
    return next(
        (row["url"] for row in data.get("images") or [] if row.get("url")), None
    )


class SpotifyMusicImportService:
    """Search and background imports share the same artist, album and track writes."""

    def __init__(self, db: AsyncSession, *, client: Spotify | None = None):
        self.db = db
        self.collection = MusicCollection(db)
        self.client = client

    @property
    def media_service(self):
        return self.collection.media

    async def _get_spotify_client(self):
        if self.client:
            return self.client
        client_id, secret = await SettingsService(self.db).get_spotify_credentials()
        return (
            Spotify(client_id=client_id, client_secret=secret)
            if client_id and secret
            else None
        )

    async def _ensure_music_library(self):
        library = await LibraryService(self.db).get_library_by_type("MUSIC")
        return library is not None and library.enabled

    async def _artist(self, artist_id, details, existing=None):
        artist = existing or await self.collection.reference(
            MediaType.ARTISTS, "spotify", artist_id, details["name"]
        )
        locks = load_extra_data(artist).get("locked_fields") or ()
        if not artist.poster_path and "poster_path" not in locks:
            artist.poster_path = _poster(details)
        if "genres" not in locks and (genres := details.get("genres")):
            await self.media_service.set_genres(artist.guid, genres, commit=False)
        return artist

    async def import_artist(
        self,
        spotify_id: str,
        *,
        refresh: bool = False,
        existing: MediaItem | None = None,
    ) -> dict | None:
        """Store album suggestions. Only an explicit bulk worker job imports the entire list."""
        if existing is not None and (
            existing.media_type != MediaType.ARTISTS
            or not any(
                e.provider == "spotify" and e.external_id == spotify_id
                for e in existing.external_ids
            )
        ):
            return None
        if not refresh and await self.media_service.get_by_external_id(
            "spotify", spotify_id, MediaType.ARTISTS
        ):
            return None
        if not await self._ensure_music_library() or not (
            spotify := await self._get_spotify_client()
        ):
            return None
        try:
            details = await spotify.get_artist_details(spotify_id, refresh=refresh)
            if (
                not details
                or not details.get("name")
                or details.get("id", spotify_id) != spotify_id
            ):
                return None
            # Only a metadata request needs the entire discography. Preserve
            # the explicit bulk job's bounded list of album imports.
            albums = (
                await spotify.get_artist_albums(
                    spotify_id,
                    limit=None if refresh else 20,
                    include_groups="album,single,compilation"
                    if refresh
                    else "album,single",
                    refresh=refresh,
                )
                or []
            )
            suggestions = [
                {
                    "type": "music",
                    "music_type": "album",
                    "spotify_id": album["id"],
                    "title": album["name"],
                    "poster_path": _poster(album),
                    "release_date": album.get("release_date"),
                    "release_type": (album.get("album_type") or "album").title(),
                }
                for album in albums
                if album.get("id") and album.get("name")
            ]
            if refresh and not suggestions:
                return None
            artist = await self._artist(spotify_id, details, existing)
            suggestions.sort(key=lambda row: row["release_type"] == "Single")
            await self.collection.save_discography(artist, suggestions)
            return {
                "artist_title": artist.title,
                "album_ids": [a["id"] for a in albums if a.get("id")],
            }
        finally:
            if not self.client:
                await spotify.close()

    async def _create_or_get_artist(self, data: dict, spotify):
        artist_id = data.get("id")
        if not artist_id or not data.get("name"):
            return None, []
        existing = await self.media_service.get_by_external_id(
            "spotify", artist_id, MediaType.ARTISTS
        )
        if existing:
            return existing, []
        details = await spotify.get_artist_details(artist_id) or {}
        artist = await self._artist(artist_id, {**data, **details})
        return artist, details.get("genres") or []

    async def import_album(self, spotify_id: str) -> dict | None:
        if await self.media_service.get_by_external_id(
            "spotify", spotify_id, MediaType.ALBUMS
        ):
            return None
        if not await self._ensure_music_library() or not (
            spotify := await self._get_spotify_client()
        ):
            return None
        try:
            details = await spotify.get_album_details(spotify_id)
            if not details or not details.get("name"):
                return None
            tracks = await spotify.get_album_tracks(spotify_id)
            if not tracks:
                return None
            artists = details.get("artists") or []
            names = ", ".join(a["name"] for a in artists if a.get("name"))
            primary = next((a for a in artists if a.get("id") and a.get("name")), None)
            artist, genres = (
                await self._create_or_get_artist(primary, spotify)
                if primary
                else (None, [])
            )
            date = parse_partial_date(details.get("release_date"))
            album = await self.collection.reference(
                MediaType.ALBUMS,
                "spotify",
                spotify_id,
                details["name"],
                parent=artist,
                date=date,
            )
            if not album.poster_path:
                album.poster_path = _poster(details)
            if not album.description:
                album.description = names or None
            if date and not album.release_date:
                album.release_date = datetime.combine(date, datetime.min.time())
            album.extra_data = {**load_extra_data(album), "spotify_album": spotify_id}
            if genres := details.get("genres") or genres:
                await self.media_service.set_genres(album.guid, genres, commit=False)
            await self.collection.select_album(album)
            for track in tracks:
                await self._import_track(track, album)
            # Notify only after the parent and all of its children are committed.
            await self.db.commit()
            if artist:
                await children_changed(artist.guid)
            await children_changed(album.guid)
            return {"album_title": album.title, "track_count": len(tracks)}
        finally:
            if not self.client:
                await spotify.close()

    async def _import_track(self, track: dict, album) -> None:
        track_id = track.get("id")
        if not track_id or not track.get("name"):
            return
        if await self.media_service.get_by_external_id(
            "spotify", track_id, MediaType.SONGS
        ):
            return
        artists = ", ".join(
            a["name"] for a in track.get("artists") or [] if a.get("name")
        )
        song = await self.collection.resolve_track(
            {
                "title": track["name"],
                "album": album.title,
                "album_artist": album.description,
                "artist": artists or album.description,
                "track": track.get("track_number"),
                "disc_number": track.get("disc_number") or 1,
                "duration_ms": track.get("duration_ms"),
            }
        )
        if not song.poster_path:
            song.poster_path = album.poster_path
        await self.media_service.add_external_id(
            song.guid, "spotify", track_id, commit=False
        )
