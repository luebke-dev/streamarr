"""Match a completed audio download before changing any catalog associations."""

from __future__ import annotations

import asyncio
import logging
import re
import stat
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from streamarr.modules.acquisition.services.quality_profile import QualityProfileService
from streamarr.modules.acquisition.services.upgrade_interfaces import (
    is_upgrade_wanted,
    link_media_file_to_release,
)
from streamarr.modules.computing.services.media_probe import (
    InspectionUnavailable,
    verified_audio,
)
from streamarr.modules.downloads.album_scope import is_album_offer, record_album_result
from streamarr.modules.downloads.services.download_status import AUDIO_MATCH_REVIEW
from streamarr.modules.libraries.services.library_paths import (
    place,
    safe_library_child_path,
)
from streamarr.modules.libraries.services.music_collection import (
    MusicCollection,
    children_changed,
)
from streamarr.modules.libraries.types import get_plugin_instance
from streamarr.modules.libraries.types.base import get_import_mode
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.services.probing import MediaFileService
from streamarr.modules.music.services.album_evidence import complete_album
from streamarr.modules.music.services.matching import TrackEvidence
from streamarr.modules.music.services.tracks import (
    AUDIO_EXTENSIONS,
    disc_number,
    music_key,
    probe_track,
    song_title_key,
    tagged_track,
    track_from_path,
)
from streamarr.modules.playback.services.source_selection import (
    available_local_items,
    registered_files,
)
from streamarr.shared.extra_data import load_extra_data

logger = logging.getLogger(__name__)


def _file_info(path: Path, probe: dict, artist: str, album: str) -> dict:
    fallback = track_from_path(path, path.parent.parent)
    fallback.update(album=album, artist=artist)
    return tagged_track(fallback, probe)


async def _parent(db, item):
    if item is not None and item.parent_guid:
        return await db.get(MediaItem, item.parent_guid)
    return None


def _identity(path: Path):
    try:
        info = path.stat(follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


async def _verify_pack(files, album, album_name, artist_name, manual):
    """Check all audio before taking any catalog locks or writing artwork."""
    verified = {}
    for path in dict.fromkeys(files):
        if path.suffix.casefold() not in AUDIO_EXTENSIONS or not (
            stamp := _identity(path)
        ):
            continue
        probe = await probe_track(path, required=True)
        if not probe or probe.get("video_streams") or len(probe["audio_streams"]) != 1:
            continue
        info = _file_info(path, probe, artist_name, album_name)
        evidence = TrackEvidence.from_probe(probe, info)
        if not evidence or not evidence.belongs_to(album, artist_name, manual=manual):
            continue
        if album_name and music_key(info["album"]) != music_key(album_name):
            continue
        if await verified_audio(str(path), info.get("duration_ms", 0)):
            verified[path] = (stamp, evidence, probe)
    return verified


def _plan_import(
    verified, owners, candidates, artist_name, *, allow_new, manual, corroborated=None
):
    """Resolve only unique matches against the current edition."""
    confirmed = (
        {song.guid: song for group in candidates.values() for song in group}
        if corroborated
        else {}
    )
    plan = []
    for path, (stamp, evidence, probe) in verified.items():
        info = evidence.info
        key = song_title_key(info["title"])
        if not key or stamp != _identity(path):
            continue
        matched = confirmed.get(corroborated.get(path)) if corroborated else None
        if matched is not None:
            # Complete album evidence has already verified the unique disc and
            # track. Keep the canonical credit when a tag abbreviates a guest.
            matches = [matched]
            if credit := load_extra_data(matched).get("artist"):
                info = {**info, "artist": credit}
        else:
            matches = [
                song
                for song in candidates.get(key, ())
                if evidence.matches(song, artist_name, manual=manual)
            ]
        # Matching the requested album is not proof of any unlisted title.
        if len(matches) != 1 and not (allow_new and not matches):
            continue
        match = matches[0] if matches else None
        if (
            match is None
            and artist_name
            and music_key(info["album_artist"]) != music_key(artist_name)
        ):
            continue
        if any(
            not match or row.media_item_guid != match.guid
            for row in owners.get(path, [])
        ):
            continue
        plan.append((path, match, info, probe))
    if manual:
        return plan

    # Tied candidates need review. Never depend on file ordering.
    def identity(entry):
        _, song, info, _ = entry
        return (
            song.guid
            if song
            else (info["disc_number"], info.get("track"), music_key(info["title"]))
        )

    counts = Counter(map(identity, plan))
    return [entry for entry in plan if counts[identity(entry)] == 1]


async def _upgrade(db, context, song, probe, path):
    """Only the existing, explicitly queued upgrade can supersede an on-disk song."""
    download, release = context.get("download"), context.get("release")
    if (
        not download
        or not download.is_upgrade
        or not download.replaces_media_file_guid
        or not release
        or song.guid != context["media_item"].guid
    ):
        return False
    current = await db.get(MediaFile, download.replaces_media_file_guid)
    if (
        not current
        or current.media_item_guid != song.guid
        or current.file_path == str(path)
    ):
        return False
    if not await is_upgrade_wanted(db, song, release, current_file=current):
        return False
    verified = MediaFile()
    MediaFileService.apply_probe_data(verified, probe)
    verified.format = verified.codec or path.suffix.lstrip(".").lower()
    quality = QualityProfileService(db)
    advertised = await quality.parse_release_quality(release, song.media_type)
    measured = quality.parse_file_quality(verified, song.media_type)
    return measured.id != "unknown" and measured.rank >= advertised.rank


async def _new_files(db, context, plan):
    if not plan or context.get("manual"):
        return plan, []
    have = await available_local_items(db, (s.guid for _, s, _, _ in plan if s))
    accepted, kept = [], []
    for entry in plan:
        path, song, _, probe = entry
        if (
            song
            and song.guid in have
            and not await _upgrade(db, context, song, probe, path)
        ):
            kept.append(str(song.guid))
        else:
            accepted.append(entry)
    return accepted, kept


async def import_tracks(db, plugin, context, files):
    item = context["media_item"]
    single = item.media_type == MediaType.SONGS
    album = await _parent(db, item) if single else item
    artist = await _parent(db, album)
    album_name = album.title if album else load_extra_data(item).get("album", "")
    artist_name = (
        artist.title
        if artist
        else load_extra_data(item).get("album_artist") or item.description or ""
    )
    manual = context.get("manual", False)
    try:
        verified = await _verify_pack(files, album, album_name, artist_name, manual)
    except InspectionUnavailable:
        return {"success": False, "error": "Coordinator inspection unavailable"}
    if verified:
        # A concurrent pack can populate even an empty album while FFmpeg
        # is running. Serialize the file and title lookups with registration.
        await db.scalar(
            select(MediaItem.guid)
            .where(MediaItem.guid == (album or item).guid)
            .with_for_update()
        )

    collection = MusicCollection(db)
    candidates = defaultdict(list)
    for song in await collection.media.get_children(album.guid) if album else [item]:
        if song.media_type == MediaType.SONGS:
            candidates[song_title_key(song.title)].append(song)

    owners = await registered_files(db, verified)
    corroborated = None
    release = context.get("release")
    songs = [s for group in candidates.values() for s in group]
    pack = not manual and album and songs and is_album_offer(release)
    if pack and len(verified) == sum(
        p.suffix.casefold() in AUDIO_EXTENSIONS for p in files
    ):
        corroborated = await complete_album(db, verified, songs, artist_name)
    plan = _plan_import(
        verified,
        owners,
        candidates,
        artist_name,
        allow_new=not single and not candidates,
        manual=manual,
        corroborated=corroborated,
    )
    if not plan or (
        single and not any(song and song.guid == item.guid for _, song, _, _ in plan)
    ):
        return {
            "success": False,
            "error": AUDIO_MATCH_REVIEW,
            "review_required": True,
        }

    if pack:
        record_album_result(
            release, songs, {song.guid for _, song, _, _ in plan if song}
        )
    return await _store_tracks(
        db, plugin, context, collection, album, artist, owners, plan
    )


async def register_provider_track(
    db, item, album, path, probe, credit, download, release
):
    """Use a verified single-source credit when an MP4 track has no tags.

    This cannot create a song. The source metadata must already agree with
    this exact catalog item. Embedded tags can reject but never redirect it.
    """
    artist = await _parent(db, album)
    artist_name = artist.title if artist else credit["artist"]
    info = tagged_track({**credit, "album_artist": artist_name}, probe)
    evidence = TrackEvidence.from_probe(probe, info)
    if (
        not evidence
        or not evidence.belongs_to(album, artist_name, manual=True)
        or song_title_key(info["title"]) != song_title_key(item.title)
        or not evidence.matches(item, artist_name, manual=True)
    ):
        return None
    await db.scalar(
        select(MediaItem.guid)
        .where(MediaItem.guid == (album or item).guid)
        .with_for_update()
    )
    owners = await registered_files(db, [path])
    if any(row.media_item_guid != item.guid for row in owners.get(path, ())):
        return None
    plugin = get_plugin_instance("MUSIC")
    if plugin is None:
        raise RuntimeError("Music library plugin unavailable")
    return await _store_tracks(
        db,
        plugin,
        {
            "provider_track": True,
            "media_item": item,
            "download": download,
            "release": release,
        },
        MusicCollection(db),
        album,
        artist,
        owners,
        [(path, item, info, probe)],
    )


async def _store_tracks(db, plugin, context, collection, album, artist, owners, plan):
    plan, kept = await _new_files(db, context, plan)
    if not plan:
        return {
            "success": True,
            "files_imported": 0,
            "tracks_imported": [],
            "tracks_kept": kept,
        }
    if album:
        await collection.select_album(album)
        collection.artist = artist
    rows, imported = [], {}
    for path, song, info, probe in plan:
        if song is None:
            song = await collection.resolve_track(info)
        elif not context.get("provider_track"):
            info["disc_number"] = disc_number(song)
            collection.merge_tags(song, info)
        await collection.apply_cover(song, path, index=probe.get("cover_stream"))
        if owners.get(path):
            row = owners[path][0]
        else:
            row = MediaFile(
                media_item_guid=song.guid, file_path=str(path), file_name=path.name
            )
            db.add(row)
        row.format = path.suffix.lstrip(".").lower()
        MediaFileService.apply_probe_data(row, probe)
        if context.get("release") is not None:
            await link_media_file_to_release(
                db, row, context["release"], song.media_type
            )
        song.availability_status = AvailabilityStatus.AVAILABLE
        imported[song.guid] = song
        rows.append(row)

    await db.commit()
    if not context.get("manual"):
        for row in rows:
            await plugin.finalize_import_location(row, db)
    if album:
        await children_changed(album.guid)
    return {
        "success": True,
        "files_imported": len(rows),
        "tracks_kept": kept,
        "tracks_imported": [str(guid) for guid in imported],
    }


def _part(text):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text or "").strip(". ")[:120] or "_"


def _place_track(root, artist, album, song, src, link):
    if src.is_symlink() or not src.is_file():
        raise ValueError("Source unavailable")
    if src.resolve().is_relative_to(root.resolve()):
        return src
    prefix = f"{disc_number(song)}-" if disc_number(song) > 1 else ""
    if song.sequence_number:
        prefix += f"{song.sequence_number:02d} - "
    filename = f"{prefix}{_part(song.title)}{src.suffix}"
    dest = safe_library_child_path(root, _part(artist), _part(album), filename)
    if dest is None:
        raise ValueError("Refused to write outside the library")
    dest.parent.mkdir(parents=True, exist_ok=True)
    return place(src, dest, link)


async def promote_track(db, plugin, media_file):
    from streamarr.modules.libraries.services.library import LibraryService

    song = await db.get(MediaItem, media_file.media_item_guid)
    if not song or song.media_type != MediaType.SONGS:
        return {"success": False, "error": "Missing song"}
    album = await _parent(db, song)
    artist = await _parent(db, album)
    library = await LibraryService(db).get_library_by_type(plugin.get_library_type())
    root = Path(
        library.path if library and library.path else await plugin.get_default_path()
    )
    src = Path(media_file.file_path)
    try:
        dest = await asyncio.to_thread(
            _place_track,
            root,
            artist.title if artist else song.description or "Unknown Artist",
            album.title if album else "Unknown Album",
            song,
            src,
            await get_import_mode(db) == "hardlink",
        )
    except (ValueError, OSError) as exc:
        logger.warning(
            "Keeping original music file after placement failed (%s)",
            type(exc).__name__,
        )
        return {"success": False, "error": "Cannot place track in the library"}
    if src == dest:
        return {"success": True, "already_in_library": True}
    media_file.file_path = str(dest)
    media_file.file_name = dest.name
    media_file.imported_at = datetime.now(UTC)
    media_file.library_root = str(root)
    if library:
        media_file.library_guid = library.guid
    await db.commit()
    return {"success": True, "file_path": str(dest)}
