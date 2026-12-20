from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.schemas.media import MediaItemSummary


async def media_summaries(
    db: AsyncSession,
    items: list[MediaItem],
    user_language: str | None,
) -> list[MediaItemSummary]:
    summaries = [MediaItemSummary.model_validate(item) for item in items]
    from streamarr.modules.metadata.services.translation import TranslationService

    await TranslationService(db).apply_translations(summaries, user_language)
    return summaries
