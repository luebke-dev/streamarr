"""Allocate each catalog ID to the first visible section of a single page."""

from collections.abc import Iterable, Iterator
from typing import Any
from uuid import UUID

from streamarr.modules.collections.models.page_layout import (
    PageLayout,
    PageSection,
    SectionType,
)
from streamarr.modules.libraries.services.catalog_availability import media_card
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.playback.services.viewing_history import ViewingHistoryService
from streamarr.modules.users.services.user import display_preferences

_CONTENT_TYPES = {
    "MOVIES": "movie",
    "SHOWS": "episode",
    "GAMES": "game",
    "BOOKS": "book",
    "MUSIC": "music",
}


def home_preferences(viewer) -> tuple[list[str], list[str]]:
    """Quasar shares the web display preferences across all three clients."""
    custom = display_preferences(viewer, "home", "web").get("custom")

    def ids(name: str) -> list[str]:
        values = custom.get(name) if isinstance(custom, dict) else None
        return (
            [v for v in values if isinstance(v, str)]
            if isinstance(values, list)
            else []
        )

    return ids("order"), ids("hidden")


def selection_order(
    layout: PageLayout, media_type: str | None, viewer
) -> Iterator[tuple[PageSection, bool]]:
    """Reserve Continue first, but leave the editor's saved order untouched."""
    order, hidden = (
        home_preferences(viewer)
        if not media_type and layout.slug == "home"
        else ([], [])
    )
    ranks = {guid: index for index, guid in enumerate(order)}
    omitted = set(hidden)

    def priority(section: PageSection):
        return (
            section.section_type != SectionType.CONTINUE_WATCHING,
            ranks.get(str(section.guid), len(ranks)),
            section.order_index,
        )

    for section in sorted(layout.sections or [], key=priority):
        yield section, str(section.guid) in omitted


async def continue_ids(
    db, section, media_type, viewer, permissions, catalog_filter
) -> set[UUID]:
    """The live row reads progress separately. Never put progress into the layout cache."""
    kind = (section.config or {}).get("content_type") or _CONTENT_TYPES.get(
        category_for(media_type) or ""
    )
    targets = await ViewingHistoryService(db).continue_targets(
        viewer, permissions, kind, catalog_filter=catalog_filter
    )
    # A track represents its album or artist. An episode represents its show.
    return {guid for item in targets for guid in (item.guid, item.context_guid) if guid}


def section_cards(section: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield from section.get("rendered_items") or ()
    for key in ("rendered_prefix_lists", "rendered_genres"):
        for group in section.get(key) or ():
            yield from group.get("items") or ()


def card_ids(cards: Iterable[dict[str, Any]]) -> Iterator[UUID]:
    for card in cards:
        guid, _ = media_card(card)
        if guid:
            yield guid


def trim_mixed_lists(groups: list[dict[str, Any]], limit: int) -> None:
    """The client interleaves each source's first item, then each second item, etc."""
    lengths = [0] * len(groups)
    for rank in range(limit):
        for i, group in enumerate(groups):
            if limit and rank < len(group["items"]):
                lengths[i] += 1
                limit -= 1
        if not limit:
            break
    for group, length in zip(groups, lengths, strict=True):
        del group["items"][length:]
