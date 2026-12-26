import logging
import uuid

from fastapi import HTTPException
from sqlalchemy import ColumnElement, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from streamarr.modules.collections.models.list import ListItem
from streamarr.modules.collections.schemas.favorite import (
    FavoriteListItem,
    FavoriteListResponse,
    FavoriteStatusResponse,
)
from streamarr.modules.collections.services.list import (
    MEDIA_TYPE_TO_ITEM_TYPE,
    ListService,
)
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.services.media_visibility import media_types_for_library
from streamarr.modules.metadata.models.media_translation import MediaItemTranslation
from streamarr.modules.users.models.user import User
from streamarr.shared.age_rating import age_filter_clause

logger = logging.getLogger(__name__)

# Mapping from URL prefix to MediaType values
TYPE_PREFIX_MAP = {
    "movies": "MOVIES",
    "shows": "SHOWS",
    "games": "GAMES",
    "music": "MUSIC",
    "books": "BOOKS",
    "audiobooks": "AUDIOBOOKS",
}

class FavoriteService:
    def __init__(self, db: AsyncSession, *, viewer: User | None = None):
        self.db = db
        self.list_service = ListService(db, viewer=viewer)

    async def get_media_item(self, type_prefix: str, item_guid: uuid.UUID) -> MediaItem:
        """Resolve media item by GUID and validate it matches the given type prefix.

        Enforces that the item's parent library category matches the prefix, so
        e.g. ``/favorites/movies/{guid}`` cannot silently toggle a game/show.
        The check is category-level (not exact media_type) so favoriting a
        season/episode under ``shows`` or an album/song under ``music`` still
        resolves correctly before ``resolve_root_item`` walks up to the root.
        """
        media_type = TYPE_PREFIX_MAP.get(type_prefix.lower())
        if media_type is None:
            raise HTTPException(status_code=404, detail="Unknown media type")

        result = await self.db.execute(
            select(MediaItem).where(MediaItem.guid == item_guid, age_filter_clause(self.list_service.max_age))
        )
        media_item = result.scalar_one_or_none()

        if media_item is None:
            raise HTTPException(status_code=404, detail="Media item not found")

        if category_for(media_item.media_type) != category_for(media_type):
            raise HTTPException(
                status_code=404,
                detail="Media item does not match the requested type",
            )

        return media_item

    async def resolve_root_item(self, media_item: MediaItem) -> MediaItem:
        """Keep music favorites independent. Other types use the series or root item.

        Loads up to 3 ancestor levels in a single batch query using a recursive
        CTE, avoiding the N+1 pattern of one query per level.
        """
        if media_item.parent_guid is None or category_for(media_item.media_type) == "MUSIC":
            return media_item

        from sqlalchemy import literal_column

        # Recursive CTE: start from the immediate parent, walk up to 3 levels
        anchor = (
            select(
                MediaItem.guid,
                MediaItem.parent_guid,
                literal_column("1").label("depth"),
            )
            .where(MediaItem.guid == media_item.parent_guid)
            .cte(name="ancestors", recursive=True)
        )

        recursive = (
            select(
                MediaItem.guid,
                MediaItem.parent_guid,
                (anchor.c.depth + 1).label("depth"),
            )
            .join(anchor, MediaItem.guid == anchor.c.parent_guid)
            .where(anchor.c.depth < 3)
        )

        cte = anchor.union_all(recursive)

        root_item = await self.db.scalar(
            select(MediaItem)
            .join(cte, MediaItem.guid == cte.c.guid)
            .order_by(cte.c.depth.desc())
            .limit(1)
        )
        return root_item if root_item is not None else media_item

    def _get_item_type(self, media_item: MediaItem) -> str:
        """Get the ListItemType string for a media item."""
        media_type_str = (
            media_item.media_type.value
            if hasattr(media_item.media_type, "value")
            else str(media_item.media_type)
        )
        return MEDIA_TYPE_TO_ITEM_TYPE.get(media_type_str, "movie")

    async def get_status(
        self, type_prefix: str, item_guid: uuid.UUID, user_guid: uuid.UUID
    ) -> FavoriteStatusResponse:
        """Check whether a user has favorited a given media item."""
        media_item = await self.get_media_item(type_prefix, item_guid)
        return await self.status_for_item(media_item, user_guid)

    async def status_for_item(self, media_item: MediaItem, user_guid: uuid.UUID) -> FavoriteStatusResponse:
        root_item = await self.resolve_root_item(media_item)

        is_fav = await self.list_service.is_in_favorites(user_guid, root_item.guid)
        return FavoriteStatusResponse(
            is_favorited=is_fav,
            monitored=bool(getattr(root_item, "monitored", False)),
        )

    async def toggle(
        self, type_prefix: str, item_guid: uuid.UUID, user_guid: uuid.UUID
    ) -> FavoriteStatusResponse:
        """Toggle the favorite status for a media item."""
        media_item = await self.get_media_item(type_prefix, item_guid)
        status, _ = await self.change_for_item(media_item, user_guid)
        return status

    async def change_for_item(
        self, media_item: MediaItem, user_guid: uuid.UUID, desired: bool | None = None
    ) -> tuple[FavoriteStatusResponse, bool]:
        root_item = await self.resolve_root_item(media_item)
        item_type = self._get_item_type(root_item)
        is_now_favorited, changed = await self.list_service.change_favorite(
            user_guid, root_item.guid, item_type, desired
        )
        if not changed:
            return FavoriteStatusResponse(
                is_favorited=is_now_favorited, monitored=bool(root_item.monitored)
            ), False
        action = "favorited" if is_now_favorited else "unfavorited"
        logger.info("User %s %s item %s (%s)", user_guid, action, root_item.guid, item_type)

        # Queue the rclone → library promotion for this item's files so the
        # favorited copy survives remote retention. Episodes/seasons: promote
        # the item the user clicked, not root — the episode holds the file.
        # Only do this when the user's resolved permissions actually grant
        # favorites_permanent — otherwise the favourite is just a bookmark.
        if is_now_favorited:
            try:
                from streamarr.modules.users.services.permission import (
                    PermissionService,
                )
                perms = await PermissionService(self.db).resolve_user_permissions(user_guid)
            except Exception as e:
                logger.warning("Failed to resolve permissions for favorite promotion: %s", e)
                perms = None

            if perms is not None and perms.favorites_permanent:
                try:
                    from streamarr.modules.downloads.tasks import (
                        promote_favorite_to_library,
                    )
                    await promote_favorite_to_library.kiq(str(media_item.guid))
                except Exception as e:
                    logger.warning("Failed to queue library promotion: %s", e)

                # Backwards search: monitor the whole root subtree and
                # acquire every missing leaf at the favorites quality.
                try:
                    from streamarr.modules.collections.tasks import (
                        backfill_favorite_monitored,
                    )
                    await backfill_favorite_monitored.kiq(
                        str(root_item.guid), str(user_guid)
                    )
                except Exception as e:
                    logger.warning("Failed to queue favorites backfill: %s", e)
        else:
            # Unfavorited: release the monitoring lock for the subtree so
            # normal retention can reclaim it. Ungated — a user may have
            # lost favorites_permanent after favoriting. Never deletes files.
            try:
                from streamarr.modules.collections.tasks import unmonitor_favorite
                await unmonitor_favorite.kiq(str(root_item.guid))
            except Exception as e:
                logger.warning("Failed to queue unmonitor: %s", e)

        try:
            from streamarr.modules.playback.services.viewing_history import (
                _enqueue_rec_rebuilds_for_watcher_and_friends,
            )

            await _enqueue_rec_rebuilds_for_watcher_and_friends(
                self.db, user_guid
            )
        except Exception as e:
            logger.warning("Failed to enqueue rec rebuild on favorite toggle: %s", e)

        return FavoriteStatusResponse(
            is_favorited=is_now_favorited,
            monitored=bool(getattr(root_item, "monitored", False)),
        ), True

    async def _apply_translations(
        self, items: list[FavoriteListItem], ui_language: str | None
    ) -> None:
        """Apply translated titles to favorite list items based on user language."""
        if not ui_language or not items:
            return

        lang = (ui_language or "en").split("-")[0].lower()
        media_guids = [item.media_item_guid for item in items]
        tr_result = await self.db.execute(
            select(MediaItemTranslation).where(
                MediaItemTranslation.media_item_guid.in_(media_guids),
                MediaItemTranslation.language == lang,
            )
        )
        tr_map = {t.media_item_guid: t for t in tr_result.scalars().all()}
        for item in items:
            t = tr_map.get(item.media_item_guid)
            if t and t.title:
                item.title = t.title

    async def list_favorites(
        self,
        user_guid: uuid.UUID,
        type_prefix: str | None = None,
        ui_language: str | None = None,
        *,
        library_type: str | None = None,
        limit: int | None = None,
        catalog_filter: ColumnElement[bool] | None = None,
    ) -> FavoriteListResponse:
        """Return all favorites for a user, optionally filtered by media type."""
        list_guid = self.list_service.favorites_id(user_guid).scalar_subquery()

        ParentItem = aliased(MediaItem)
        RootItem = aliased(MediaItem)

        poster_col = case(
            (
                MediaItem.media_type.in_(media_types_for_library("MUSIC")),
                func.coalesce(MediaItem.poster_path, ParentItem.poster_path, RootItem.poster_path),
            ),
            else_=func.coalesce(RootItem.poster_path, ParentItem.poster_path, MediaItem.poster_path),
        )

        query = (
            select(ListItem, MediaItem, poster_col)
            .join(MediaItem, ListItem.item_guid == MediaItem.guid)
            .outerjoin(ParentItem, MediaItem.parent_guid == ParentItem.guid)
            .outerjoin(RootItem, ParentItem.parent_guid == RootItem.guid)
            .where(ListItem.list_guid == list_guid, age_filter_clause(self.list_service.max_age))
            .order_by(ListItem.created_at.desc())
        )

        if catalog_filter is not None:
            query = query.where(catalog_filter)
        if type_prefix is not None:
            media_type = TYPE_PREFIX_MAP.get(type_prefix.lower())
            if media_type is None:
                raise HTTPException(status_code=400, detail="Unknown media type")
            library_type = category_for(media_type) or media_type
        if library_type:
            query = query.where(MediaItem.media_type.in_(media_types_for_library(library_type)))
        if limit is not None:
            query = query.limit(limit)

        result = await self.db.execute(query)
        rows = result.all()

        items = [
            FavoriteListItem(
                guid=list_item.guid,
                media_item_guid=media.guid,
                title=media.title,
                media_type=str(
                    media.media_type.value
                    if hasattr(media.media_type, "value")
                    else media.media_type
                ),
                release_date=media.release_date,
                poster_url=resolved_poster,
                content_rating=media.content_rating,
                min_age=media.min_age,
                updated_at=media.updated_at,
            )
            for list_item, media, resolved_poster in rows
        ]

        await self._apply_translations(items, ui_language)

        logger.debug("Listed %d favorites for user %s (type=%s)", len(items), user_guid, type_prefix)
        return FavoriteListResponse(items=items, total=len(items))
