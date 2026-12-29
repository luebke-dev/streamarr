"""Translation service for multi-language metadata."""

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import and_, case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.automation.jobs.descriptions import source_key
from streamarr.modules.automation.models.assistant import DescriptionJob
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.services.metadata_fields import (
    TRANSLATABLE,
    translation_key,
)
from streamarr.modules.metadata.models.media_translation import MediaItemTranslation
from streamarr.modules.metadata.providers.base import translation_fields
from streamarr.shared.extra_data import load_json_object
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
            # The original and each provider language have independent locks.
            # source_key still excludes protected originals from generated text.
            if (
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

    async def edit_translation(
        self, item: MediaItem, language: str, values: dict, locks: dict[str, bool]
    ) -> None:
        """The caller holds the item lock, just like a provider refresh."""
        translation = await self.db.scalar(
            select(MediaItemTranslation)
            .filter_by(media_item_guid=item.guid, language=language)
            .execution_options(populate_existing=True)
        )
        if not translation:
            translation = MediaItemTranslation(
                media_item_guid=item.guid, language=language
            )
            self.db.add(translation)
        if (
            locks.get("description")
            and "description" not in values
            and not translation.description
        ):
            # Freezing a generated text must not lose it when the source changes.
            current = (await self.localized_fields([item.guid], language)).get(
                item.guid, {}
            )
            translation.description = current.get("description")
        for field, value in values.items():
            setattr(translation, field, value or None)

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
        normalized = translation_fields(translations.items())
        for lang, fields in normalized.items():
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

        extra = await self.db.scalar(
            select(MediaItem.extra_data)
            .where(MediaItem.guid == media_item_guid)
            .with_for_update()
        )
        locks = load_json_object(extra).get("locked_fields") or ()
        stmt = pg_insert(MediaItemTranslation).values(rows)
        updates = {}
        for field in TRANSLATABLE:
            keep = [
                lang for lang in normalized if translation_key(lang, field) in locks
            ]
            column = getattr(MediaItemTranslation, field)
            incoming = func.coalesce(getattr(stmt.excluded, field), column)
            updates[field] = (
                case((MediaItemTranslation.language.in_(keep), column), else_=incoming)
                if keep
                else incoming
            )
        stmt = stmt.on_conflict_do_update(
            index_elements=["media_item_guid", "language"],
            set_={
                **updates,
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
