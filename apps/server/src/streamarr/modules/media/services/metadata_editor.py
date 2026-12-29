"""One administrator-only editor. Provider links and file details stay separate."""

from datetime import UTC, datetime, time

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.schemas.media_edit import (
    EditableMetadata,
    EditableMetadataField,
    ManualMetadataUpdate,
)
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.media.services.metadata_fields import (
    BASE_FIELDS,
    EXTRA_FIELDS,
    LISTS,
    NAMED_LISTS,
    NUMBERS,
    TRANSLATABLE,
    edit_age_limit,
    edit_metadata_locks,
    metadata_locks,
    translation_key,
)
from streamarr.modules.metadata.models.media_translation import MediaItemTranslation
from streamarr.modules.metadata.services.translation import TranslationService
from streamarr.shared.extra_data import load_extra_data, load_json_object
from streamarr.shared.media_languages import LANGUAGE_CODES, metadata_language


def _language(value: str | None) -> str | None:
    if value is None:
        return None
    language = metadata_language(value)
    if not language:
        raise ValueError("Invalid metadata language")
    return language


def _field(
    key: str, value, *, locked: bool, attribute: bool = False
) -> EditableMetadataField:
    if key in LISTS:
        entries = value if isinstance(value, list) else []
        names = [e.get("name") if isinstance(e, dict) else e for e in entries]
        value = list(
            dict.fromkeys(n for n in names if isinstance(n, str) and n.strip())
        )
        kind = "list"
    elif key in NUMBERS:
        kind = "number"
        value = value if type(value) is int else None
    elif key == "release_date":
        kind = "date"
        value = (
            value.date().isoformat()
            if isinstance(value, datetime)
            else value.isoformat()
            if value
            else None
        )
    else:
        value = value if isinstance(value, str) else None
        kind = {
            "description": "textarea",
            "summary": "textarea",
            "poster_path": "poster",
            "backdrop_path": "backdrop",
        }.get(key, "text")
    return EditableMetadataField.model_validate(
        {
            "key": key,
            "kind": kind,
            "value": value,
            "attribute": attribute,
            "locked": locked,
            "maximum": NUMBERS.get(key),
        }
    )


async def editor_data(
    db: AsyncSession, item: MediaItem, locale: str | None
) -> EditableMetadata:
    language = _language(locale)
    locks = metadata_locks(item)
    languages = set(
        await db.scalars(
            select(MediaItemTranslation.language).where(
                MediaItemTranslation.media_item_guid == item.guid
            )
        )
    )
    if language:
        languages.add(language)
        values = (
            await TranslationService(db).localized_fields([item.guid], language)
        ).get(item.guid, {})
        fields = [
            _field(key, values.get(key), locked=translation_key(language, key) in locks)
            for key in TRANSLATABLE
        ]
    else:
        extra = load_extra_data(item)
        fields = [
            _field(
                key,
                [g.name for g in item.genres]
                if key == "genres"
                else getattr(item, key),
                locked=key in locks,
            )
            for key in BASE_FIELDS
        ]
        fields.extend(
            _field(key, extra.get(key), locked=key in locks, attribute=True)
            for key in EXTRA_FIELDS.get(item.media_type, ())
        )
    return EditableMetadata(
        language=language, languages=sorted(LANGUAGE_CODES | languages), fields=fields
    )


def _attribute_value(key: str, value, existing):
    if key in LISTS:
        if not isinstance(value, list):
            raise ValueError("Expected a list of names")
        names = list(dict.fromkeys(value))
        if key not in NAMED_LISTS:
            return names
        # Keep a provider's IDs, logos etc. only for the same, unchanged name.
        old = (
            {row.get("name"): row for row in existing if isinstance(row, dict)}
            if isinstance(existing, list)
            else {}
        )
        return [old.get(name, {"name": name}) for name in names]
    if value is None:
        return None
    if key in NUMBERS:
        if type(value) is not int or not 0 <= value <= NUMBERS[key]:
            raise ValueError("Invalid catalog number")
    elif not isinstance(value, str) or (key != "summary" and len(value) > 500):
        raise ValueError("Invalid catalog text")
    return value


async def _edit_original(
    db: AsyncSession, item: MediaItem, values: dict, attributes: dict
) -> list[str]:
    changed = []
    if "title" in values and not values["title"]:
        raise ValueError("Title cannot be empty")
    if "min_age" in values:
        values.setdefault("content_rating", None)
        edit_age_limit(item, values["min_age"])
    if "genres" in values:
        await MediaService(db).set_genres(
            item.guid, values.pop("genres") or [], commit=False
        )
        changed.append("genres")
    custom = values.pop("custom_metadata", None)
    if custom or attributes:
        extra = dict(load_extra_data(item))
        if custom:
            extra["manual_metadata"] = {
                **load_json_object(extra.get("manual_metadata")),
                **custom,
            }
            changed.append("custom_metadata")
        for key, value in attributes.items():
            extra[key] = _attribute_value(key, value, extra.get(key))
            changed.append(key)
        item.extra_data = extra
    if date := values.get("release_date"):
        # A release day is a calendar date, even on a host east of UTC.
        values["release_date"] = datetime.combine(date.date(), time.min, tzinfo=UTC)
    for key, value in values.items():
        if getattr(item, key) != value:
            setattr(item, key, value)
            changed.append(key)
    if "description" in changed:
        MediaService.mark_artist_description_edit(item)
    return changed


async def edit_fields(
    db: AsyncSession, item: MediaItem, update: ManualMetadataUpdate
) -> list[str]:
    values = update.model_dump(exclude_unset=True)
    language = _language(values.pop("language", None))
    locks = values.pop("field_locks", None) or {}
    attributes = values.pop("attributes", {})
    allowed = EXTRA_FIELDS.get(item.media_type, ())
    if not attributes.keys() <= set(allowed):
        raise ValueError("Unsupported attributes for this media type")
    if language:
        if attributes or not (locks.keys() | values.keys()) <= set(TRANSLATABLE):
            raise ValueError(
                "Language edits only support title, tagline and description"
            )
        await TranslationService(db).edit_translation(item, language, values, locks)
        changed = list(values)
    else:
        if not locks.keys() <= set(BASE_FIELDS + allowed):
            raise ValueError("Unsupported metadata lock for this media type")
        changed = await _edit_original(db, item, values, attributes)
    edit_metadata_locks(item, changed, locks, language=language)
    if language:
        changed = [translation_key(language, field) for field in changed]
    for field in locks:
        key = translation_key(language, field) if language else field
        changed.append(f"lock.{key}")
    return changed
