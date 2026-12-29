"""MusicBrainz discovery and explicit selections in the shared music library."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.integrations.musicbrainz.provider import MusicBrainz, valid_mbid
from streamarr.modules.libraries.services.music_collection import (
    MusicCollection,
    children_changed,
)
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.metadata.providers.recordings import NewRecording
from streamarr.modules.music.services.tracks import name_key
from streamarr.shared.dates import parse_partial_date
from streamarr.shared.extra_data import load_extra_data

ARTIST = MusicBrainz.artist_key
ALBUM = "musicbrainz_album"
RECORDING = MusicBrainz.recording_key
KINDS = {
    "artist": MediaType.ARTISTS,
    "album": MediaType.ALBUMS,
    "track": MediaType.SONGS,
}
PROVIDERS = {
    MediaType.ARTISTS: ARTIST,
    MediaType.ALBUMS: ALBUM,
    MediaType.SONGS: RECORDING,
}


def _cover(group: str | None) -> str | None:
    return MusicBrainz.cover_url(group) if group else None


def _release_types(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "release_type": data.get("primary_type") or None,
        "secondary_types": data.get("secondary_types") or [],
    }


def _entry(raw: dict[str, Any], kind: str) -> dict[str, Any] | None:
    """A provider hit is metadata, never a playable source."""
    mbid = valid_mbid(raw.get("mbid"))
    title = raw.get("title") or raw.get("name")
    if not mbid or not title:
        return None
    group = (
        valid_mbid(raw.get("album_mbid"))
        if kind == "track"
        else mbid
        if kind == "album"
        else None
    )
    edition = valid_mbid(raw.get("release_mbid"))
    if kind == "track" and (not group or not edition):
        return None
    description = (
        raw.get("artist_name") or raw.get("summary") or raw.get("disambiguation")
    )
    if kind == "track" and raw.get("album"):
        description = " · ".join(
            filter(None, (description, raw["album"], raw.get("disambiguation")))
        )
    score = str(raw.get("score") or "")
    date = parse_partial_date(raw.get("first_release_date"))
    return {
        "type": "music",
        "music_type": kind,
        "musicbrainz_id": mbid,
        "album_mbid": group if kind == "track" else None,
        "release_mbid": edition,
        "title": title,
        "description": description,
        "poster_path": _cover(group),
        "score": float(score) if score.isdecimal() and len(score) < 4 else 0,
        "release_date": date.isoformat() if date else None,
        "source": "musicbrainz",
        "in_library": False,
    }


async def search_music(
    client: MusicBrainz, query: str, kind: str
) -> dict[str, list[dict]]:
    search = {
        "artist": client.search_artists,
        "album": client.search_albums,
        "track": client.search_tracks,
    }
    # Leave room for all three staggered requests and one short backoff.
    async with asyncio.timeout(7):
        results = await search[kind](query, limit=12)
    # Several editions can present the exact same track in a release group.
    # Collapse only indistinguishable search rows, never catalog recordings.
    hits = []
    seen = set()
    for item in results:
        row = _entry(item, kind)
        if not row:
            continue
        if kind == "track":
            key = row["album_mbid"], row["title"], row["description"]
            if key in seen:
                continue
            seen.add(key)
        hits.append(row)
    return {"hits": hits}


class MusicCatalog:
    """Create only what the user opened. Keep editions and recordings distinct."""

    def __init__(self, db: AsyncSession, provider: MusicBrainz):
        self.db = db
        self.client = provider
        self.collection = MusicCollection(db)
        self.media = self.collection.media

    async def artist(
        self,
        artist_id: str,
        *,
        existing: MediaItem | None = None,
        defer_large: bool = False,
    ) -> MediaItem | None:
        data = await self.client.get_artist_details(
            artist_id, refresh=existing is not None, defer_large=defer_large
        )
        if not data.get("name") or data.get("mbid") != artist_id:
            return None
        groups = [
            {**row, **_release_types(group)}
            for group in data.get("release_groups", [])
            if (row := _entry(group, "album"))
        ]
        if existing is None:
            item = await self.collection.reference(
                MediaType.ARTISTS, ARTIST, artist_id, data["name"]
            )
        else:
            # A refresh must target the original profile, even if its local
            # name was edited. Never create or reassign a different artist.
            if not groups or existing.media_type != MediaType.ARTISTS:
                return None
            owner = await self.media.get_by_external_id(
                ARTIST, artist_id, MediaType.ARTISTS
            )
            if owner and owner.guid != existing.guid:
                return None
            if not owner:
                if any(e.provider == ARTIST for e in existing.external_ids):
                    return None
                await self.media.add_external_id(
                    existing.guid, ARTIST, artist_id, commit=False
                )
            item = existing
            previous = {
                row["musicbrainz_id"]: row.get("poster_path")
                for row in load_extra_data(item).get("release_groups") or []
                if isinstance(row, dict) and row.get("musicbrainz_id")
            }
            for group in groups:
                if cover := previous.get(group["musicbrainz_id"]):
                    group["poster_path"] = cover
        from streamarr.modules.automation.jobs.descriptions import queue_descriptions

        await self._artist_description(item, data, refresh=existing is not None)
        await queue_descriptions(self.db, [item])
        if data.get("discography_deferred"):
            # Publish the artist's identity before the worker starts. Preserve
            # any previously complete discography until every page is available.
            await self.db.commit()
        else:
            await self.collection.save_discography(item, groups)
        return item

    async def _artist_description(
        self, item: MediaItem, data: dict, *, refresh: bool
    ) -> None:
        extra = load_extra_data(item)
        provenance = dict(extra.get("metadata_provenance") or {})
        source = provenance.get("description")
        if "description" in (extra.get("locked_fields") or ()) or source in {
            "manual",
            "local",
        }:
            return
        # Older imports used just the disambiguation or even the country code.
        current = (item.description or "").strip()
        if (
            current
            and source not in {"musicbrainz", "wikipedia"}
            and current not in (data.get("country"), data.get("disambiguation"))
        ):
            return
        summary = data.get("summary") or data.get("disambiguation")
        entity = data.get("wikidata")
        bio = (
            await self.client.get_artist_biography(entity, refresh=refresh)
            if entity
            else None
        )
        if bio:
            item.description = bio["text"]
            provenance["description"] = "wikipedia"
            extra = {
                **extra,
                "artist_biography": {
                    "language": bio["language"],
                    "page_id": bio["page_id"],
                },
            }
        elif current and source == "wikipedia":
            # Never downgrade a known article when Wikimedia is unavailable.
            return
        elif summary or (current and current == data.get("country")):
            item.description = summary or None
            provenance["description"] = "musicbrainz"
        else:
            return
        item.extra_data = {**extra, "metadata_provenance": provenance}

    async def album(
        self,
        group_id: str,
        *,
        recording: str | None = None,
        edition: str | None = None,
        expected_artist: str | None = None,
        require_response: bool = False,
    ):
        data = await self.client.get_album_details(
            group_id, require_response=require_response
        )
        artist_id = valid_mbid(data.get("artist_mbid"))
        names = data.get("artists") or []
        if (
            not artist_id
            or (expected_artist and artist_id != expected_artist)
            or not names
            or data.get("mbid") != group_id
            or not data.get("title")
        ):
            return None
        edition = valid_mbid(edition or data.get("first_release_mbid"))
        if not edition:
            return None
        # The release endpoint also verifies the release-group relationship.
        rows = await self.client.get_album_tracks(
            group_id, release_mbid=edition, require_response=require_response
        )
        rows = [
            r
            for r in rows
            if r.get("title") and r.get("position") and r.get("disc_number")
        ]
        if not rows or (
            recording and not any(r.get("mbid") == recording for r in rows)
        ):
            return None
        date = parse_partial_date(data.get("first_release_date"))
        artist = await self.collection.reference(
            MediaType.ARTISTS, ARTIST, artist_id, names[0]
        )
        album = await self.collection.reference(
            MediaType.ALBUMS, ALBUM, group_id, data["title"], parent=artist, date=date
        )
        extra = load_extra_data(album)
        if extra.get("musicbrainz_release") and extra["musicbrainz_release"] != edition:
            # Don't merge a different track listing into a previously selected edition.
            songs = await self.media.get_children(album.guid)
            return (
                next(
                    (
                        song
                        for song in songs
                        if load_extra_data(song).get("musicbrainz_recording")
                        == recording
                    ),
                    None,
                )
                if recording
                else album
            )
        locked = set(extra.get("locked_fields") or ())
        album.extra_data = {
            **extra,
            ALBUM: group_id,
            "musicbrainz_release": edition,
            "musicbrainz_artist_ids": rows[0].get("album_artist_mbids")
            or data.get("artist_mbids")
            or [],
            **{
                key: value
                for key, value in _release_types(data).items()
                if key not in locked
            },
        }
        if not album.poster_path and "poster_path" not in locked:
            album.poster_path = _cover(group_id)
        if not album.description and "description" not in locked:
            album.description = ", ".join(names)
        if not album.release_date and date and "release_date" not in locked:
            album.release_date = datetime.combine(date, datetime.min.time())
        await self.collection.select_album(album)
        selected = None if recording else album
        seen = set()
        for row in rows:
            key = row["disc_number"], row["position"], name_key(row["title"])
            if key in seen:
                continue
            seen.add(key)
            song = await self.collection.resolve_track(
                {
                    "title": row["title"],
                    "track": row["position"],
                    "disc_number": row["disc_number"],
                    "album": album.title,
                    "album_artist": artist.title,
                    "artist": row.get("artist") or album.description,
                    "duration_ms": row.get("length_ms"),
                }
            )
            song_extra = {**load_extra_data(song)}
            # One recording can occur on different albums. The global
            # external-ID table must not reparent an existing song.
            if rid := valid_mbid(row.get("mbid")):
                song_extra["musicbrainz_recording"] = rid
                ids = song_extra.get("external_ids")
                song_extra["external_ids"] = {
                    **(ids if isinstance(ids, dict) else {}),
                    RECORDING: rid,
                }
            if tid := valid_mbid(row.get("track_mbid")):
                song_extra["musicbrainz_track"] = tid
            if row.get("artist_mbids"):
                song_extra["musicbrainz_artist_ids"] = row["artist_mbids"]
            if row.get("isrcs"):
                song_extra["isrcs"] = row["isrcs"]
            song.extra_data = song_extra
            if not song.poster_path and "poster_path" not in (
                song_extra.get("locked_fields") or ()
            ):
                song.poster_path = album.poster_path
            if recording and recording == row.get("mbid"):
                selected = song
        await self.db.commit()
        await children_changed(artist.guid)
        await children_changed(album.guid)
        return selected


class MusicBrainzSource(MusicBrainz):
    """Connect Release Radar to the same album import as an explicit selection."""

    async def catalog_recording(
        self, db: AsyncSession, artist: str, recording: NewRecording
    ) -> UUID | None:
        track = await MusicCatalog(db, self).album(
            recording.album_id,
            recording=recording.recording_id,
            edition=recording.edition_id,
            expected_artist=artist,
            require_response=True,
        )
        return track.guid if track else None
