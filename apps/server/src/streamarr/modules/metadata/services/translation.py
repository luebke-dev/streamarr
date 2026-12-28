"""Translation service for multi-language metadata."""

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import and_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.automation.jobs.descriptions import protected, source_key
from streamarr.modules.automation.models.assistant import DescriptionJob
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.metadata.models.media_translation import MediaItemTranslation
from streamarr.modules.metadata.providers.base import translation_fields
from streamarr.shared.media_languages import metadata_language

logger = logging.getLogger(__name__)


class TranslationService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_translated_fields(
        self, media_item, user_language: str | None
    ) -> dict:
        fields = (await self.localized_fields([media_item.guid], user_language)).get(
            media_item.guid, {}
        )
        return {
            key: fields.get(key) or getattr(media_item, key)
            for key in ("title", "description", "tagline")
        }

    async def localized_fields(self, guids, user_language: str | None) -> dict:
        """One lookup for provider and generated fields. Never mutate the catalog originals."""
        if not guids:
            return {}
        lang = metadata_language(user_language) or "en"
        t = MediaItemTranslation
        g = DescriptionJob
        m = MediaItem
        result = await self.db.execute(
            select(
                m.guid,
                m.description,
                m.extra_data,
                t.title,
                t.tagline,
                t.description.label("provider"),
                g.source_revision,
                g.description.label("generated"),
            )
            .outerjoin(t, and_(t.media_item_guid == m.guid, t.language == lang))
            .outerjoin(
                g,
                and_(g.item_guid == m.guid, g.language == lang, g.state == "complete"),
            )
            .where(m.guid.in_(guids), t.guid.is_not(None) | g.guid.is_not(None))
        )
        mapped = {}
        for row in result:
            description = row.provider if (row.provider or "").strip() else None
            if protected(row.extra_data):
                description = None
            elif (
                not description
                and row.generated
                and row.source_revision
                == source_key(row.description, row.extra_data, lang)
            ):
                description = row.generated
            mapped[row.guid] = {
                "title": row.title,
                "description": description,
                "tagline": row.tagline,
            }
        return mapped

    async def set_translations_from_provider(
        self,
        media_item_guid: uuid.UUID,
        translations: dict[str, dict],
    ) -> int:
        """
        Upsert translations in the caller's title import transaction.
        """
        if not translations:
            return 0

        now = datetime.now(UTC)
        rows = []
        for lang, fields in translation_fields(translations.items()).items():
            rows.append(
                {
                    "media_item_guid": media_item_guid,
                    "language": lang,
                    "title": fields.get("title"),
                    "description": fields.get("description"),
                    "tagline": fields.get("tagline"),
                    "updated_at": now,
                }
            )

        if not rows:
            return 0

        stmt = pg_insert(MediaItemTranslation).values(rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=["media_item_guid", "language"],
            set_={
                "title": stmt.excluded.title,
                "description": stmt.excluded.description,
                "tagline": stmt.excluded.tagline,
                "updated_at": stmt.excluded.updated_at,
            },
        )
        await self.db.execute(stmt)

        logger.debug(
            "Stored %d translations from provider for media=%s",
            len(rows),
            media_item_guid,
        )
        return len(rows)

    async def apply_translations(self, items: list, user_language: str | None) -> list:
        """
        Apply translations to a list of Pydantic models (MediaItemSummary etc).
        Modifies title/description/tagline in place based on user language.
        """
        if not items:
            return items

        mapped = await self.localized_fields(
            [item.guid for item in items], user_language
        )
        for item in items:
            for field, value in mapped.get(item.guid, {}).items():
                if value and hasattr(item, field):
                    setattr(item, field, value)
        return items
