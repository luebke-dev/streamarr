"""Resolve personal rows without modifying shared layouts or caching catalog data in user settings."""

import json
from typing import Any
from uuid import UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field, field_validator

from streamarr.modules.collections.models.page_layout import PageLayout, SectionType
from streamarr.modules.collections.schemas.page_layout import (
    PageLayoutRead,
    PageSectionRead,
)
from streamarr.modules.libraries.types.categories import (
    DOWNLOADABLE_CATEGORIES,
    category_for,
)
from streamarr.modules.media.schemas.genre import MAX_ITEMS_PER_GENRE
from streamarr.modules.search.schemas.search import SearchRequest
from streamarr.modules.users.services.user import display_preferences

LIBRARY_PAGES = {f"library-{kind.lower()}": kind for kind in DOWNLOADABLE_CATEGORIES}
MAX_SECTION_ITEMS = 100
MAX_SECTION_ROWS = 20


def section_search(
    filters: dict[str, Any], media_type: str | None = None, limit: int = 20
) -> SearchRequest:
    """Validate and render the same catalog search, including rows without user filters."""
    payload = {
        key: value
        for key, value in filters.items()
        if key in SearchRequest.model_fields and value not in (None, "")
    }
    payload.setdefault("availability", "ready")
    if media_type:
        payload.setdefault("media_type", media_type)
    payload["search_type"] = (category_for(payload.get("media_type")) or "all").lower()
    payload.update(page=1, per_page=limit)
    return SearchRequest.model_validate(payload)


class PersonalSection(BaseModel):
    # Sections are definitions only. Never accept rendered cards or cache timestamps.
    model_config = ConfigDict(extra="forbid")
    guid: UUID
    section_type: SectionType
    title: str | None = Field(default=None, max_length=200)
    is_enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("config")
    @classmethod
    def validate_config(cls, config: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(config)) > 8192:
            raise ValueError("Section settings are too large")
        filters = config.get("filters", {})
        if not isinstance(filters, dict):
            raise ValueError("Invalid section filters")
        if filters:
            section_search(filters)
        for key in (
            "media_type",
            "content_type",
            "list_update_source",
            "list_update_source_prefix",
            "source_type",
            "search_term",
        ):
            if key in config and not isinstance(config[key], str):
                raise ValueError("Invalid section option")
        if config.get("list_guid"):
            UUID(str(config["list_guid"]))
        for key, maximum in (
            ("max_items", MAX_SECTION_ITEMS),
            ("max_items_per_genre", MAX_SECTION_ITEMS),
            ("max_rows", MAX_SECTION_ROWS),
        ):
            if key in config and (
                type(config[key]) is not int or not 1 <= config[key] <= maximum
            ):
                raise ValueError("Invalid section limit")
        if "genre_id" in config and type(config["genre_id"]) is not int:
            raise ValueError("Invalid genre")
        return config


class PersonalPage(BaseModel):
    sections: list[PersonalSection] = Field(min_length=1, max_length=32)

    @field_validator("sections")
    @classmethod
    def validate_rows(cls, rows: list[PersonalSection]) -> list[PersonalSection]:
        if not any(row.is_enabled for row in rows):
            raise ValueError("Enable at least one section")
        if len({row.guid for row in rows}) != len(rows):
            raise ValueError("Duplicate section")
        if sum(row.section_type == SectionType.GAME_LAUNCHERS for row in rows) > 1:
            raise ValueError("Duplicate launcher section")
        return rows


def personal_sections(
    key: str, custom: dict, *, stored: bool = False
) -> list[PageSectionRead] | None:
    if (key != "home" and key not in LIBRARY_PAGES) or "sections" not in custom:
        return None
    kind = LIBRARY_PAGES.get(key)
    rows = PersonalPage.model_validate(custom).sections
    sections = []
    for index, row in enumerate(rows):
        if row.config.get("max_items_per_genre", 0) > MAX_ITEMS_PER_GENRE:
            if not stored:
                raise ValueError("Too many items per genre")
            # Keep the rest of a saved page if its former limit exceeded what we render.
            row.config = {**row.config, "max_items_per_genre": MAX_ITEMS_PER_GENRE}
        if row.section_type == SectionType.GAME_LAUNCHERS and kind != "GAMES":
            raise ValueError("Launchers require the games library")
        if row.section_type == SectionType.TRAILERS and kind == "MUSIC":
            raise ValueError("Music does not support trailers")
        if kind:
            for options in (row.config, row.config.get("filters", {})):
                if (
                    options.get("media_type")
                    and category_for(options["media_type"]) != kind
                ):
                    raise ValueError("Section belongs to another library")
        sections.append(PageSectionRead(**row.model_dump(), order_index=index))
    return sections


def _home_order(sections: list[PageSectionRead], custom: dict) -> list[PageSectionRead]:
    # Preserve the order and hidden rows saved before full personal layouts.
    def ids(name: str) -> list[str]:
        values = custom.get(name)
        return (
            [v for v in values if isinstance(v, str)]
            if isinstance(values, list)
            else []
        )

    order = {guid: index for index, guid in enumerate(ids("order"))}
    hidden = set(ids("hidden"))
    sections.sort(key=lambda row: order.get(str(row.guid), len(order)))
    for row in sections:
        if str(row.guid) in hidden:
            row.is_enabled = False
    return sections


def page_for_viewer(
    layout: PageLayout, media_type: str | None, viewer, *, defaults: bool = False
) -> PageLayoutRead:
    """Apply one account's definition before rendering, de-duplication and caching."""
    page = PageLayoutRead.model_validate(layout)
    if not media_type and layout.slug != "home":
        return page
    kind = (media_type or "").upper()
    key = f"library-{kind.lower()}" if kind else "home"
    custom = {} if defaults else display_preferences(viewer, key, "web").get("custom")
    if not isinstance(custom, dict):
        custom = {}
    try:
        sections = personal_sections(key, custom, stored=True)
    except ValueError:
        # A malformed or obsolete preference must never make the page inaccessible.
        sections = None
    if sections is not None:
        page.sections = sections
        return page

    rows = sorted(page.sections, key=lambda row: row.order_index)
    if (
        kind == "GAMES"
        and layout.slug == "home"
        and not any(row.section_type == SectionType.GAME_LAUNCHERS for row in rows)
    ):
        leading = {
            SectionType.HERO_CAROUSEL,
            SectionType.CONTINUE_WATCHING,
            SectionType.LATEST_ITEMS,
        }
        index = next(
            (i for i, row in enumerate(rows) if row.section_type not in leading),
            len(rows),
        )
        rows.insert(
            index,
            PageSectionRead(
                guid=uuid5(page.guid, "game_launchers"),
                section_type=SectionType.GAME_LAUNCHERS,
            ),
        )
    if kind == "MUSIC":
        rows = [row for row in rows if row.section_type != SectionType.TRAILERS]
    if not kind:
        rows = _home_order(rows, custom)
    for i, row in enumerate(rows):
        row.order_index = i
    page.sections = rows
    return page
