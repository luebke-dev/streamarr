"""Combine current player reports, encoder sessions and connected game streams."""

import json
import logging
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, load_only

from streamarr.infrastructure.messaging.websocket import get_websocket_manager
from streamarr.modules.admin.models.activity_log import ActivityLog
from streamarr.modules.devices.models.device import Device
from streamarr.modules.media.models.media import MediaFile, MediaItem
from streamarr.modules.media.services.media_hierarchy import (
    EPISODE,
    hierarchy_labels,
    is_show_tree,
    show_level,
)
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)


def playback_ref(client_session_id: str) -> str:
    # Direct players may use their private play token as the client session ID.
    return sha256(client_session_id.encode()).hexdigest()


def direct_id(device: Device) -> str:
    ref = (device.device_info or {}).get("playback_ref", "")
    return str(
        uuid5(device.guid, f"{device.user_id}/{device.current_media_guid}/{ref}")
    )


async def current_players(db: AsyncSession) -> list[tuple[Device, str]]:
    online = {
        (str(row["user_id"]), row["device_id"])
        for row in get_websocket_manager().get_active_device_sessions()
    }
    if not online:
        return []
    result = await db.execute(
        select(Device, User.preferred_username, User.first_name, User.last_name)
        .join(User, User.guid == Device.user_id)
        .where(
            Device.is_active.is_(True),
            # Player heartbeats normally arrive every five seconds.
            (
                Device.playback_updated_at.is_(None)
                | (
                    Device.playback_updated_at
                    >= datetime.now(UTC) - timedelta(minutes=2)
                )
            ),
            Device.current_media_guid.is_not(None),
            Device.device_id.in_({key for _, key in online}),
        )
        .order_by(Device.playback_updated_at.desc())
    )
    return [
        (
            device,
            login or f"{first} {last}".strip(),
        )
        for device, login, first, last in result
        if (str(device.user_id), device.device_id) in online
        and (device.current_media_type or "").lower() not in {"game", "games"}
    ]


def active_encoder(row) -> bool:
    return (
        row.is_active
        and row.status in (None, "active", "running")
        and (
            row.runtime_type not in ("docker", "coordinator")
            or row.container_status in (None, "unknown", "running")
        )
    )


def media_playbacks(players, encoders):
    """Match one encoder to at most one player. Never expose a device session."""
    rows = []
    remaining = list(players)
    for encoder in encoders:
        if not active_encoder(encoder):
            continue
        candidates = [
            pair
            for pair in remaining
            if str(pair[0].user_id) == encoder.user_guid
            and str(pair[0].current_media_guid) == encoder.content_id
        ]
        ref = playback_ref(encoder.session_id)
        match = next(
            (
                p
                for p in candidates
                if (p[0].device_info or {}).get("playback_ref") == ref
            ),
            None,
        )
        if not match:
            # Older clients omit the client session ID.
            match = next(
                (
                    p
                    for p in candidates
                    if not (p[0].device_info or {}).get("playback_ref")
                ),
                None,
            )
        if match:
            remaining.remove(match)
            if not match[0].is_playing:
                continue
        row = encoder.model_dump()
        row["kind"] = "transcode"
        row["is_transcoding"] = not (
            encoder.video_codec == "copy" and encoder.audio_codec == "copy"
        )
        if match:
            if (match[0].device_info or {}).get("playback_ref") == ref:
                row["player_id"] = direct_id(match[0])
            row["position"] = match[0].current_playback_position
            row["duration"] = match[0].current_playback_duration
        rows.append(row)
    for device, name in remaining:
        if not device.is_playing:
            continue
        rows.append(
            {
                "kind": "direct",
                "session_id": direct_id(device),
                "player_id": direct_id(device),
                "user_guid": str(device.user_id),
                "user_name": name,
                "content_title": device.current_media_title,
                "content_id": str(device.current_media_guid),
                "content_type": device.current_media_type,
                "position": device.current_playback_position,
                "duration": device.current_playback_duration,
            }
        )
    return rows


def add_companions(rows, games):
    """Only merge an exact encoder match. Two devices may play the same episode."""
    encoders = {
        (row["user_guid"], row["content_id"], playback_ref(row["session_id"])): row
        for row in rows
        if row["kind"] == "transcode" and not row.get("player_id")
    }
    for game in games:
        media = game.get("companion")
        if not media or not game.get("devices"):
            continue
        owner, guid = game["user_id"], media["guid"]
        row = encoders.pop((owner, guid, media.get("encoder_ref")), None)
        if row is None:
            row = {}
            rows.append(row)
        playback_id = media.get("playback_id")
        row.update(
            kind="pip",
            session_id=f"{game['session_id']}:{playback_id or guid}",
            can_stop=bool(playback_id),
            game_session_id=game["session_id"],
            game_title=game.get("title"),
            user_guid=owner,
            user_name=game.get("user_name"),
            content_id=guid,
            content_type=media["kind"],
            position=media.get("position"),
            duration=media.get("duration"),
        )


async def playback_changed():
    """Only invalidate the admin view. No identifying data on the event bus."""
    try:
        await get_websocket_manager().broadcast_to_resource(
            "admin", "playbacks", "admin_playbacks_changed", {}
        )
    except Exception:
        logger.warning("Playback notification deferred to reconciliation")


def history_entry(owner, title, reason, seconds):
    return ActivityLog(
        event_type="playback.ended",
        entity_type="playback",
        actor_guid=UUID(str(owner)) if owner else None,
        severity="error" if reason == "encoder_failed" else "info",
        message=(title or "?")[:500],
        extra_data=json.dumps(
            {"reason": reason, "duration_seconds": max(0, int(seconds))}
        ),
    )


def track_player(db, device, media, playing, now, reason="stopped", *, source=None):
    """Keep elapsed playing time across pauses, independent of seeks."""
    info = dict(device.device_info or {})
    clock = info.get("playback_clock") or {}
    if (
        not isinstance(clock, dict)
        or type(clock.get("seconds", 0)) not in (int, float)
        or type(clock.get("since")) not in (int, float, type(None))
        or clock.get("media") != str(device.current_media_guid)
    ):
        clock = {}
    at = now.timestamp()
    started = clock.get("since")
    elapsed = clock.get("seconds", 0)
    changed = str(media) != clock.get("media")
    if started and (changed or not playing):
        elapsed += max(0, at - started)
        started = None
    if changed:
        if clock.get("media"):
            db.add(
                history_entry(
                    device.user_id,
                    device.current_media_title,
                    "switched" if media else reason,
                    elapsed,
                )
            )
        elapsed = 0
        if media != device.current_media_guid:
            info.pop("playback_ref", None)
    if media:
        info["playback_clock"] = {
            "media": str(media),
            "since": (started or at) if playing else None,
            "seconds": elapsed,
        }
        # A progress report from the HTTP player must preserve the socket
        # that owns this item. Never carry it across a stop or item change.
        owner = source or (clock.get("source") if not changed else None)
        if owner:
            info["playback_clock"]["source"] = owner
    else:
        info.pop("playback_clock", None)
        info.pop("playback_ref", None)
    if info != (device.device_info or {}):
        device.device_info = info


def report_player(
    db,
    device,
    media,
    playing,
    now,
    *,
    media_type,
    title,
    position,
    duration,
    source=None,
    reason="stopped",
):
    """Keep HTTP progress and WebSocket heartbeats on the same live device state."""
    changed = device.is_playing != playing or device.current_media_guid != media
    track_player(db, device, media, playing, now, reason, source=source)
    device.is_playing = playing
    device.current_media_guid = media
    device.current_media_type = media_type if media else None
    device.current_media_title = title if media else None
    device.current_playback_position = position if media else 0
    device.current_playback_duration = duration if media else 0
    device.playback_updated_at = device.last_activity = device.updated_at = now
    return changed


def _episode_title(item: MediaItem) -> str | None:
    if not is_show_tree(item.media_type) or show_level(item, item.parent) != EPISODE:
        return None
    labels = hierarchy_labels(
        item, item.parent, item.parent.parent if item.parent else None
    )
    if not (show := labels["show_title"]):
        return None
    season, episode = labels["season_number"], labels["episode_number"]
    if season is None or episode is None:
        return f"{show} · {item.title}"
    return f"{show} · S{season:02d}E{episode:02d} · {item.title}"


def _content_ids(rows):
    ids = set()
    for row in rows:
        try:
            ids.add(UUID(str(row["content_id"])))
        except (ValueError, KeyError):
            continue
    return ids


async def media_details(db, rows):
    ids = _content_ids(rows)
    if not ids:
        return
    fields = (
        MediaItem.title,
        MediaItem.media_type,
        MediaItem.parent_guid,
        MediaItem.sequence_number,
    )
    files = {}
    titles = {}
    pip_ids = {row["content_id"] for row in rows if row.get("kind") == "pip"}
    for file in await db.execute(
        select(
            MediaItem,
            MediaFile.guid.label("file_guid"),
            MediaFile.codec,
            MediaFile.bitrate,
            MediaFile.width,
            MediaFile.height,
        )
        .outerjoin(MediaFile, MediaFile.media_item_guid == MediaItem.guid)
        .where(MediaItem.guid.in_(ids))
        .options(
            load_only(*fields),
            joinedload(MediaItem.parent)
            .load_only(*fields)
            .joinedload(MediaItem.parent)
            .load_only(MediaItem.title),
        )
    ):
        item = file.MediaItem
        key = str(item.guid)
        if file.file_guid is not None:
            files.setdefault(key, []).append(file)
        if key not in titles:
            titles[key] = _episode_title(item) or (
                item.title if key in pip_ids else None
            )
    for row in rows:
        key = row.get("content_id")
        if title := titles.get(key):
            row["content_title"] = title
        candidates = files.get(key, [])
        if len(candidates) == 1:
            file = candidates[0]
            row["source_codec"] = file.codec
            row["source_bitrate"] = file.bitrate
            if file.width and file.height:
                row["source_resolution"] = f"{file.width}×{file.height}"
