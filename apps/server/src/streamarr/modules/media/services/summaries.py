from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.media.models.media import MediaItem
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
