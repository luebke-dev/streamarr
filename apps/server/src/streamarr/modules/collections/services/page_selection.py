"""Allocate titles in page order, allowing only the hero to overlap Continue."""

from collections.abc import Iterable, Iterator
from typing import Any
from uuid import UUID

from streamarr.modules.collections.models.page_layout import SectionType
from streamarr.modules.collections.schemas.page_layout import (
    PageLayoutRead,
    PageSectionRead,
)
from streamarr.modules.libraries.services.catalog_availability import media_card
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.playback.services.viewing_history import ViewingHistoryService

_CONTENT_TYPES = {
    "MOVIES": "movie",
    "SHOWS": "episode",
    "GAMES": "game",
    "BOOKS": "book",
    "MUSIC": "music",
}


def selection_order(layout: PageLayoutRead) -> list[PageSectionRead]:
    """Reserve Continue first, then assign titles in the viewer's visible order."""
    return sorted(
        layout.sections,
        key=lambda row: (
            row.section_type != SectionType.CONTINUE_WATCHING,
            row.order_index,
        ),
    )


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
