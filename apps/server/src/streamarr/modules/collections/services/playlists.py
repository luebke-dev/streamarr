"""Playlist access, editing and queue preparation."""

import logging
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.collections.models.list import (
    List,
    ListItemType,
    ListType,
    ListVisibility,
)
from streamarr.modules.collections.schemas.list import (
    AddItemToListRequest,
    ListCreate,
    ListItemCreate,
    ListItemRead,
    ListSummaryRead,
)
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.media.models.media import AvailabilityStatus, MediaType
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.permission import PermissionService
from streamarr.shared.extra_data import load_extra_data
from streamarr.shared.remote_control import (
    MAX_PLAY_MEDIA_TITLE,
    MAX_PLAY_QUEUE_ITEMS,
    DeviceSessionPlayQueueCreate,
    DeviceSessionPlayQueueItem,
)

logger = logging.getLogger(__name__)


def tagged(tags: str | None, marker: str) -> str:
    if not tags:
        return marker
    if marker in (tag.strip() for tag in tags.split(",")):
        return tags
    return f"{tags},{marker}"


def strip_tag(tags: str | None, marker: str) -> str | None:
    if not tags:
        return tags
    values = (tag.strip() for tag in tags.split(","))
    return ",".join(tag for tag in values if tag and tag != marker) or None


async def add_tagged_item(db, list_id, item_request, current_user, kind):
    try:
        item_data = ListItemCreate(
            item_type=item_request.item_type,
            item_guid=item_request.item_guid,
            notes=item_request.notes,
            order_index=item_request.order_index,
        )
        item = await ListService(db).add_item(
            str(list_id), item_data, str(current_user.guid)
        )
        item.added_by = current_user
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    logger.info(
        "User %s added item %s to %s %s",
        current_user.guid,
        item_request.item_guid,
        kind,
        list_id,
    )
    return ListItemRead.model_validate(item)


PLAYLIST_TAG = "streamarr:playlist"


class PlaylistCreate(BaseModel):
    name: str
    description: str | None = None
    visibility: ListVisibility = ListVisibility.PRIVATE
    tags: str | None = None
    poster_path: str | None = None


class PlaylistPlayOnDeviceRequest(BaseModel):
    device_id: str
    start_item_guid: UUID | None = None
    start_index: int = 0
    start_position_seconds: int | None = None
    from_device_id: str | None = None


class PlaylistQueueItem(BaseModel):
    playlist_item_id: UUID
    media_item_guid: UUID
    item_type: str
    queue_index: int
    title: str | None = None
    poster_path: str | None = None
    backdrop_path: str | None = None
    duration_seconds: int | None = None
    artist: str | None = None
    album_title: str | None = None
    parent_guid: UUID | None = None
    availability_status: str | None = None
    is_current: bool = False


class PlaylistQueueResponse(BaseModel):
    playlist_id: UUID
    playlist_name: str
    start_index: int
    current_item: PlaylistQueueItem | None = None
    previous_item: PlaylistQueueItem | None = None
    next_item: PlaylistQueueItem | None = None
    items: list[PlaylistQueueItem]
    total: int

    def for_device(
        self, request: PlaylistPlayOnDeviceRequest
    ) -> DeviceSessionPlayQueueCreate:
        """Keep the selected title and as many following tracks as the receiver accepts."""
        offset = max(0, min(self.start_index, len(self.items) - MAX_PLAY_QUEUE_ITEMS))
        return DeviceSessionPlayQueueCreate(
            items=[
                DeviceSessionPlayQueueItem(
                    media_guid=item.media_item_guid,
                    media_type=item.item_type,
                    media_title=item.title[:MAX_PLAY_MEDIA_TITLE]
                    if item.title
                    else None,
                )
                for item in self.items[offset : offset + MAX_PLAY_QUEUE_ITEMS]
            ],
            start_index=self.start_index - offset,
            start_position_seconds=request.start_position_seconds,
            from_device_id=request.from_device_id,
        )


def _to_playlist_summary(list_obj: List) -> ListSummaryRead:
    summary = ListSummaryRead.model_validate(list_obj)
    summary.tags = strip_tag(summary.tags, PLAYLIST_TAG)
    return summary


async def get_playlist_or_404(
    db: AsyncSession,
    playlist_id: UUID,
    viewer=None,
) -> List:
    playlist = await ListService(db, viewer=viewer).get_by_id(str(playlist_id))
    if not playlist or PLAYLIST_TAG not in (playlist.tags or ""):
        raise HTTPException(status_code=404, detail="Playlist not found")
    return playlist


def ensure_playlist_access(playlist: List, current_user) -> None:
    if playlist.visibility == ListVisibility.PRIVATE:
        if not current_user or str(current_user.guid) != str(playlist.owner_guid):
            raise HTTPException(status_code=403, detail="Access denied")


def ensure_playlist_owner(playlist: List, current_user) -> None:
    if playlist.is_release_radar:
        raise HTTPException(
            status_code=403, detail="The release radar is managed by Streamarr"
        )
    if current_user.is_superuser:
        return
    if str(playlist.owner_guid) != str(current_user.guid):
        raise HTTPException(
            status_code=403, detail="You can only modify your own playlists"
        )


async def _playlist_entries(db, playlist, current_user):
    service = ListService(db, viewer=current_user)
    items = await service.get_ordered_list_items(playlist.guid)
    media = await service.get_media_items_by_guids([item.item_guid for item in items])
    if (
        not current_user
        or not items
        or not all(item.item_type == ListItemType.MUSIC for item in items)
    ):
        # A public playlist does not grant access to the contents of its albums.
        return [(item, media.get(item.item_guid)) for item in items]

    permissions = await PermissionService(db).resolve_user_permissions(
        current_user.guid
    )
    tracks = await LibraryService(db).get_music_tracks_bulk(
        list(media.values()), current_user, permissions
    )
    # A user can deliberately add a missing song. Expanding a whole artist
    # or album must never start downloads for every missing track.
    return [
        (item, song)
        for item in items
        for song in tracks.get(item.item_guid, [])
        if song.guid == item.item_guid
        or song.availability_status == AvailabilityStatus.AVAILABLE
    ]


def _playlist_queue_row(item, media, index):
    song = media is not None and media.media_type == MediaType.SONGS
    tags = load_extra_data(media) if song else {}
    duration = tags.get("duration_ms")
    artist, album = tags.get("artist"), tags.get("album")
    if song and (not isinstance(artist, str) or not artist):
        artist = media.description
    return PlaylistQueueItem(
        playlist_item_id=item.guid,
        media_item_guid=media.guid if media else item.item_guid,
        item_type=item.item_type.value.lower(),
        queue_index=index,
        title=media.title if media else None,
        poster_path=media.poster_path if media else None,
        backdrop_path=media.backdrop_path if media else None,
        duration_seconds=duration // 1000
        if isinstance(duration, int) and duration > 0
        else None,
        artist=artist,
        album_title=album if isinstance(album, str) else None,
        parent_guid=media.parent_guid if song else None,
        availability_status=media.availability_status.value
        if song and media.availability_status
        else None,
    )


async def build_playlist_queue(
    db: AsyncSession,
    playlist: List,
    *,
    current_user,
    start_item_guid: UUID | None = None,
    start_index: int = 0,
) -> PlaylistQueueResponse:
    entries = await _playlist_entries(db, playlist, current_user)
    queue_items = [
        _playlist_queue_row(item, media, index)
        for index, (item, media) in enumerate(entries)
    ]

    if start_item_guid:
        for index, (item, _) in enumerate(entries):
            if start_item_guid in (item.item_guid, queue_items[index].media_item_guid):
                start_index = index
                break
        else:
            raise HTTPException(status_code=404, detail="Start item not found")

    if queue_items:
        if start_index < 0 or start_index >= len(queue_items):
            raise HTTPException(status_code=400, detail="start_index is out of range")
        queue_items[start_index].is_current = True
        current_item = queue_items[start_index]
        previous_item = queue_items[start_index - 1] if start_index > 0 else None
        next_item = (
            queue_items[start_index + 1] if start_index + 1 < len(queue_items) else None
        )
    else:
        current_item = previous_item = next_item = None
        start_index = 0

    return PlaylistQueueResponse(
        playlist_id=playlist.guid,
        playlist_name=playlist.name,
        start_index=start_index,
        current_item=current_item,
        previous_item=previous_item,
        next_item=next_item,
        items=queue_items,
        total=len(queue_items),
    )


async def create_playlist(
    db: AsyncSession, playlist_data: PlaylistCreate, current_user: User
):
    list_data = ListCreate(
        name=playlist_data.name,
        description=playlist_data.description,
        list_type=ListType.USER,
        visibility=playlist_data.visibility,
        tags=tagged(playlist_data.tags, PLAYLIST_TAG),
        poster_path=playlist_data.poster_path,
    )
    playlist = await ListService(db).create(list_data, str(current_user.guid))
    logger.info("User %s created playlist %s", current_user.guid, playlist.guid)
    return _to_playlist_summary(playlist)


async def get_playlist_queue(
    db: AsyncSession,
    playlist_id: UUID,
    start_item_guid: UUID | None,
    start_index: int,
    current_user: User,
):
    playlist = await get_playlist_or_404(db, playlist_id)
    ensure_playlist_access(playlist, current_user)
    return await build_playlist_queue(
        db,
        playlist,
        current_user=current_user,
        start_item_guid=start_item_guid,
        start_index=start_index,
    )


async def add_item_to_playlist(
    db: AsyncSession,
    playlist_id: UUID,
    item_request: AddItemToListRequest,
    current_user: User,
):
    playlist = await get_playlist_or_404(db, playlist_id)
    ensure_playlist_owner(playlist, current_user)
    return await add_tagged_item(
        db, playlist_id, item_request, current_user, "playlist"
    )


async def remove_item_from_playlist(
    db: AsyncSession, playlist_id: UUID, item_id: UUID, current_user: User
):
    playlist = await get_playlist_or_404(db, playlist_id)
    ensure_playlist_owner(playlist, current_user)

    try:
        await ListService(db).remove_item(str(playlist_id), str(item_id))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    logger.info(
        "User %s removed item %s from playlist %s",
        current_user.guid,
        item_id,
        playlist_id,
    )
