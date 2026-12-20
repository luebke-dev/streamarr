"""Plan before touching the filesystem. Use the existing library plugins for probing and placement."""

import asyncio
import os
import re
import shutil
import uuid
from collections import defaultdict
from pathlib import Path

from sqlalchemy import select

from streamarr.modules.acquisition.models.media_watch import ArchivedFile
from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
)
from streamarr.modules.media.services.media_hierarchy import season_number, show_parents
from streamarr.shared.extra_data import load_extra_data


def numbered(name, season, episodes, options):
    parsed = ReleaseParser.parse_show_release(name)
    if parsed.episode is not None:
        end = parsed.episode_end or parsed.episode
        if end < parsed.episode or end - parsed.episode > 100:
            return []
        result = []
        for n in range(parsed.episode, end + 1):
            s, e = options.get("mapping", {}).get(
                f"{parsed.season}x{n}", [parsed.season, n]
            )
            if s == season:
                result.append(e)
        return result
    if options.get("series_type") == "daily":
        m = re.search(r"(?<!\d)(20\d\d|19\d\d)[. _-](\d\d)[. _-](\d\d)(?!\d)", name)
        if m:
            return [
                e.sequence_number
                for e in episodes
                if e.release_date
                and e.release_date.date().isoformat() == "-".join(m.groups())
            ]
    if options.get("series_type") == "anime":
        m = re.search(r"(?:^| - |\s#)(\d{1,4})(?=[ ._\[]|$)", name)
        if m:
            number = int(m[1])
            return [
                e.sequence_number
                for e in episodes
                if (e.extra_data or {}).get(
                    "absolute_number", options.get("offset", 0) + e.sequence_number
                )
                == number
            ]
    return []


async def episode_plan(db, target, files, service):
    season, show = await show_parents(db, target)
    if not season or not show:
        return None
    number = season_number(season)
    opts = load_extra_data(show).get("monitoring", {})
    episodes = (
        await db.scalars(select(MediaItem).filter_by(parent_guid=season.guid))
    ).all()
    index = {e.sequence_number: e for e in episodes}
    matches = defaultdict(list)
    recognized = False
    for path in files:
        parsed = ReleaseParser.parse_show_release(path.name)
        numbers = numbered(path.name, number, episodes, opts)
        recognized |= bool(numbers) or parsed.episode is not None
        if not numbers:
            continue
        # Compare titles separately from numbering (scene numbers may be remapped).
        if parsed.title and service._detect_content_mismatch(
            show.title, parsed.title, "MOVIES"
        ):
            continue
        for n in numbers:
            if n in index:
                matches[n].append(path)
    if not recognized and len(files) == 1:
        return None
    plan = {index[n]: choices[0] for n, choices in matches.items() if len(choices) == 1}
    if not any(e.guid == target.guid for e in plan):
        return {}
    return plan


async def import_episodes(db, plugin, context, plan):
    target = context["media_item"]
    # Requested episode first. Never overwrite another episode as a side effect.
    completed = []
    errors = []
    paths = {}
    for episode, path in sorted(
        plan.items(), key=lambda pair: pair[0].guid != target.guid
    ):
        existing = await db.scalar(
            select(MediaFile).filter_by(media_item_guid=episode.guid)
        )
        if existing and episode.guid != target.guid:
            continue
        if path in paths:
            src = paths[path]
            alias = MediaFile(
                guid=uuid.uuid4(),
                media_item_guid=episode.guid,
                **{
                    k: getattr(src, k)
                    for k in (
                        "file_path",
                        "file_name",
                        "file_size",
                        "duration",
                        "width",
                        "height",
                        "bitrate",
                        "codec",
                        "quality",
                        "quality_rank",
                        "quality_score",
                        "source_release_guid",
                        "format",
                        "probe_data",
                        "library_guid",
                        "library_root",
                        "imported_at",
                    )
                },
            )
            db.add(alias)
            episode.availability_status = AvailabilityStatus.AVAILABLE
            await db.commit()
        else:
            result = await plugin.handle_completed_download(
                download_context={**context, "media_item": episode}, files=[path], db=db
            )
            if not result.get("success"):
                if episode.guid == target.guid:
                    return result
                errors.append(str(episode.guid))
                continue
            paths[path] = await db.scalar(
                select(MediaFile)
                .filter_by(media_item_guid=episode.guid)
                .order_by(MediaFile.created_at.desc())
            )
        completed.append(str(episode.guid))
    return {
        "success": True,
        "files_imported": len(paths),
        "episodes_imported": completed,
        "failed_episodes": errors,
    }


def place(src: Path, dest: Path, link: bool) -> Path:
    """Never overwrite the existing version, even when both names are identical."""
    if dest.exists():
        dest = dest.with_name(f"{dest.stem}.{uuid.uuid4().hex[:12]}{dest.suffix}")
    if link:
        try:
            os.link(src, dest)
            return dest
        except FileExistsError:
            raise
        except OSError:
            pass  # cross-filesystem or mount without hardlinks
    tmp = dest.with_name(f".{uuid.uuid4().hex}.part")
    try:
        shutil.copy2(src, tmp)
        if dest.exists():
            raise FileExistsError(dest)
        os.replace(tmp, dest)
        return dest
    finally:
        tmp.unlink(missing_ok=True)


def _regular_file(path: Path) -> bool:
    return not path.is_symlink() and path.is_file()


def _restore_available(path: Path, stored: Path) -> bool:
    return (
        stored.parent == path.parent
        and not path.exists()
        and not path.is_symlink()
        and _regular_file(stored)
    )


async def archive(db, old):
    path = Path(old.file_path)
    if await db.scalar(
        select(MediaFile.guid).where(
            MediaFile.file_path == str(path), MediaFile.guid != old.guid
        )
    ):
        # Other episodes still need the same physical file.
        return False
    if not await asyncio.to_thread(_regular_file, path):
        return False
    stored = path.with_name(f".streamarr-{uuid.uuid4().hex}.trash")
    data = {
        k: getattr(old, k)
        for k in (
            "file_size",
            "duration",
            "width",
            "height",
            "codec",
            "bitrate",
            "probe_data",
            "quality",
            "format",
            "quality_rank",
            "quality_score",
            "library_root",
            "chromaprint_raw",
        )
    }
    data["source_release_guid"] = (
        str(old.source_release_guid) if old.source_release_guid else None
    )
    data["library_guid"] = str(old.library_guid) if old.library_guid else None
    db.add(
        ArchivedFile(
            media_item_guid=old.media_item_guid,
            original=str(path),
            stored=str(stored),
            metadata_snapshot=data,
        )
    )
    from streamarr.modules.acquisition.services.acquisition import record

    record(db, old.media_item_guid, "upgrade", f"Upgrade · {path.name}")
    await db.delete(old)
    await db.flush()
    await asyncio.to_thread(path.rename, stored)
    try:
        await db.commit()
    except Exception:
        await asyncio.to_thread(stored.rename, path)
        raise
    return True


async def restore(db, record):
    path = Path(record.original)
    stored = Path(record.stored)
    if not await asyncio.to_thread(_restore_available, path, stored):
        raise ValueError("Restore path unavailable")
    data = dict(record.metadata_snapshot)
    if data.get("source_release_guid"):
        from streamarr.modules.media.models.media import MediaRelease

        release = await db.get(MediaRelease, uuid.UUID(data["source_release_guid"]))
        data["source_release_guid"] = release.guid if release else None
    if data["library_guid"]:
        data["library_guid"] = uuid.UUID(data["library_guid"])
    db.add(
        MediaFile(
            guid=uuid.uuid4(),
            media_item_guid=record.media_item_guid,
            file_name=path.name,
            file_path=str(path),
            **data,
        )
    )
    item = await db.get(MediaItem, record.media_item_guid)
    item.availability_status = AvailabilityStatus.AVAILABLE
    from streamarr.modules.acquisition.services.acquisition import record as log

    log(db, record.media_item_guid, "restore", f"Restore · {path.name}")
    await db.delete(record)
    await db.flush()
    await asyncio.to_thread(stored.rename, path)
    try:
        await db.commit()
    except Exception:
        await asyncio.to_thread(path.rename, stored)
        raise
