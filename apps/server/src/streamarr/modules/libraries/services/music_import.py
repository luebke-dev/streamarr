"""Match a completed audio download before changing any catalog associations."""

from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from streamarr.modules.acquisition.services.upgrade_interfaces import (
    link_media_file_to_release,
)
from streamarr.modules.libraries.services.library_paths import (
    place,
    safe_library_child_path,
)
from streamarr.modules.libraries.services.music_collection import (
    MusicCollection,
    children_changed,
)
from streamarr.modules.libraries.types.base import get_import_mode
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.services.probing import MediaFileService
from streamarr.modules.music.services.tracks import (
    AUDIO_EXTENSIONS,
    disc_number,
    music_key,
    probe_track,
    tagged_track,
    track_from_path,
)
from streamarr.modules.playback.services.source_selection import registered_files
from streamarr.shared.extra_data import load_extra_data

logger = logging.getLogger(__name__)


def _file_info(path: Path, probe: dict, artist: str, album: str) -> dict:
    fallback = track_from_path(path, path.parent.parent)
    fallback.update(album=album, artist=artist)
    return tagged_track(fallback, probe)


def _track_for(info: dict, candidates: list[MediaItem]):
    if len(candidates) == 1:
        return candidates[0]
    matches = [
        item
        for item in candidates
        if disc_number(item) == info["disc_number"]
        and (not info["track"] or item.sequence_number == info["track"])
    ]
    return matches[0] if len(matches) == 1 else None


async def _parent(db, item):
    if item is not None and item.parent_guid:
        return await db.get(MediaItem, item.parent_guid)
    return None


async def _plan_import(
    paths, owners, candidates, album_name, artist_name, *, collection, allow_new
):
    """Probe the whole pack before creating or moving any catalog items."""
    plan = []
    for path in paths:
        if path.is_symlink() or not path.is_file():
            continue
        probe = await probe_track(path)
        if not probe:
            continue
        info = _file_info(path, probe, artist_name, album_name)
        if album_name and music_key(info["album"]) != music_key(album_name):
            continue
        key = music_key(info["title"])
        if not key:
            continue
        exact = candidates.get(key)
        match = _track_for(info, exact) if exact else collection.credit_variant(info)
        # A partial pack must not create unknown tracks just because the release
        # title matched an album. Only populate an empty, explicitly chosen album.
        if not match and not allow_new:
            continue
        expected = {music_key(artist_name)}
        if match:
            expected.add(
                music_key(
                    load_extra_data(match).get("artist") or match.description or ""
                )
            )
        if artist_name and music_key(info["album_artist"]) not in expected:
            continue
        if any(
            not match or row.media_item_guid != match.guid
            for row in owners.get(path, [])
        ):
            continue
        plan.append((path, match, info, probe))
    return plan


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
    collection = MusicCollection(db)
    if album:
        await collection.select_album(album)
        collection.artist = artist
    candidates = defaultdict(list)
    for song in collection.songs.values() if album else [item]:
        candidates[music_key(song.title)].append(song)

    paths = dict.fromkeys(
        path for path in files if path.suffix.casefold() in AUDIO_EXTENSIONS
    )
    owners = await registered_files(db, paths)
    plan = await _plan_import(
        paths,
        owners,
        candidates,
        album_name,
        artist_name,
        collection=collection,
        allow_new=not single and not candidates,
    )
    if not plan or (
        single and not any(song and song.guid == item.guid for _, song, _, _ in plan)
    ):
        return {
            "success": False,
            "error": "No unambiguous audio match for the requested title",
        }

    rows, imported = [], {}
    for path, song, info, probe in plan:
        if song is None:
            song = await collection.resolve_track(info)
        else:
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
