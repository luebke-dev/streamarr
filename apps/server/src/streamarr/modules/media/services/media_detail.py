"""Detail response composition for media items."""

from __future__ import annotations

from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.media.services.media_hierarchy import (
    empty_hierarchy,
    hierarchy_labels,
    is_show_tree,
    show_parents,
)
from streamarr.modules.media.services.media_serializer import media_item_detail_payload
from streamarr.modules.media.services.person import PersonService
from streamarr.modules.metadata.services.translation import TranslationService


class MediaDetailService:
    def __init__(self, db) -> None:
        self.db = db

    async def build_detail_payload(
        self,
        media_item: MediaItem,
        *,
        library_service: LibraryService,
        ui_language: str | None,
        load_files: bool,
        load_releases: bool,
        load_external_ids: bool,
    ) -> dict:
        parent, grandparent = await show_parents(self.db, media_item)
        hierarchy = (
            hierarchy_labels(media_item, parent, grandparent)
            if parent
            else empty_hierarchy()
        )
        releases = (
            await library_service.rescore_releases(media_item, media_item.releases)
            if load_releases and media_item.releases
            else []
        )

        item_dict = media_item_detail_payload(
            media_item,
            load_files=load_files,
            releases=releases,
            load_external_ids=load_external_ids,
            cast_entries=await self._cast_entries(media_item, hierarchy["show_guid"]),
            **hierarchy,
        )
        if load_files and media_item.media_type == MediaType.BOOKS:
            from streamarr.modules.libraries.types.book_formats import is_audiobook

            item_dict["is_audiobook"] = is_audiobook(
                (file.file_path for file in media_item.files), media_item.extra_data
            )
        translated = await TranslationService(self.db).get_translated_fields(
            media_item,
            ui_language,
        )
        item_dict["title"] = translated["title"]
        item_dict["description"] = translated["description"]
        item_dict["tagline"] = translated["tagline"]
        return item_dict

    async def _cast_entries(self, media_item: MediaItem, show_guid) -> list:
        cast_media_guid = show_guid
        if not media_item.parent_guid and (
            media_item.media_type == MediaType.MOVIES
            or is_show_tree(media_item.media_type)
        ):
            cast_media_guid = media_item.guid

        if not cast_media_guid:
            return []
        return await PersonService(self.db).get_cast_for_media(cast_media_guid)
