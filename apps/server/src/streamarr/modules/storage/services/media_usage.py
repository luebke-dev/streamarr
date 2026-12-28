"""Checks shared by file retention and replacing an optimized copy."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.devices.models.device import Device
from streamarr.modules.downloads.queries import active_downloads
from streamarr.modules.gaming.services.coordinator import reserved_media_ids
from streamarr.modules.transcoding.services.transcoding_session import (
    get_transcoding_session_service,
)


async def media_in_use(db: AsyncSession, items: set[UUID], path: str) -> bool:
    recent = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=5)
    playback = select(Device.guid).where(
        Device.is_active.is_(True),
        Device.current_media_guid.in_(items),
        or_(
            Device.is_playing.is_(True),
            Device.playback_updated_at.is_(None),
            Device.playback_updated_at >= recent,
        ),
    )
    jobs = active_downloads(items, include_importing=True)
    if await db.scalar(select(or_(playback.exists(), jobs.exists()))):
        return True
    ids = {str(item) for item in items}
    sessions = await get_transcoding_session_service().get_all_sessions(
        active_only=True
    )
    if any(s.input_path == path or str(s.content_id) in ids for s in sessions):
        return True
    return bool(ids.intersection(await reserved_media_ids()))
