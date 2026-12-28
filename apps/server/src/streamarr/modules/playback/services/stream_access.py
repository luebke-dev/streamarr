"""Recheck authorization before handing a file or segment to a streaming host."""

from uuid import UUID

from fastapi import HTTPException

from streamarr.core.database import sessionmanager
from streamarr.modules.acquisition.services.stream_grants import for_stream, media_ref
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.services.media_access import require_media_play_access
from streamarr.modules.playback.schemas.play_token import PlayToken
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.permission import PermissionService


async def check_delivery(play: PlayToken) -> None:
    async with sessionmanager.session() as db:
        user = await db.get(User, UUID(play.user_guid))
        if not user or not user.is_active:
            raise HTTPException(403, "Account unavailable")
        if user.is_superuser:
            return
        item = await db.get(MediaItem, UUID(play.content_id))
        if not item:
            raise HTTPException(404, "Media item not found")
        p = await PermissionService(db).resolve_user_permissions(user.guid)
        if not p.access_schedule_active:
            raise HTTPException(403, "Access is not allowed at this time")
        p = await for_stream(
            db, user, p, item, media_ref(play.session_id or play.token)
        )
        require_media_play_access(user, p, item)
