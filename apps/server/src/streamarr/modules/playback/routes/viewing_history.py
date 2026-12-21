"""
Viewing History API Endpoints

Provides endpoints for tracking and managing user viewing progress across media items.
"""

import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from streamarr.api.dependencies import CurrentUser, DatabaseSession, UserPermissionsDep
from streamarr.modules.admin.services.admin_playbacks import (
    playback_changed,
    playback_ref,
    report_player,
)
from streamarr.modules.devices.models.device import Device
from streamarr.modules.gaming.services.game_push import media_changed
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.schemas.media import MediaItemRead
from streamarr.modules.media.schemas.person import MediaItemBrief
from streamarr.modules.media.services.media_access import get_visible_media_item
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.playback.schemas.viewing_history import (
    ContinueWatchingItem,
    PaginatedViewingHistoryResponse,
    RecentlyWatchedItem,
    UserViewingStats,
    ViewingHistoryCreate,
    ViewingHistoryRead,
    ViewingHistoryWithContent,
)
from streamarr.modules.playback.services.viewing_history import (
    Continuation,
    ViewingHistoryService,
    _extract_episode_hierarchy,
)

logger = logging.getLogger(__name__)

router = APIRouter()


class NextUpItem(BaseModel):
    show_guid: uuid.UUID
    show_title: str
    season_number: int | None = None
    episode_number: int | None = None
    action: str
    progress_seconds: int = 0
    episode: MediaItemRead


class PlaystateReport(BaseModel):
    content_guid: uuid.UUID
    progress_seconds: int = 0
    duration_seconds: int | None = None
    progress_percentage: float | None = None
    is_playing: bool = False
    client_session_id: str | None = None
    event_name: Literal[
        "start",
        "progress",
        "pause",
        "resume",
        "stop",
        "finish",
        "seek",
    ] = "progress"
    device_guid: uuid.UUID | None = None
    media_type: str | None = None
    media_title: str | None = None
    playlist_guid: uuid.UUID | None = None
    playlist_index: int | None = None
    extra_data: str | None = None


class ItemPlaystateReport(BaseModel):
    """Playback event payload for item-scoped viewing-history commands."""

    position_ticks: int | None = None
    position_seconds: int | None = None
    duration_ticks: int | None = None
    duration_seconds: int | None = None
    progress_percentage: float | None = None
    play_session_id: str | None = None
    client_session_id: str | None = None
    device_guid: uuid.UUID | None = None
    device_id: str | None = None
    is_paused: bool = False
    media_type: str | None = None
    media_title: str | None = None
    media_source_id: str | None = None
    audio_stream_index: int | None = None
    subtitle_stream_index: int | None = None
    playlist_guid: uuid.UUID | None = None
    playlist_index: int | None = None
    extra_data: dict | str | None = None


class PlaystateReportResponse(BaseModel):
    history: ViewingHistoryRead
    device_guid: uuid.UUID | None = None
    client_session_id: str | None = None
    is_playing: bool
    event_name: str = "progress"
    is_paused: bool = False


class PlaystateSessionRead(BaseModel):
    session_id: str
    user_guid: uuid.UUID
    content_guid: uuid.UUID
    media_title: str | None = None
    media_type: str | None = None
    playlist_guid: uuid.UUID | None = None
    playlist_index: int | None = None
    device_guid: uuid.UUID | None = None
    progress_seconds: int = 0
    duration_seconds: int | None = None
    progress_percentage: float | None = None
    is_playing: bool = False
    is_paused: bool = False
    event_name: str
    reported_at: datetime | None = None


class PlaystateSessionsResponse(BaseModel):
    items: list[PlaystateSessionRead]
    total: int


def _load_extra_data(raw_extra_data: str | None) -> dict:
    if not raw_extra_data:
        return {}
    try:
        parsed = json.loads(raw_extra_data)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _ticks_to_seconds(ticks: int | None) -> int | None:
    if ticks is None:
        return None
    return max(0, int(ticks / 10_000_000))


def _item_playstate_extra_data(data: ItemPlaystateReport) -> str | None:
    if isinstance(data.extra_data, dict):
        extra_data = dict(data.extra_data)
    else:
        extra_data = _load_extra_data(data.extra_data)

    extra_data["route_source"] = "item_playstate_route"
    for key, value in {
        "play_session_id": data.play_session_id,
        "device_id": data.device_id,
        "media_source_id": data.media_source_id,
        "audio_stream_index": data.audio_stream_index,
        "subtitle_stream_index": data.subtitle_stream_index,
    }.items():
        if value is not None:
            extra_data[key] = value

    session_id = data.client_session_id or data.play_session_id
    if session_id:
        extra_data["client_session_id"] = session_id

    return json.dumps(extra_data, sort_keys=True) if extra_data else None


async def _resolve_item_playstate_device_guid(
    db: DatabaseSession,
    current_user: CurrentUser,
    data: ItemPlaystateReport,
) -> uuid.UUID | None:
    if data.device_guid:
        return data.device_guid
    if not data.device_id:
        return None

    device = await ViewingHistoryService(db).get_user_device(
        current_user.guid, data.device_id
    )
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    return device.guid


def _item_playstate_report(
    content_guid: uuid.UUID,
    data: ItemPlaystateReport,
    event_name: Literal["start", "progress", "pause", "stop"],
    device_guid: uuid.UUID | None,
) -> PlaystateReport:
    progress_seconds = data.position_seconds
    if progress_seconds is None:
        progress_seconds = _ticks_to_seconds(data.position_ticks) or 0

    duration_seconds = data.duration_seconds
    if duration_seconds is None:
        duration_seconds = _ticks_to_seconds(data.duration_ticks)

    progress_percentage = data.progress_percentage
    if progress_percentage is None and duration_seconds and duration_seconds > 0:
        progress_percentage = min(100.0, (progress_seconds / duration_seconds) * 100)

    normalized_event_name = (
        "pause" if event_name == "progress" and data.is_paused else event_name
    )

    return PlaystateReport(
        content_guid=content_guid,
        progress_seconds=progress_seconds,
        duration_seconds=duration_seconds,
        progress_percentage=progress_percentage,
        is_playing=normalized_event_name not in {"pause", "stop"},
        client_session_id=data.client_session_id or data.play_session_id,
        event_name=normalized_event_name,
        device_guid=device_guid,
        media_type=data.media_type,
        media_title=data.media_title,
        playlist_guid=data.playlist_guid,
        playlist_index=data.playlist_index,
        extra_data=_item_playstate_extra_data(data),
    )


def _playlist_context(extra_data: dict) -> tuple[uuid.UUID | None, int | None]:
    raw_playlist_guid = extra_data.get("playlist_guid") or extra_data.get("playlist_id")
    playlist_guid = None
    if raw_playlist_guid:
        try:
            playlist_guid = uuid.UUID(str(raw_playlist_guid))
        except ValueError:
            playlist_guid = None

    raw_index = extra_data.get("playlist_index")
    playlist_index = None
    if raw_index is not None:
        try:
            playlist_index = int(raw_index)
        except (TypeError, ValueError):
            playlist_index = None
    return playlist_guid, playlist_index


def _merge_playstate_extra_data(
    existing: ViewingHistory | None,
    data: PlaystateReport,
    event_time: datetime,
) -> str:
    extra_data = _load_extra_data(existing.extra_data if existing else None)
    incoming = _load_extra_data(data.extra_data)
    extra_data.update(incoming)
    if data.playlist_guid:
        extra_data["playlist_guid"] = str(data.playlist_guid)
    if data.playlist_index is not None:
        extra_data["playlist_index"] = data.playlist_index
    playstate = extra_data.get("playstate")
    if not isinstance(playstate, dict):
        playstate = {}
    event = {
        "event_name": data.event_name,
        "progress_seconds": data.progress_seconds,
        "duration_seconds": data.duration_seconds,
        "progress_percentage": data.progress_percentage,
        "is_playing": data.is_playing,
        "device_guid": str(data.device_guid) if data.device_guid else None,
        "playlist_guid": str(data.playlist_guid)
        if data.playlist_guid
        else extra_data.get("playlist_guid"),
        "playlist_index": data.playlist_index
        if data.playlist_index is not None
        else extra_data.get("playlist_index"),
        "client_session_id": data.client_session_id
        or incoming.get("client_session_id")
        or extra_data.get("client_session_id"),
        "reported_at": event_time.isoformat(),
    }
    events = playstate.get("events")
    if not isinstance(events, list):
        events = []
    events.append(event)
    playstate["last_event"] = event
    playstate["events"] = events[-20:]
    extra_data["playstate"] = playstate
    return json.dumps(extra_data, sort_keys=True)


def _history_to_read(item, data: ViewingHistoryCreate) -> ViewingHistoryRead:
    """Convert a ViewingHistory model to ViewingHistoryRead schema."""
    playlist_guid, playlist_index = _playlist_context(_load_extra_data(item.extra_data))
    return ViewingHistoryRead(
        guid=item.guid,
        user_guid=item.user_guid,
        content_type=data.content_type,
        movie_guid=data.movie_guid,
        episode_guid=data.episode_guid,
        song_guid=data.song_guid,
        playlist_guid=playlist_guid,
        playlist_index=playlist_index,
        progress_seconds=item.progress_seconds,
        duration_seconds=item.duration_seconds,
        progress_percentage=item.progress_percentage,
        is_completed=item.is_completed,
        created_at=item.created_at,
        updated_at=item.updated_at,
        last_watched_at=item.last_watched_at,
    )


def _media_item_read_shallow(item: MediaItem) -> MediaItemRead:
    return MediaItemRead(
        guid=item.guid,
        title=item.title,
        original_title=item.original_title,
        description=item.description,
        tagline=item.tagline,
        release_date=item.release_date,
        poster_path=item.poster_path,
        backdrop_path=item.backdrop_path,
        content_rating=item.content_rating,
        min_age=item.min_age,
        extra_data=item.extra_data,
        media_type=item.media_type,
        parent_guid=item.parent_guid,
        sequence_number=item.sequence_number,
        availability_status=item.availability_status,
        created_at=item.created_at,
        updated_at=item.updated_at,
        last_searched_at=item.last_searched_at,
        last_metadata_updated_at=item.last_metadata_updated_at,
    )


def _history_to_content(item) -> ViewingHistoryWithContent:
    """Convert a ViewingHistory model to ViewingHistoryWithContent schema."""
    hierarchy = _extract_episode_hierarchy(item.media_item)
    media_item_data = (
        MediaItemRead.model_validate(item.media_item) if item.media_item else None
    )
    extra = _load_extra_data(item.extra_data)
    playlist_guid, playlist_index = _playlist_context(extra)
    is_book = hierarchy["content_type"] == "books"
    cfi = extra.get("cfi") if is_book else None
    marks = extra.get("marks") if is_book else None

    return ViewingHistoryWithContent(
        reading_cfi=cfi if isinstance(cfi, str) else None,
        reading_marks=[
            {"position": mark["position"], "label": mark["label"][:120]}
            for mark in marks[:100]
            if isinstance(mark, dict)
            and isinstance(mark.get("position"), str)
            and len(mark["position"]) <= 4096
            and isinstance(mark.get("label"), str)
        ]
        if isinstance(marks, list)
        else None,
        guid=item.guid,
        user_guid=item.user_guid,
        content_type=hierarchy["content_type"],
        movie_guid=hierarchy["movie_guid"],
        episode_guid=hierarchy["episode_guid"],
        playlist_guid=playlist_guid,
        playlist_index=playlist_index,
        progress_seconds=item.progress_seconds,
        duration_seconds=item.duration_seconds,
        progress_percentage=item.progress_percentage,
        is_completed=item.is_completed,
        created_at=item.created_at,
        updated_at=item.updated_at,
        last_watched_at=item.last_watched_at,
        media_item=media_item_data,
        show_title=hierarchy["show_title"],
        show_guid=hierarchy.get("show_guid"),
        season_number=hierarchy["season_number"],
        episode_number=hierarchy["episode_number"],
    )


def _history_to_continue_watching(item: Continuation) -> ContinueWatchingItem:
    """New episodes never inherit a position, duration or playlist from the previous one."""
    hierarchy = _extract_episode_hierarchy(item.media_item)
    song = item.media_item.media_type == MediaType.SONGS
    context = item.music_context
    history = item.history
    playlist_guid, playlist_index = _playlist_context(
        _load_extra_data(history.extra_data if history else None)
    )

    return ContinueWatchingItem(
        guid=history.guid if history else item.media_item.guid,
        content_type=hierarchy["content_type"],
        movie_guid=None if song else hierarchy["movie_guid"],
        song_guid=item.media_item.guid if song else None,
        music_context=MediaItemBrief.model_validate(context) if context else None,
        episode_guid=hierarchy["episode_guid"],
        playlist_guid=playlist_guid,
        playlist_index=playlist_index,
        progress_seconds=history.progress_seconds if history else 0,
        duration_seconds=history.duration_seconds if history else None,
        progress_percentage=history.progress_percentage if history else 0,
        last_watched_at=item.last_watched_at,
        media_item=MediaItemRead.model_validate(item.media_item),
        show_title=hierarchy["show_title"],
        show_guid=hierarchy.get("show_guid"),
        season_number=hierarchy["season_number"],
        episode_number=hierarchy["episode_number"],
    )


def _history_to_recently_watched(item) -> RecentlyWatchedItem:
    """Convert a ViewingHistory model to RecentlyWatchedItem schema."""
    hierarchy = _extract_episode_hierarchy(item.media_item)
    media_item_data = (
        MediaItemRead.model_validate(item.media_item) if item.media_item else None
    )
    playlist_guid, playlist_index = _playlist_context(_load_extra_data(item.extra_data))

    return RecentlyWatchedItem(
        guid=item.guid,
        content_type=hierarchy["content_type"],
        movie_guid=hierarchy["movie_guid"],
        episode_guid=hierarchy["episode_guid"],
        playlist_guid=playlist_guid,
        playlist_index=playlist_index,
        progress_seconds=item.progress_seconds,
        duration_seconds=item.duration_seconds,
        progress_percentage=item.progress_percentage,
        is_completed=item.is_completed,
        last_watched_at=item.last_watched_at,
        media_item=media_item_data,
        show_title=hierarchy["show_title"],
        show_guid=hierarchy.get("show_guid"),
        season_number=hierarchy["season_number"],
        episode_number=hierarchy["episode_number"],
    )


def _history_to_playstate_session(
    item: ViewingHistory,
) -> PlaystateSessionRead | None:
    extra_data = _load_extra_data(item.extra_data)
    playstate = extra_data.get("playstate")
    if not isinstance(playstate, dict):
        return None
    last_event = playstate.get("last_event")
    if not isinstance(last_event, dict):
        return None

    media_item = item.media_item

    event_name = str(last_event.get("event_name") or "progress")
    raw_device_guid = last_event.get("device_guid")
    device_guid = None
    if raw_device_guid:
        try:
            device_guid = uuid.UUID(str(raw_device_guid))
        except ValueError:
            device_guid = None

    raw_reported_at = last_event.get("reported_at")
    reported_at = None
    if raw_reported_at:
        try:
            reported_at = datetime.fromisoformat(str(raw_reported_at))
        except ValueError:
            reported_at = None

    session_id = (
        last_event.get("client_session_id")
        or extra_data.get("client_session_id")
        or (str(device_guid) if device_guid else None)
        or str(item.guid)
    )
    playlist_guid, playlist_index = _playlist_context(extra_data)
    event_playlist, event_index = _playlist_context(last_event)
    playlist_guid = event_playlist or playlist_guid
    if event_index is not None:
        playlist_index = event_index
    is_playing = bool(last_event.get("is_playing")) and event_name not in {
        "pause",
        "stop",
        "finish",
    }
    return PlaystateSessionRead(
        session_id=str(session_id),
        user_guid=item.user_guid,
        content_guid=item.media_item_guid,
        media_title=media_item.title if media_item else None,
        media_type=media_item.media_type.value if media_item else None,
        playlist_guid=playlist_guid,
        playlist_index=playlist_index,
        device_guid=device_guid,
        progress_seconds=int(
            last_event.get("progress_seconds") or item.progress_seconds or 0
        ),
        duration_seconds=last_event.get("duration_seconds") or item.duration_seconds,
        progress_percentage=last_event.get("progress_percentage")
        if last_event.get("progress_percentage") is not None
        else item.progress_percentage,
        is_playing=is_playing,
        is_paused=event_name == "pause",
        event_name=event_name,
        reported_at=reported_at,
    )


@router.get("", response_model=PaginatedViewingHistoryResponse)
async def list_viewing_history(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    content_type: str | None = Query(None, description="Filter by content type"),
    status: Literal["completed", "in_progress"] | None = None,
    content_guid: uuid.UUID | None = Query(None, description="Filter by content GUID"),
    page: int = Query(1, ge=1, description="Page number"),
    per_page: int = Query(20, ge=1, le=100, description="Items per page"),
):
    """List viewing history for the current user."""
    service = ViewingHistoryService(db)
    result = await service.get_paginated(
        user=current_user,
        permissions=permissions,
        content_guid=content_guid,
        content_type=content_type,
        status=status,
        page=page,
        per_page=per_page,
    )

    return PaginatedViewingHistoryResponse(
        items=[_history_to_content(item) for item in result["items"]],
        total=result["total"],
        page=result["page"],
        per_page=result["per_page"],
        total_pages=result["total_pages"],
    )


async def _save_history(
    db: DatabaseSession,
    user: CurrentUser,
    item_guid: uuid.UUID,
    data: ViewingHistoryCreate | PlaystateReport,
    percentage: float | None,
    extra_data,
) -> ViewingHistory:
    try:
        return await ViewingHistoryService(db).create_or_update(
            user_guid=user.guid,
            media_item_guid=item_guid,
            progress_seconds=data.progress_seconds,
            duration_seconds=data.duration_seconds,
            progress_percentage=percentage,
            extra_data=extra_data,
        )
    except ValueError as exc:
        if str(exc) == "media_item_not_found":
            raise HTTPException(status_code=404, detail="Media item not found") from exc
        raise


@router.post("", response_model=ViewingHistoryRead)
async def create_or_update_viewing_history(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    data: ViewingHistoryCreate,
):
    """Create or update viewing history for a media item."""
    media_item_guid = (
        data.content_guid or data.movie_guid or data.episode_guid or data.song_guid
    )

    if not media_item_guid:
        raise HTTPException(
            status_code=400,
            detail="A content GUID must be provided (content_guid, movie_guid, episode_guid, or song_guid)",
        )

    await get_visible_media_item(db, media_item_guid, current_user, permissions)

    item = await _save_history(
        db,
        current_user,
        media_item_guid,
        data,
        data.progress_percentage,
        data.extra_data,
    )
    return _history_to_read(item, data)


def _matches_stop_event(device: Device, data: PlaystateReport) -> bool:
    """A late unload can save history but must leave a newer tab playing."""
    if device.current_media_guid != data.content_guid:
        return False
    active_ref = (device.device_info or {}).get("playback_ref")
    if not active_ref or not data.client_session_id:
        return True
    return active_ref == playback_ref(data.client_session_id)


async def _update_playstate_device(
    db: DatabaseSession,
    current_user: CurrentUser,
    device: Device,
    data: PlaystateReport,
    media_item: MediaItem,
    *,
    is_playing: bool,
    completed: bool,
) -> uuid.UUID | None:
    # Saving history commits independently. Read the player again under
    # the row lock also used by WebSocket reports.
    await db.refresh(device, with_for_update=True)
    if not device.is_active or device.user_id != current_user.guid:
        return None
    ended = data.event_name in {"stop", "finish"}
    if ended and not _matches_stop_event(device, data):
        return None
    changed = report_player(
        db,
        device,
        None if ended else data.content_guid,
        is_playing,
        datetime.now(UTC),
        media_type=data.media_type or media_item.media_type.value.lower(),
        title=data.media_title or media_item.title,
        position=data.progress_seconds,
        duration=data.duration_seconds or 0,
        reason="finished" if completed else "stopped",
    )
    info = dict(device.device_info or {})
    if data.client_session_id and not ended:
        info["playback_ref"] = playback_ref(data.client_session_id)
    else:
        info.pop("playback_ref", None)
    if info != (device.device_info or {}):
        device.device_info = info
    updated_device_guid = device.guid
    await db.commit()
    if changed:
        await playback_changed()
        if ended:
            await media_changed(str(current_user.guid), device.device_id)
    return updated_device_guid


async def _record_playstate(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    data: PlaystateReport,
) -> PlaystateReportResponse:
    media_item = await get_visible_media_item(
        db, data.content_guid, current_user, permissions
    )

    device = None
    if data.device_guid:
        device = await db.get(Device, data.device_guid)
        if not device or device.user_id != current_user.guid:
            raise HTTPException(status_code=404, detail="Device not found")

    now = datetime.now(UTC)
    progress_percentage = data.progress_percentage
    is_playing = data.is_playing
    if data.event_name in {"pause", "stop", "finish"}:
        is_playing = False
    if data.event_name == "finish":
        progress_percentage = 100.0

    item = await _save_history(
        db,
        current_user,
        data.content_guid,
        data,
        progress_percentage,
        lambda existing: _merge_playstate_extra_data(existing, data, now),
    )

    updated_device_guid = None
    if device:
        updated_device_guid = await _update_playstate_device(
            db,
            current_user,
            device,
            data,
            media_item,
            is_playing=is_playing,
            completed=progress_percentage == 100,
        )

    history_data = ViewingHistoryCreate(
        content_type=data.media_type or "media",
        content_guid=data.content_guid,
        progress_seconds=data.progress_seconds,
        duration_seconds=data.duration_seconds,
        progress_percentage=progress_percentage,
        extra_data=item.extra_data,
    )
    return PlaystateReportResponse(
        history=_history_to_read(item, history_data),
        device_guid=updated_device_guid,
        client_session_id=data.client_session_id
        or _load_extra_data(data.extra_data).get("client_session_id"),
        is_playing=is_playing,
        event_name=data.event_name,
        is_paused=data.event_name == "pause",
    )


@router.post("/playstate", response_model=PlaystateReportResponse)
async def report_playstate(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    data: PlaystateReport,
):
    """Report cross-client playback state over HTTP."""
    return await _record_playstate(db, current_user, permissions, data)


async def _report_item_event(
    content_guid: uuid.UUID,
    data: ItemPlaystateReport,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    event: Literal["start", "progress", "stop"],
):
    device_guid = await _resolve_item_playstate_device_guid(db, current_user, data)
    report = _item_playstate_report(content_guid, data, event, device_guid)
    return await _record_playstate(db, current_user, permissions, report)


@router.post("/{content_guid}/playing", response_model=PlaystateReportResponse)
async def report_item_playing(
    content_guid: uuid.UUID,
    data: ItemPlaystateReport,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    """Report a playback start event for an item."""
    return await _report_item_event(
        content_guid, data, db, current_user, permissions, "start"
    )


@router.post("/{content_guid}/progress", response_model=PlaystateReportResponse)
async def report_item_progress(
    content_guid: uuid.UUID,
    data: ItemPlaystateReport,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    """Report a playback progress or pause event for an item."""
    return await _report_item_event(
        content_guid, data, db, current_user, permissions, "progress"
    )


@router.post("/{content_guid}/stopped", response_model=PlaystateReportResponse)
async def report_item_stopped(
    content_guid: uuid.UUID,
    data: ItemPlaystateReport,
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
):
    """Report a playback stop event for an item."""
    return await _report_item_event(
        content_guid, data, db, current_user, permissions, "stop"
    )


@router.get("/playstate/sessions", response_model=PlaystateSessionsResponse)
async def list_playstate_sessions(
    db: DatabaseSession,
    current_user: CurrentUser,
    active_only: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
):
    """Return latest reported playback sessions for the current user."""
    rows = await ViewingHistoryService(db).list_recent_sessions(
        current_user.guid, limit * 2
    )
    sessions: dict[str, PlaystateSessionRead] = {}
    for history in rows:
        session = _history_to_playstate_session(history)
        if session is None:
            continue
        if active_only and not (session.is_playing or session.is_paused):
            continue
        sessions.setdefault(session.session_id, session)
        if len(sessions) >= limit:
            break

    items = list(sessions.values())
    return PlaystateSessionsResponse(items=items, total=len(items))


@router.delete("/{history_guid}", status_code=204)
async def delete_viewing_history(
    db: DatabaseSession,
    current_user: CurrentUser,
    history_guid: uuid.UUID,
):
    """Delete a viewing history record."""
    service = ViewingHistoryService(db)
    try:
        await service.delete(user_guid=current_user.guid, history_guid=history_guid)
        logger.debug(
            "User %s deleted viewing history %s", current_user.guid, history_guid
        )
    except ValueError as e:
        if str(e) == "not_found":
            raise HTTPException(status_code=404, detail="Viewing history not found")
        raise


@router.get("/continue-watching", response_model=list[ContinueWatchingItem])
async def get_continue_watching(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    content_type: str | None = Query(
        None, description="Filter by content type (movie, episode, music, game, book)"
    ),
    limit: int = Query(10, ge=1, le=50, description="Number of items to return"),
):
    """Get continue watching list for the current user."""
    service = ViewingHistoryService(db)
    items = await service.get_continue_watching(
        current_user,
        permissions,
        content_type=content_type,
        limit=limit,
    )
    return [_history_to_continue_watching(item) for item in items]


@router.get("/next-up", response_model=list[NextUpItem])
async def get_next_up(
    db: DatabaseSession,
    current_user: CurrentUser,
    permissions: UserPermissionsDep,
    show_guid: uuid.UUID | None = Query(None, description="Optional show GUID"),
    limit: int = Query(20, ge=1, le=100, description="Maximum shows to return"),
    include_unwatched: bool = Query(True),
):
    """Return one next actionable episode per show."""
    service = ViewingHistoryService(db)
    shows = await service.list_top_level_shows(
        current_user, permissions, show_guid, limit
    )
    if show_guid and not shows:
        raise HTTPException(status_code=404, detail="Show not found")
    choices = await service.next_up_for_shows(
        current_user, permissions, shows, include_unwatched=include_unwatched
    )
    return [
        NextUpItem(
            show_guid=show.guid,
            show_title=show.title,
            season_number=number,
            episode_number=episode.sequence_number,
            action=action,
            progress_seconds=progress,
            episode=_media_item_read_shallow(episode),
        )
        for show, episode, number, action, progress in choices
    ]


@router.get("/recently-watched", response_model=list[RecentlyWatchedItem])
async def get_recently_watched(
    db: DatabaseSession,
    current_user: CurrentUser,
    limit: int = Query(10, ge=1, le=50, description="Number of items to return"),
):
    """Get recently watched list for the current user."""
    service = ViewingHistoryService(db)
    items = await service.get_recently_watched(
        user_guid=current_user.guid,
        limit=limit,
    )
    return [_history_to_recently_watched(item) for item in items]


@router.get("/stats", response_model=UserViewingStats)
async def get_viewing_stats(
    db: DatabaseSession,
    current_user: CurrentUser,
):
    """Get viewing statistics for the current user."""
    service = ViewingHistoryService(db)
    stats = await service.get_stats(user_guid=current_user.guid)
    return UserViewingStats(**stats)
