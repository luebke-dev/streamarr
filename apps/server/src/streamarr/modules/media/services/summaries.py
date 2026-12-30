from collections.abc import Iterable
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.libraries.types.book_formats import is_audiobook
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType
from streamarr.modules.media.schemas.media import MediaItemSummary


def media_card_query():
    """Project poster fields only. BrowseSources supplies the current availability."""
    return select(
        MediaItem.guid,
        MediaItem.media_type,
        MediaItem.title,
        MediaItem.original_title,
        MediaItem.poster_path,
        MediaItem.backdrop_path,
        MediaItem.release_date,
        MediaItem.content_rating,
        MediaItem.min_age,
    )


async def media_summaries(
    db: AsyncSession,
    items: list[MediaItem],
    user_language: str | None,
) -> list[MediaItemSummary]:
    summaries = [MediaItemSummary.model_validate(item) for item in items]
    from streamarr.modules.metadata.services.translation import TranslationService

    await TranslationService(db).apply_translations(summaries, user_language)
    return summaries


async def audiobook_ids(db: AsyncSession, book_ids: set[UUID]) -> set[UUID]:
    """Resolve visible books from their metadata, direct files or chapter files."""
    if not book_ids:
        return set()
    books = select(
        MediaFile.media_item_guid.label("book_id"), MediaFile.file_path
    ).where(MediaFile.media_item_guid.in_(book_ids))
    chapters = (
        select(MediaItem.parent_guid, MediaFile.file_path)
        .join(MediaFile, MediaFile.media_item_guid == MediaItem.guid)
        .where(
            MediaItem.parent_guid.in_(book_ids),
            MediaItem.media_type == MediaType.AUDIOBOOK_CHAPTERS,
        )
    )
    paths = books.union_all(chapters).subquery()
    query = (
        select(MediaItem.guid, MediaItem.extra_data, paths.c.file_path)
        .outerjoin(paths, paths.c.book_id == MediaItem.guid)
        .where(MediaItem.guid.in_(book_ids))
    )
    return {
        guid
        for guid, extra, path in await db.execute(query)
        if is_audiobook((path,), extra)
    }


async def prepare_cards(
    db: AsyncSession,
    entries: Iterable[tuple[UUID, dict[str, Any]]],
    language: str | None,
) -> None:
    """Decorate only the cards that survived filtering, ranking and pagination."""
    from streamarr.modules.metadata.services.translation import TranslationService

    cards = list(entries)
    book_ids = {
        guid
        for guid, card in cards
        if card.get("media_type") == MediaType.BOOKS and "is_audiobook" not in card
    }
    audio = await audiobook_ids(db, book_ids)
    translations = (
        await TranslationService(db).localized_fields(
            {guid for guid, _ in cards}, language
        )
        if language and cards
        else {}
    )
    for guid, card in cards:
        if guid in book_ids:
            card["is_audiobook"] = guid in audio
        for field, value in translations.get(guid, {}).items():
            if value and field in card:
                card[field] = value
