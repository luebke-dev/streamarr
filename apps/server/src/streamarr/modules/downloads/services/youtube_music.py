"""Rank only uniquely identified recordings alongside ordinary music results."""

import asyncio
import logging
import re

import httpx

from streamarr.modules.acquisition.services.release_matcher import MatchResult
from streamarr.modules.downloads.clients.ytdlp_downloader import YtdlpDownloader
from streamarr.modules.downloads.queries import youtube_service
from streamarr.modules.downloads.schemas.youtube import MusicSelection, SongHit
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.music.services.tracks import (
    compatible_credits,
    music_key,
    similar_duration,
    song_title_key,
)
from streamarr.shared.extra_data import load_extra_data

logger = logging.getLogger(__name__)


async def enabled(db) -> bool:
    return await db.scalar(youtube_service().limit(1)) is not None


def _credit(item, artist):
    return load_extra_data(item).get("artist") or item.description or artist or ""


def _same_credit(artist, title, other, other_title) -> bool:
    info = {"artist": other, "title": other_title}
    if compatible_credits(artist, title, info):
        return True
    # MusicBrainz can join named collaborators with a spaced "x". The
    # catalog returns the very same artists as separate comma-delimited runs.
    if "," not in other and "," not in artist:
        return False

    def listed(value):
        return re.sub(r"\s+[x×]\s+", ", ", value, flags=re.I)

    return compatible_credits(listed(artist), title, {**info, "artist": listed(other)})


def _album_key(value: str) -> str:
    # "Band EP 01" and "Band 01" are common catalog spellings. Keep
    # numbers and edition markers such as Deluxe, Live and Remastered.
    return re.sub(r" ep(?= \d+$|$)", "", music_key(value))


def _album_rank(album, title, hit, duration) -> int:
    if not album or not hit.album:
        return 1
    if music_key(album) == music_key(hit.album):
        return 4
    if _album_key(album) == _album_key(hit.album):
        return 3
    # A track may be listed on its own single. Never treat a different
    # named album as a fallback. Require tighter timing for a single.
    single = music_key(hit.album).removesuffix(" single")
    if single == song_title_key(title) and abs(int(duration) - hit.duration_ms) <= 1000:
        return 2
    return 0


def _match_rank(item, artist, album, hit):
    duration = load_extra_data(item).get("duration_ms")
    title = song_title_key(item.title)
    if (
        not title
        or song_title_key(hit.title) != title
        or not _same_credit(_credit(item, artist), item.title, hit.artist, hit.title)
        or not similar_duration(duration, hit.duration_ms)
    ):
        return 0
    return _album_rank(album, item.title, hit, duration)


def unique_hit(item, artist, album, hits: list[SongHit]) -> SongHit | None:
    """Never infer identity from popularity or sort order."""
    unique: dict[str, SongHit] = {}
    choices: list[SongHit] = []
    top = 0
    for hit in hits:
        if hit.source_id in unique:
            if unique[hit.source_id] != hit:
                return None
            continue
        unique[hit.source_id] = hit
        rank = _match_rank(item, artist, album, hit)
        if rank > top:
            choices.clear()
            top = rank
        if rank and rank == top:
            choices.append(hit)
    return choices[0] if len(choices) == 1 else None


def _inspection_credit(hit, meta):
    title = meta.title.strip()
    name = re.sub(r" - Topic$", "", meta.channel, flags=re.I)
    if song_title_key(title) != song_title_key(hit.title):
        name, separator, title = title.partition(" - ")
        if (
            not separator
            or song_title_key(title) != song_title_key(hit.title)
            or not _same_credit(hit.artist, hit.title, name.strip(), title.strip())
        ):
            return False
    artist = meta.artist or name.strip()
    if meta.track and (
        song_title_key(meta.track) != song_title_key(title)
        or not _same_credit(hit.artist, hit.title, artist, meta.track)
    ):
        return False
    return _same_credit(hit.artist, hit.title, artist, title.strip())


def verified_credit(item, artist, album, selection: MusicSelection) -> dict | None:
    """Check the selected edition against the inspected source independently."""
    hit = selection.hit
    meta = selection.inspection.metadata
    rank = _match_rank(item, artist, album, hit)
    if (
        item.media_type != MediaType.SONGS
        or meta.kind != "audio"
        or meta.source_id != hit.source_id
        or not rank
        or not similar_duration(meta.duration_ms, hit.duration_ms)
        or not similar_duration(
            load_extra_data(item).get("duration_ms"), meta.duration_ms
        )
        or not _inspection_credit(hit, meta)
    ):
        return None
    if rank == 2 and (
        not meta.album
        or abs(int(load_extra_data(item)["duration_ms"]) - meta.duration_ms) > 1000
    ):
        return None
    if (
        meta.album
        and (hit.album or album)
        and _album_key(meta.album) != _album_key(hit.album or album)
    ):
        return None
    # Preserve the library edition and complete credit. The importer still
    # checks any tags and identifiers embedded in the file independently.
    return {
        "artist": _credit(item, artist),
        "title": item.title,
        "album": album or hit.album,
    }


def recording(release, link=None) -> MusicSelection:
    """Links can carry an ID only. No indexer may supply a provider descriptor."""
    if release.indexer_guid or (link is not None and link.link_type != "youtube"):
        raise ValueError("Invalid provider")
    selection = MusicSelection.model_validate(
        (release.release_metadata or {}).get("youtube")
    )
    meta = selection.inspection.metadata
    if (
        meta.kind != "audio"
        or selection.hit.source_id != meta.source_id
        or (link is not None and link.link != meta.source_id)
    ):
        raise ValueError("Invalid recording")
    return selection


async def search_song(item, artist, album):
    """Metadata only. No provider outage can cancel a successful indexer search."""
    extra = load_extra_data(item)
    credit = _credit(item, artist)
    if not credit or not extra.get("duration_ms"):
        return None
    query = " ".join(f"{credit} {item.title} {album or ''}".split())[:250]
    client = YtdlpDownloader()
    try:
        async with asyncio.timeout(25):
            hit = unique_hit(item, artist, album, await client.search(query))
            if not hit:
                return None
            inspection = await client.inspect(hit.source_id, "audio")
    except httpx.HTTPStatusError as exc:
        step = exc.request.url.path.rsplit("/", 1)[-1]
        logger.info(
            "YouTube Music %s returned HTTP %s",
            step if step in {"search", "inspect"} else "lookup",
            exc.response.status_code,
        )
        return None
    except (httpx.HTTPError, ValueError, TimeoutError) as exc:
        logger.info("YouTube Music lookup unavailable (%s)", type(exc).__name__)
        return None
    finally:
        await client.close()
    selection = MusicSelection(hit=hit, inspection=inspection)
    if not verified_credit(item, artist, album, selection):
        return None
    rate = inspection.metadata.audio_kbps
    suffix = f" {rate}kbps" if rate else ""
    return (
        {
            "title": f"{hit.artist} - {hit.title} [YouTube AAC{suffix}]",
            "quality": "lossy-aac",
            "link_type": "youtube",
            "link": hit.source_id,
        },
        MatchResult(
            is_match=True,
            score=1.0,
            match_type="recording",
            details={"youtube": selection.model_dump()},
        ),
    )
