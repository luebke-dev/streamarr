"""Visible IGDB editions are one browse result, with independent play targets."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.gaming.services.container_profiles import configured_game_start
from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.shared.age_rating import CatalogLimit, age_filter_clause


def edition_root(identifier: str, parents: dict[str, str]) -> str:
    """An expanded game can itself have editions. Ignore cyclic provider links."""
    current = identifier
    seen: set[str] = set()
    while current in parents:
        if current in seen:
            return identifier
        seen.add(current)
        current = parents[current]
    return current


@dataclass(frozen=True, slots=True)
class Edition:
    guid: UUID
    igdb_id: str
    title: str
    installed: bool
    aliases: str


@dataclass(frozen=True, slots=True)
class GameFamily:
    root: str
    editions: tuple[Edition, ...]

    @property
    def title(self) -> str:
        # Never borrow a title from an inaccessible parent.
        return next(
            (e.title for e in self.editions if e.igdb_id == self.root),
            self.editions[0].title,
        )

    def matches(self, text: str) -> bool:
        query = text.casefold()
        return any(query in e.aliases for e in self.editions)


@dataclass(slots=True)
class GameEditions:
    by_guid: dict[UUID, GameFamily] = field(default_factory=dict)

    def related(self, guids: set[UUID]) -> set[UUID]:
        return guids | {
            version.guid
            for guid in guids
            if (group := self.by_guid.get(guid))
            for version in group.editions
        }

    def preferred(self, guid: UUID) -> UUID:
        family = self.by_guid.get(guid)
        return family.editions[0].guid if family else guid

    def ranked(self, guids: Iterable[UUID]) -> list[UUID]:
        """Resolve editions before limiting while keeping the first family rank."""
        return list(dict.fromkeys(self.preferred(guid) for guid in guids))

    def folded(self) -> set[UUID]:
        return {
            guid
            for guid, group in self.by_guid.items()
            if guid != group.editions[0].guid
        }

    def matching(self, query: str | None) -> set[UUID]:
        if not query:
            return set()
        return {
            guid
            for guid, group in self.by_guid.items()
            if guid == group.editions[0].guid and group.matches(query)
        }

    def label(self, guid: UUID, card: dict) -> None:
        if group := self.by_guid.get(guid):
            card["title"] = group.title
            if "igdb_group" in card:
                card["igdb_group"] = group.root

    def choices(self, guid: UUID) -> list[dict]:
        group = self.by_guid.get(guid)
        if not group:
            return []
        return [
            {
                "guid": edition.guid,
                "title": edition.title,
                "installed": edition.installed,
            }
            for edition in group.editions
        ]


async def game_editions(
    db: AsyncSession,
    max_age: CatalogLimit,
    *,
    offers: set[UUID] | None = None,
    omitted: set[UUID] | None = None,
) -> GameEditions:
    """One bounded projection of related games, independent of the ROM hierarchy.

    Only entries with an assigned IGDB ID participate. Age limits apply before
    picking a preferred edition, searching aliases or deriving a display name.
    """
    parent = MediaItem.extra_data["igdb_edition_of"].as_string()
    child = (
        MediaItem.media_type == MediaType.GAMES,
        MediaItem.parent_guid.is_(None),
        parent.is_not(None),
    )
    parents = select(parent).where(*child).correlate(None)
    external = MediaExternalId.external_id
    query = (
        select(
            MediaItem.guid,
            MediaItem.title,
            MediaItem.original_title,
            MediaItem.extra_data,
            external.label("igdb_id"),
            parent.label("base_id"),
            MediaItem.files.any(MediaFile.file_path != "").label("on_disk"),
        )
        .join(MediaExternalId, MediaExternalId.media_item_guid == MediaItem.guid)
        .where(
            MediaItem.media_type == MediaType.GAMES,
            MediaItem.parent_guid.is_(None),
            MediaExternalId.provider == "igdb",
            or_(parent.is_not(None), external.in_(parents)),
            age_filter_clause(max_age),
        )
    )
    rows = list(await db.execute(query))
    parents_by_id = {row.igdb_id: row.base_id for row in rows if row.base_id}
    groups: dict[str, list[Edition]] = defaultdict(list)
    for row in rows:
        names = (
            row.title,
            row.original_title,
            (row.extra_data or {}).get("igdb_search_names"),
        )
        groups[edition_root(row.igdb_id, parents_by_id)].append(
            Edition(
                guid=row.guid,
                igdb_id=row.igdb_id,
                title=row.title,
                installed=(not omitted or row.guid not in omitted)
                and (row.on_disk or configured_game_start(row)),
                aliases="\n".join(s.casefold() for s in names if isinstance(s, str)),
            )
        )
    result = GameEditions()
    for root, editions in groups.items():
        if len(editions) < 2:
            continue
        editions.sort(
            key=lambda e: (
                not e.installed,
                not (e.installed or (offers and e.guid in offers)),
                e.igdb_id != root,
                e.title.casefold(),
                e.guid,
            )
        )
        family = GameFamily(root, tuple(editions))
        result.by_guid.update((e.guid, family) for e in editions)
    return result
