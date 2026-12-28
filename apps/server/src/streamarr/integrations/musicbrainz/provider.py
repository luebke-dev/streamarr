"""
MusicBrainz metadata plugin.

Provides artist, album (release-group), and track metadata from the
MusicBrainz open music encyclopedia. No API key required — only a
User-Agent header and 1 request/second rate limiting.

Cover art is fetched from the Cover Art Archive (coverartarchive.org).
"""

import asyncio
import logging
import math
import time
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import httpx
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.core.version import app_version
from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.infrastructure.http.http import make_async_client
from streamarr.integrations.musicbrainz.biography import artist_biography, linked_entity
from streamarr.integrations.musicbrainz.shared_lookup import shared_lookup
from streamarr.modules.metadata.providers.base import MetadataBase
from streamarr.modules.metadata.providers.recordings import NewRecording
from streamarr.modules.metadata.providers.response_cache import CatalogCache
from streamarr.modules.music.services.tracks import music_key, music_query_words
from streamarr.shared.dates import release_timestamp

logger = logging.getLogger(__name__)

_RATE_LIMIT_DELAY = 1.2
_RATE_KEY = "metadata:musicbrainz:rate"
_USER_AGENT = f"Streamarr/{app_version()} (https://github.com/luebke-dev/streamarr)"
_next_request_time = 0.0
_response_cache = CatalogCache()


def _phrase(text: str) -> str:
    """Search literal names, including quotes and Lucene operators."""
    return '"' + " ".join(text.split()).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _title_query(text: str, artist: str | None = None) -> str:
    if artist:
        return f"{_phrase(text)} AND artist:{_phrase(artist)}"
    # The default index searches the title. Also try artist + title in either
    # order without spending another request per word or losing title-only hits.
    clauses = [_phrase(text)]
    words = music_query_words(text)
    if 1 < len(words) <= 7 and len(text.encode()) <= 96:
        for i in range(1, len(words)):
            left = _phrase(" ".join(words[:i]))
            right = _phrase(" ".join(words[i:]))
            clauses.extend(
                (f"(artist:{left} AND {right})^3", f"({left} AND artist:{right})^3")
            )
    return " OR ".join(clauses)


def _edition_order(release: dict) -> tuple:
    group = release["release-group"]
    return (
        release.get("status") != "Official",
        group.get("primary-type") != "Album",
        bool(group.get("secondary-types")),
        release.get("date") or "9999",
    )


def valid_mbid(value: object) -> str | None:
    try:
        return str(UUID(str(value)))
    except ValueError:
        return None


async def _reserve_request() -> bool:
    """Share a request budget across API processes, workers and search sections."""
    global _next_request_time
    deadline = time.monotonic() + 7
    while (now := time.monotonic()) < deadline:
        if _next_request_time > deadline:
            return False
        if _next_request_time > now:
            await asyncio.sleep(_next_request_time - now)
            continue
        try:
            redis = await get_redis()
            if not await redis.set(
                _RATE_KEY, "1", nx=True, px=int(_RATE_LIMIT_DELAY * 1000)
            ):
                remaining = await redis.pttl(_RATE_KEY) / 1000
                if time.monotonic() + remaining > deadline:
                    return False
                await asyncio.sleep(max(0.05, remaining))
                continue
        except (RedisError, OSError):
            return False
        _next_request_time = time.monotonic() + _RATE_LIMIT_DELAY
        return True
    return False


async def _defer_requests(retry_after: str, attempt: int) -> bool:
    """Back off the whole catalog on overload, never shortening a longer pause."""
    global _next_request_time
    retry_after = retry_after.strip()
    seconds = 0
    if retry_after.isdecimal() and len(retry_after) <= 9:
        seconds = int(retry_after)
    elif until := release_timestamp(retry_after):
        seconds = math.ceil((until - datetime.now(UTC)).total_seconds())
    delay = max(2 * (attempt + 1), seconds)
    _next_request_time = max(_next_request_time, time.monotonic() + delay)
    try:
        redis = await get_redis()
        if not await redis.set(_RATE_KEY, "1", nx=True, ex=delay):
            await redis.expire(_RATE_KEY, delay, gt=True)
    except (RedisError, OSError):
        pass  # The in-process deadline still applies while Redis is unavailable.
    return delay <= 4


def _artist_summary(row: dict) -> str:
    """A brief catalog description without treating a country code as a bio."""
    area = row.get("begin-area") or row.get("area") or {}
    start = (row.get("life-span") or {}).get("begin") or ""
    genres = [
        genre
        for genre in row.get("genres") or ()
        if isinstance(genre, dict) and genre.get("name") and genre.get("count", 0) > 0
    ]
    genre = max(genres, key=lambda g: g["count"])["name"] if genres else None
    parts = [row.get("disambiguation") or genre, area.get("name"), start[:4]]
    return " · ".join(dict.fromkeys(part for part in parts if part))


def _release_group(row: dict) -> dict[str, Any]:
    """Preserve both the format and the qualifiers for a catalog or local album."""
    secondary = row.get("secondary-types")
    return {
        "title": row.get("title", ""),
        "mbid": row.get("id", ""),
        "primary_type": row.get("primary-type") or "",
        "secondary_types": [t for t in secondary if isinstance(t, str) and t]
        if isinstance(secondary, list)
        else [],
        "first_release_date": row.get("first-release-date", ""),
    }


def _artist_ids(row: dict) -> list[str]:
    return [
        artist
        for credit in row.get("artist-credit") or []
        if isinstance(credit, dict)
        and (artist := valid_mbid((credit.get("artist") or {}).get("id")))
    ]


def _credit(row: dict) -> str:
    return "".join(
        (credit.get("name") or (credit.get("artist") or {}).get("name") or "")
        + (credit.get("joinphrase") or "")
        for credit in row.get("artist-credit") or []
        if isinstance(credit, dict)
    ).strip()


class MusicBrainz(MetadataBase):
    artist_key = "musicbrainz_artist"
    recording_key = "musicbrainz_recording"
    artist_id = staticmethod(valid_mbid)

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        disabled: bool = False,
        include_global_search: bool = False,
        artist_biographies: bool = False,
        preferred_language: str = "en",
    ) -> None:
        self.disabled = disabled
        self.include_global_search = include_global_search
        self.biography_language = preferred_language if artist_biographies else None
        self.base_url = "https://musicbrainz.org/ws/2"
        self.client = client or make_async_client()

    def get_name(self) -> str:
        return "MusicBrainz"

    def get_config_schema(self) -> dict[str, Any]:
        return {
            "disabled": {
                "type": "boolean",
                "label": "Disable MusicBrainz lookups",
                "required": False,
            },
            "artist_biographies": {
                "type": "boolean",
                "label": "Load artist biographies from linked Wikipedia articles",
                "required": False,
            },
            "include_global_search": {
                "type": "boolean",
                "label": "Also send general searches to MusicBrainz",
                "required": False,
            },
        }

    async def _request(
        self,
        endpoint: str,
        params: dict | None = None,
        *,
        refresh: bool = False,
        require_response: bool = False,
    ) -> dict[str, Any]:
        if self.disabled:
            return {}
        key = _response_cache.key(endpoint, params)
        if not refresh and (cached := _response_cache.get(key)):
            return cached
        result = await shared_lookup(
            key, lambda: self._fetch(key, endpoint, params, refresh)
        )
        if result is None:
            if require_response:
                raise ConnectionError("MusicBrainz lookup unavailable")
            return {}
        _response_cache.put(key, result)
        return result

    async def _fetch(
        self, key: bytes, endpoint: str, params: dict | None, refresh: bool
    ) -> dict[str, Any] | None:
        # Browsing hundreds of releases happens in the worker. Retry a busy
        # page there without holding up interactive search or starting over.
        attempts = (
            3 if endpoint == "release-group" and params and "artist" in params else 2
        )
        for attempt in range(attempts):
            if not await _reserve_request():
                return None
            # A concurrent request may have populated the cache while we waited.
            if not refresh and (cached := _response_cache.get(key)):
                return cached
            try:
                response = await self.client.get(
                    f"{self.base_url}/{endpoint}",
                    params={**(params or {}), "fmt": "json"},
                    headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
                    timeout=6.0,
                )
                if response.status_code in {429, 503}:
                    retry = await _defer_requests(
                        response.headers.get("Retry-After", ""), attempt
                    )
                    if not retry or attempt + 1 == attempts:
                        return None
                    continue
                response.raise_for_status()
                result = response.json()
                if not isinstance(result, dict) or not result or "error" in result:
                    return None
                return result
            except (httpx.HTTPError, ValueError) as exc:
                if isinstance(
                    exc, httpx.HTTPStatusError
                ) and exc.response.status_code in {404, 410}:
                    return {}
                logger.warning(
                    "MusicBrainz lookup unavailable for %s", endpoint.split("/")[0]
                )
                return None
        return None

    # ==================== Search ====================

    async def _search_rows(self, endpoint: str, query: str, limit: int) -> list[dict]:
        if self.disabled:
            return []
        result = await self._request(endpoint, {"query": query, "limit": limit})
        rows = result.get(endpoint + "s")
        if not isinstance(rows, list):
            # Let the shared provider aggregator mark just this section as
            # unavailable. A real, successful zero-hit result is an empty list.
            raise ConnectionError(f"MusicBrainz {endpoint} search unavailable")
        return [row for row in rows if isinstance(row, dict)]

    async def search_artists(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Search for artists by name."""
        artists = await self._search_rows("artist", _phrase(query), limit)
        return [
            {
                "name": a.get("name", ""),
                "mbid": a.get("id", ""),
                "type": a.get("type", ""),
                "country": a.get("country", ""),
                "disambiguation": a.get("disambiguation", ""),
                "summary": _artist_summary(a),
                "score": a.get("score", 0),
                "tags": [t.get("name") for t in a.get("tags", [])],
            }
            for a in artists
        ]

    async def search_albums(
        self, query: str, artist: str | None = None, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Search for albums (release groups) by name, optionally filtered by artist."""
        groups = await self._search_rows(
            "release-group", _title_query(query, artist), limit
        )
        return [
            {
                **_release_group(rg),
                "artist_name": _credit(rg),
                "artist_mbid": (
                    (rg.get("artist-credit") or [{}])[0].get("artist") or {}
                ).get("id"),
                "score": rg.get("score", 0),
            }
            for rg in groups
        ]

    async def new_recordings(
        self, artist: str, start: date, end: date
    ) -> list[NewRecording]:
        """Only official recordings first released in the requested week."""
        if not (artist_id := valid_mbid(artist)) or end < start:
            return []
        rows = await self._search_rows(
            "recording",
            f"arid:{artist_id} AND firstreleasedate:[{start} TO {end}] AND status:official AND NOT video:true",
            100,
        )
        result = []
        for row in rows:
            credits = row.get("artist-credit") or []
            if not credits or (credits[0].get("artist") or {}).get("id") != artist_id:
                continue
            rid = valid_mbid(row.get("id"))
            if not rid or not row.get("title") or row.get("video") in (True, "true"):
                continue
            try:
                first = date.fromisoformat(row.get("first-release-date") or "")
            except (TypeError, ValueError):
                continue
            if not start <= first <= end:
                continue
            releases = [
                release
                for release in row.get("releases") or []
                if release.get("status") == "Official"
                and valid_mbid(release.get("id"))
                and valid_mbid((release.get("release-group") or {}).get("id"))
                and release.get("date")
                and release["date"] <= end.isoformat()
                and "Compilation"
                not in (
                    (release.get("release-group") or {}).get("secondary-types") or []
                )
            ]
            if not releases:
                continue
            chosen = min(releases, key=_edition_order)
            result.append(
                NewRecording(
                    recording_id=rid,
                    title=row["title"],
                    first_release_date=first,
                    album_id=chosen["release-group"]["id"],
                    edition_id=chosen["id"],
                )
            )
        return result

    async def catalog_recording(
        self, db: AsyncSession, artist: str, recording: NewRecording
    ) -> UUID | None:
        from streamarr.modules.music.services.catalog import MusicCatalog

        track = await MusicCatalog(db, self).album(
            recording.album_id,
            recording=recording.recording_id,
            edition=recording.edition_id,
            expected_artist=artist,
            require_response=True,
        )
        return track.guid if track else None

    async def search_tracks(self, query: str, limit: int = 15) -> list[dict[str, Any]]:
        """A song belongs to an edition, so keep its release-group with the recording."""
        # Prefer official albums without suppressing singles or live-only tracks.
        studio = "" if "live" in music_key(query).split() else " AND NOT comment:live"
        lookup = (
            f"({_title_query(query)}) AND NOT video:true AND "
            f"((status:official AND primarytype:album{studio})^3 OR *:*)"
        )
        recordings = await self._search_rows("recording", lookup, limit)
        # MusicBrainz can return live and studio takes with the same title.
        # Rank exact matches ahead of covers and prefer an original release.
        wanted = music_key(query)
        ranked = []
        for recording in recordings:
            releases = [
                release
                for release in recording.get("releases") or []
                if valid_mbid(release.get("id"))
                and valid_mbid((release.get("release-group") or {}).get("id"))
            ]
            if not releases:
                continue
            release = min(releases, key=_edition_order)
            artist = _credit(recording)
            name = recording.get("title") or ""
            exact = wanted in (
                music_key(name),
                music_key(f"{artist} {name}"),
                music_key(f"{name} {artist}"),
            )
            # A concert can appear as a bonus track on the original release
            # group. Inspect the recording as well as the chosen edition.
            live = "live" in music_key(recording.get("disambiguation") or "").split()
            rank = (
                (0, live and bool(studio), *_edition_order(release), -len(releases))
                if exact
                else (1,)
            )
            track = {
                "title": name,
                "disambiguation": recording.get("disambiguation"),
                "mbid": recording.get("id"),
                "score": recording.get("score"),
                "artist_name": artist,
                "album": release.get("title"),
                "album_mbid": release["release-group"]["id"],
                "release_mbid": release.get("id"),
                "first_release_date": release.get("date"),
            }
            ranked.append((rank, track))
        ranked.sort(key=lambda pair: pair[0])
        return [track for _, track in ranked]

    # ==================== Details ====================

    async def _artist_groups(self, mbid: str, *, refresh: bool) -> list[dict] | None:
        """Browse all pages. Never publish a partial page set on provider failure."""
        groups: dict[str, dict] = {}
        offset = 0
        expected = None
        while True:
            page = await self._request(
                "release-group",
                {
                    "artist": mbid,
                    "release-group-status": "website-default",
                    "limit": 100,
                    "offset": offset,
                },
                refresh=refresh,
            )
            total = page.get("release-group-count")
            rows = page.get("release-groups")
            if (
                not isinstance(total, int)
                or total < 0
                or (expected is not None and total != expected)
                or not isinstance(rows, list)
                or page.get("release-group-offset", offset) != offset
            ):
                return None
            expected = total
            for row in rows:
                if (
                    not isinstance(row, dict)
                    or not valid_mbid(row.get("id"))
                    or not row.get("title")
                ):
                    return None
                groups[row["id"]] = row
            offset += len(rows)
            if offset > total or len(groups) != offset or (not rows and offset < total):
                return None
            if offset == total:
                return list(groups.values())

    async def get_artist_details(
        self, mbid: str, *, refresh: bool = False, defer_large: bool = False
    ) -> dict[str, Any]:
        """Return a verified profile. Interactive callers can defer large catalogs."""
        result = await self._request(
            f"artist/{mbid}",
            params={
                "inc": "tags genres release-groups"
                + (" url-rels" if self.biography_language else "")
            },
            refresh=refresh,
        )
        if not result or result.get("id") != mbid:
            return {}

        # MusicBrainz limits entities embedded via inc= to 25, even if the
        # artist has hundreds of releases. Small lookups need only one call.
        groups = result.get("release-groups") or []
        needs_browse = len(groups) >= 25 or result.get("release-group-count", 0) > len(
            groups
        )
        deferred = defer_large and not refresh and needs_browse
        if deferred:
            # Never mistake the first embedded page for a complete discography.
            groups = []
        elif refresh or needs_browse:
            groups = await self._artist_groups(mbid, refresh=refresh)
            if groups is None:
                return {}
        groups = sorted(
            groups, key=lambda rg: rg.get("first-release-date") or "", reverse=True
        )
        groups.sort(
            key=lambda rg: (
                rg.get("primary-type") != "Album",
                rg.get("primary-type") == "Single",
                bool(rg.get("secondary-types")),
            )
        )
        return {
            "name": result.get("name", ""),
            "mbid": result.get("id", ""),
            "type": result.get("type", ""),
            "country": result.get("country", ""),
            "disambiguation": result.get("disambiguation", ""),
            "summary": _artist_summary(result),
            "wikidata": linked_entity(result),
            "begin_date": result.get("life-span", {}).get("begin"),
            "end_date": result.get("life-span", {}).get("end"),
            "tags": [t.get("name") for t in result.get("tags", [])],
            "release_groups": [_release_group(rg) for rg in groups],
            "discography_deferred": deferred,
        }

    async def get_artist_biography(
        self, entity: str, *, refresh: bool = False
    ) -> dict[str, Any] | None:
        if self.disabled or not self.biography_language:
            return None
        return await artist_biography(
            self.client,
            _response_cache,
            _USER_AGENT,
            entity,
            self.biography_language,
            refresh=refresh,
        )

    async def get_album_details(
        self, mbid: str, *, require_response: bool = False
    ) -> dict[str, Any]:
        """Get detailed album (release-group) information by MBID.

        Returns the release group details. To get tracks, use get_album_tracks()
        which fetches the first release of this group.
        """
        result = await self._request(
            f"release-group/{mbid}",
            params={"inc": "artists tags releases"},
            require_response=require_response,
        )
        if not result or "error" in result:
            return {}

        artists = result.get("artist-credit", [])
        artist_names = [a.get("name", "") for a in artists if a.get("name")]

        releases = [
            row for row in result.get("releases") or [] if valid_mbid(row.get("id"))
        ]
        preferred: dict[str, Any] = min(
            releases,
            key=lambda row: (
                row.get("status") != "Official",
                row.get("date") or "9999",
                row["id"],
            ),
            default={},
        )

        return {
            **_release_group(result),
            "artists": artist_names,
            "artist_mbids": _artist_ids(result),
            "artist_mbid": artists[0]["artist"]["id"]
            if artists and artists[0].get("artist")
            else "",
            "tags": [t.get("name") for t in result.get("tags", [])],
            "first_release_mbid": preferred.get("id"),
            "release_ids": [row["id"] for row in releases],
            "release_count": len(releases),
        }

    async def get_album_tracks(
        self,
        release_group_mbid: str,
        *,
        release_mbid: str | None = None,
        require_response: bool = False,
    ) -> list[dict[str, Any]]:
        if not release_mbid:
            details = await self.get_album_details(
                release_group_mbid, require_response=require_response
            )
            release_mbid = details.get("first_release_mbid")
        if not valid_mbid(release_mbid):
            return []
        result = await self._request(
            f"release/{release_mbid}",
            params={"inc": "recordings artist-credits release-groups isrcs"},
            require_response=require_response,
        )
        if (result.get("release-group") or {}).get("id") != release_group_mbid:
            return []
        if not result or "error" in result:
            return []

        tracks = []
        album_artist_ids = _artist_ids(result)
        for medium in result.get("media", []):
            disc_number = medium.get("position", 1)
            for track in medium.get("tracks", []):
                recording = track.get("recording", {})
                tracks.append(
                    {
                        "title": track.get("title") or recording.get("title", ""),
                        "artist": _credit(track) or _credit(recording),
                        "artist_mbids": _artist_ids(track) or _artist_ids(recording),
                        "album_artist_mbids": album_artist_ids,
                        "isrcs": recording.get("isrcs") or [],
                        "track_mbid": track.get("id"),
                        "mbid": recording.get("id", ""),
                        "position": track.get("position", 0),
                        "disc_number": disc_number,
                        "length_ms": recording.get("length") or track.get("length"),
                    }
                )

        return tracks

    # ==================== Cover Art ====================

    @staticmethod
    def cover_url(release_group_mbid: str) -> str | None:
        """Only issue URLs for known release-group identifiers."""
        group = valid_mbid(release_group_mbid)
        return (
            f"https://coverartarchive.org/release-group/{group}/front-500"
            if group
            else None
        )

    async def get_cover_art_url(self, release_group_mbid: str) -> str | None:
        return self.cover_url(release_group_mbid)

    # ==================== Search interface (MetadataBase) ====================

    async def search(self, query: str, **kwargs) -> list[dict[str, Any]]:
        """Search for artists (primary search interface)."""
        search_type = kwargs.get("search_type", "artist")
        if search_type == "album":
            return await self.search_albums(query, artist=kwargs.get("artist"))
        return await self.search_artists(query)

    async def get_details(self, media_id: str | int, **kwargs) -> dict[str, Any]:
        """Get details by MBID."""
        media_type = kwargs.get("media_type", "artist")
        if media_type == "album":
            return await self.get_album_details(str(media_id))
        return await self.get_artist_details(str(media_id))

    async def close(self) -> None:
        """Clean up resources."""
        if self.client:
            await self.client.aclose()

    async def validate_config(self, config: dict[str, Any]) -> dict[str, Any]:
        """Validate MusicBrainz configuration (no credentials needed)."""
        if config.get("disabled"):
            return {"valid": True, "errors": []}
        data = await self._request("artist", {"query": "Mozart", "limit": 1})
        return (
            {"valid": True, "errors": []}
            if "artists" in data
            else {"valid": False, "errors": ["MusicBrainz is not available"]}
        )


# Export plugin class for loader
PLUGIN_CLASS = MusicBrainz
