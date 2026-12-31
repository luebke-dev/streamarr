import json
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from streamarr.core.database import get_db_session
from streamarr.modules.admin.schemas.activity_log import (
    ActivityLogCreate,
)
from streamarr.modules.admin.services.activity_log import ActivityLogService
from streamarr.modules.auth.security.dependencies import (
    get_current_user,
)
from streamarr.modules.devices.models.device import Device
from streamarr.modules.devices.schemas.device import (
    DeviceOfflineItemRead,
    DeviceOfflineItemsResponse,
    DeviceOfflineItemUpdate,
    DeviceOfflineManifestItem,
    DeviceOfflineManifestResponse,
    DeviceOfflineManifestSubtitle,
    DeviceOfflineSyncRequest,
)
from streamarr.modules.devices.services.access import (
    get_controllable_device,
    get_device_permission_context,
)
from streamarr.modules.devices.services.device import DeviceService
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaType,
)
from streamarr.modules.media.services.media_access import require_media_offline_access
from streamarr.modules.music.services.tracks import validated_gain
from streamarr.modules.playback.services.source_selection import edition_warning
from streamarr.modules.users.models.user import User
from streamarr.shared.extra_data import load_extra_data

logger = logging.getLogger(__name__)

router = APIRouter()


def _get_offline_items(device) -> list[dict]:
    device_info = (
        dict(device.device_info) if isinstance(device.device_info, dict) else {}
    )
    raw_items = device_info.get("offline_items", [])
    if not isinstance(raw_items, list):
        return []
    return [item for item in raw_items if isinstance(item, dict)]


def _offline_manifest_subtitles(
    media_guid: UUID,
    media_item: MediaItem,
) -> list[DeviceOfflineManifestSubtitle]:
    extra = load_extra_data(media_item)
    raw_subtitles = extra.get("subtitles") or extra.get("subtitle_tracks") or []
    if not isinstance(raw_subtitles, list):
        return []

    subtitles: list[DeviceOfflineManifestSubtitle] = []
    for raw in raw_subtitles:
        if not isinstance(raw, dict):
            continue
        subtitle_id = str(raw.get("id") or raw.get("guid") or "")
        language = raw.get("language") or raw.get("lang")
        if not subtitle_id or not isinstance(language, str) or not language.strip():
            continue
        path = raw.get("path") if isinstance(raw.get("path"), str) else None
        url = raw.get("url") if isinstance(raw.get("url"), str) else None
        subtitles.append(
            DeviceOfflineManifestSubtitle(
                id=subtitle_id,
                language=language.strip(),
                title=raw.get("title") if isinstance(raw.get("title"), str) else None,
                format=raw.get("format")
                if isinstance(raw.get("format"), str)
                else None,
                url=url,
                content_url=(
                    f"/api/media/{media_guid}/subtitles/{subtitle_id}/content"
                    if (path and path.startswith("uploaded:")) or url
                    else None
                ),
                is_forced=bool(raw.get("is_forced") or raw.get("forced")),
                is_default=bool(raw.get("is_default") or raw.get("default")),
            )
        )
    return subtitles


def _offline_records(device: Device) -> list[DeviceOfflineItemRead]:
    records = []
    for raw_item in _get_offline_items(device):
        try:
            records.append(DeviceOfflineItemRead.model_validate(raw_item))
        except ValueError:
            continue
    return sorted(records, key=lambda record: record.updated_at, reverse=True)


async def _offline_items_response(
    session: AsyncSession,
    device: Device,
) -> DeviceOfflineItemsResponse:
    items = _offline_records(device)
    if items:
        rows = await session.execute(
            select(MediaItem.guid, MediaItem.title, MediaItem.media_type).where(
                MediaItem.guid.in_([item.media_guid for item in items])
            )
        )
        labels = {row.guid: row for row in rows}
        for item in items:
            if row := labels.get(item.media_guid):
                item.media_title = row.title
                item.media_type = row.media_type.value
    return DeviceOfflineItemsResponse(items=items, total=len(items))


async def _offline_media(
    session: AsyncSession, guids: list[UUID]
) -> dict[UUID, MediaItem]:
    if not guids:
        return {}
    rows = await session.scalars(select(MediaItem).where(MediaItem.guid.in_(guids)))
    return {row.guid: row for row in rows}


def _offline_manifest_item(
    offline_item: DeviceOfflineItemRead,
    media_item: MediaItem,
    media_file: MediaFile | None,
    origin: MediaRelease | None = None,
) -> DeviceOfflineManifestItem:
    download_url = None
    if media_file:
        download_url = f"/api/media/{media_item.guid}/files/{media_file.guid}/download"

    gain = None
    if media_item.media_type == MediaType.SONGS:
        gain = validated_gain(load_extra_data(media_item).get("replay_gain")) or None
    return DeviceOfflineManifestItem(
        media_guid=media_item.guid,
        replay_gain=gain,
        quality_warning=edition_warning(media_item.media_type, media_file, origin)
        if media_file
        else None,
        media_title=media_item.title,
        media_type=media_item.media_type.value,
        status=offline_item.status,
        file_guid=media_file.guid if media_file else None,
        file_name=media_file.file_name if media_file else None,
        file_size=media_file.file_size if media_file else None,
        duration=media_file.duration
        if media_file and media_file.duration is not None
        else media_item.duration,
        download_url=download_url,
        subtitles=_offline_manifest_subtitles(media_item.guid, media_item),
        expires_at=offline_item.expires_at,
        updated_at=offline_item.updated_at,
    )


async def _offline_manifest_response(
    session: AsyncSession,
    device,
    user: User,
    permissions,
) -> DeviceOfflineManifestResponse:
    records = [
        item
        for item in _offline_records(device)
        if item.status not in {"removed", "failed"}
    ]
    media = await _offline_media(session, [item.media_guid for item in records])
    for key, entry in tuple(media.items()):
        try:
            require_media_offline_access(user, permissions, entry)
        except HTTPException as error:
            if error.status_code not in (403, 404):
                raise
            del media[key]

    # One ordered file query per manifest, regardless of album size. A source
    # requested for a different title can never win the per-media selection.
    preferred = {item.media_guid: item.file_guid for item in records if item.file_guid}
    files: dict[UUID, tuple[MediaFile, MediaRelease | None]] = {}
    if media:
        rows = await session.execute(
            select(MediaFile, MediaRelease)
            .outerjoin(
                MediaRelease,
                and_(
                    MediaFile.source_release_guid == MediaRelease.guid,
                    MediaFile.media_item_guid == MediaRelease.media_item_guid,
                ),
            )
            .options(
                load_only(
                    MediaFile.media_item_guid,
                    MediaFile.guid,
                    MediaFile.file_name,
                    MediaFile.file_path,
                    MediaFile.file_size,
                    MediaFile.duration,
                    MediaFile.quality,
                    MediaFile.source_release_guid,
                ),
                load_only(
                    MediaRelease.title,
                    MediaRelease.quality,
                    MediaRelease.release_metadata,
                ),
            )
            .where(MediaFile.media_item_guid.in_(list(media)))
            .order_by(
                MediaFile.file_size.desc().nullslast(),
                MediaFile.created_at,
                MediaFile.guid,
            )
        )
        for row, origin in rows:
            key = row.media_item_guid
            if key not in files or preferred.get(key) == row.guid:
                files[key] = row, origin
    items = [
        _offline_manifest_item(
            item, media[item.media_guid], *files.get(item.media_guid, (None, None))
        )
        for item in records
        if item.media_guid in media
    ]
    return DeviceOfflineManifestResponse(
        device_guid=device.guid,
        device_id=device.device_id,
        items=items,
        total=len(items),
    )


async def _check_offline_limit(
    session: AsyncSession, device, user_guid: UUID, permissions, requested: list[UUID]
) -> None:
    existing_items = _get_offline_items(device)
    existing_active = {
        str(item.get("media_guid"))
        for item in existing_items
        if item.get("status") not in {"removed", "failed"} and item.get("media_guid")
    }
    requested_new = {
        str(guid) for guid in requested if str(guid) not in existing_active
    }
    offline_limit = permissions.offline_download_limit
    if offline_limit is not None:
        active_count = await _count_user_active_offline_items(session, user_guid)
        from streamarr.infrastructure.http.rate_limiter import check_permission_limit

        if requested_new and (
            active_count + len(requested_new) > offline_limit
            or not await check_permission_limit(
                user_guid, "offline_download", permissions, amount=len(requested_new)
            )
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Offline download limit exceeded",
            )


async def _count_user_active_offline_items(
    session: AsyncSession, user_guid: UUID
) -> int:
    result = await session.execute(select(Device).where(Device.user_id == user_guid))
    seen: set[str] = set()
    for device in result.scalars():
        for item in _get_offline_items(device):
            status_value = item.get("status")
            media_guid = item.get("media_guid")
            if status_value not in {"removed", "failed"} and media_guid:
                seen.add(str(media_guid))
    return len(seen)


async def _log_offline_item_change(
    session: AsyncSession,
    *,
    actor: User,
    device,
    media_guid: UUID,
    action: str,
    status_value: str,
):
    await ActivityLogService(session).create(
        ActivityLogCreate(
            event_type=f"offline.{action}",
            message=f"Updated offline item {media_guid} on device {device.device_id}",
            entity_type="device",
            entity_guid=device.guid,
            extra_data=json.dumps(
                {
                    "device_id": device.device_id,
                    "media_guid": str(media_guid),
                    "status": status_value,
                    "action": action,
                },
                sort_keys=True,
            ),
        ),
        actor_guid=actor.guid,
    )


@router.get("/{device_guid}/offline-items", response_model=DeviceOfflineItemsResponse)
async def list_device_offline_items(
    device_guid: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """List offline sync state for a device."""
    service = DeviceService(session)
    device = await get_controllable_device(service, device_guid, current_user)
    return await _offline_items_response(session, device)


@router.post("/{device_guid}/offline-items", response_model=DeviceOfflineItemsResponse)
async def upsert_device_offline_item(
    device_guid: UUID,
    body: DeviceOfflineItemUpdate,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Create or update offline sync state for a media item on a device."""
    service = DeviceService(session)
    device = await get_controllable_device(service, device_guid, current_user)
    media_item = await session.get(MediaItem, body.media_guid)
    if not media_item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Media item not found",
        )
    permission_user, permissions = await get_device_permission_context(
        session,
        current_user,
        device,
    )
    # Device status and download events share a JSON document. Re-read it
    # under the same row lock as the playback heartbeat before merging.
    await session.refresh(device, with_for_update=True)
    if body.status not in {"removed", "failed"}:
        require_media_offline_access(permission_user, permissions, media_item)
        await _check_offline_limit(
            session, device, permission_user.guid, permissions, [body.media_guid]
        )

    from datetime import UTC, datetime

    device_info = (
        dict(device.device_info) if isinstance(device.device_info, dict) else {}
    )
    items = [
        item
        for item in _get_offline_items(device)
        if str(item.get("media_guid")) != str(body.media_guid)
    ]
    item_data = body.model_dump(mode="json", exclude_none=True)
    # Reporting progress must not remove the expiry or change a selected file.
    previous = next(
        (
            entry
            for entry in _get_offline_items(device)
            if str(entry.get("media_guid")) == str(body.media_guid)
        ),
        {},
    )
    for field in ("file_guid", "expires_at"):
        if field in previous:
            item_data.setdefault(field, previous[field])
    item_data["updated_at"] = datetime.now(UTC).isoformat()
    items.append(item_data)
    device_info["offline_items"] = items
    device.device_info = device_info
    await session.commit()
    await session.refresh(device)
    await _log_offline_item_change(
        session,
        actor=current_user,
        device=device,
        media_guid=body.media_guid,
        action="item_update",
        status_value=body.status,
    )
    return await _offline_items_response(session, device)


@router.post(
    "/{device_guid}/offline-items/sync-request",
    response_model=DeviceOfflineItemsResponse,
)
async def request_device_offline_sync(
    device_guid: UUID,
    body: DeviceOfflineSyncRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Queue media items for offline availability on a device."""
    service = DeviceService(session)
    device = await get_controllable_device(service, device_guid, current_user)
    permission_user, permissions = await get_device_permission_context(
        session,
        current_user,
        device,
    )

    requested_media_guids = list(dict.fromkeys(body.media_guids))
    media = await _offline_media(session, requested_media_guids)
    media_items: list[MediaItem] = []
    for media_guid in requested_media_guids:
        media_item = media.get(media_guid)
        if not media_item:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Media item {media_guid} not found",
            )
        require_media_offline_access(permission_user, permissions, media_item)
        media_items.append(media_item)

    await session.refresh(device, with_for_update=True)
    await _check_offline_limit(
        session, device, permission_user.guid, permissions, requested_media_guids
    )
    existing_items = _get_offline_items(device)
    from datetime import UTC, datetime

    device_info = (
        dict(device.device_info) if isinstance(device.device_info, dict) else {}
    )
    requested_media_guid_keys = {
        str(media_guid) for media_guid in requested_media_guids
    }
    retained_items = [
        item
        for item in existing_items
        if str(item.get("media_guid")) not in requested_media_guid_keys
    ]
    now = datetime.now(UTC).isoformat()
    for media_item in media_items:
        item_data = {
            "media_guid": str(media_item.guid),
            "status": body.status,
            "progress": 0,
            "updated_at": now,
        }
        if body.expires_at is not None:
            item_data["expires_at"] = body.expires_at.isoformat()
        retained_items.append(item_data)

    device_info["offline_items"] = retained_items
    device.device_info = device_info
    await session.commit()
    await session.refresh(device)

    for media_item in media_items:
        await _log_offline_item_change(
            session,
            actor=current_user,
            device=device,
            media_guid=media_item.guid,
            action="sync_request",
            status_value=body.status,
        )
    return await _offline_items_response(session, device)


@router.get(
    "/{device_guid}/offline-items/manifest",
    response_model=DeviceOfflineManifestResponse,
)
async def get_device_offline_manifest(
    device_guid: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Return concrete media/subtitle URLs for a device offline queue."""
    service = DeviceService(session)
    device = await get_controllable_device(service, device_guid, current_user)
    context = await get_device_permission_context(session, current_user, device)
    return await _offline_manifest_response(session, device, *context)


@router.delete(
    "/{device_guid}/offline-items/{media_guid}",
    response_model=DeviceOfflineItemsResponse,
)
async def remove_device_offline_item(
    device_guid: UUID,
    media_guid: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Remove offline sync state for a media item on a device."""
    service = DeviceService(session)
    device = await get_controllable_device(service, device_guid, current_user)
    await session.refresh(device, with_for_update=True)
    device_info = (
        dict(device.device_info) if isinstance(device.device_info, dict) else {}
    )
    device_info["offline_items"] = [
        item
        for item in _get_offline_items(device)
        if str(item.get("media_guid")) != str(media_guid)
    ]
    device.device_info = device_info
    await session.commit()
    await session.refresh(device)
    await _log_offline_item_change(
        session,
        actor=current_user,
        device=device,
        media_guid=media_guid,
        action="item_remove",
        status_value="removed",
    )
    return await _offline_items_response(session, device)
