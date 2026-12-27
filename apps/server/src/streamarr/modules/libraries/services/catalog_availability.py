"""Read-only inventory for Home and library rows. Never enqueue a release search here."""

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    and_,
    any_,
    bindparam,
    false,
    literal,
    or_,
    select,
    union_all,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.services.acquisition import instant_categories
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.gaming.services.container_profiles import configured_game_start
from streamarr.modules.gaming.services.game_editions import GameEditions, game_editions
from streamarr.modules.gaming.services.game_releases import game_release_targets
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaType,
    usable_release,
)
from streamarr.shared.age_rating import age_filter_clause


def media_card(entry: dict[str, Any]) -> tuple[UUID | None, dict[str, Any]]:
    item = entry.get("media_item") or entry  # Trailers wrap their media item.
    guid = item.get("guid") or item.get("id")
    return UUID(str(guid)) if guid else None, item


@dataclass(frozen=True)
class BrowseSources:
    local: ColumnElement[bool]
    offers: ColumnElement[bool]
    remaining: ColumnElement[bool] | None = None
    editions: GameEditions = field(default_factory=GameEditions)

    def grouped(self, db: AsyncSession) -> "BrowseSources":
        """Fold the catalogue only. Continue still refers to the actual running edition."""
        hidden = self.editions.folded()
        return self.restricted_to(~media_ids(db, hidden)) if hidden else self

    def excluding(self, db: AsyncSession, used: set[UUID]) -> "BrowseSources":
        """Restrict the next query before it sorts and limits its results."""
        if not used:
            return self
        return self.restricted_to(~media_ids(db, self.editions.related(used)))

    def restricted_to(self, condition: ColumnElement[bool]) -> "BrowseSources":
        return replace(
            self,
            remaining=condition
            if self.remaining is None
            else self.remaining & condition,
        )

    async def label_cards(
        self, db: AsyncSession, cards: Iterable[dict[str, Any]]
    ) -> None:
        """Stamp the returned cards without changing ORM data or creating per-card lookups."""
        by_guid: dict[UUID, list[dict[str, Any]]] = {}
        for entry in cards:
            guid, item = media_card(entry)
            if guid:
                by_guid.setdefault(guid, []).append(item)
        if not by_guid:
            return
        local = set(
            await db.scalars(
                select(MediaItem.guid).where(media_ids(db, set(by_guid)), self.local)
            )
        )
        for guid, items in by_guid.items():
            status = (
                AvailabilityStatus.AVAILABLE
                if guid in local
                else AvailabilityStatus.DOWNLOADABLE
            )
            for item in items:
                item["availability_status"] = status.value
                self.editions.label(guid, item)

    def condition(self, mode: str | None = None) -> ColumnElement[bool]:
        if mode == "local":
            match = self.local
        elif mode == "releases":
            match = self.offers & ~self.local
        elif mode == "none":
            match = ~(self.local | self.offers)
        else:
            match = self.local | self.offers
        return match if self.remaining is None else match & self.remaining


def media_ids(db: AsyncSession, values: set[UUID]) -> ColumnElement[bool]:
    if not values:
        return false()
    if db.get_bind().dialect.name == "postgresql":
        # One array parameter even in libraries with tens of thousands of albums.
        ids = bindparam(None, list(values), type_=ARRAY(MediaItem.guid.type))
        return MediaItem.guid == any_(ids)
    return MediaItem.guid.in_(values)


async def _parent_sources(db, files, offers, kinds, max_age):
    """Only carry evidence from accessible children, including nested seasons and albums."""
    leaves = union_all(
        files.add_columns(literal(True).label("local")),
        offers.add_columns(literal(False).label("local")),
    ).subquery()
    # Many episodes can share a season. Pass each parent up the tree just
    # once per source kind. UNION also bounds cycles in malformed imports.
    visible = (
        MediaItem.parent_guid.is_not(None),
        MediaItem.media_type.in_(kinds),
        age_filter_clause(max_age),
    )
    parents = (
        select(MediaItem.parent_guid.label("guid"), leaves.c.local)
        .join(leaves, leaves.c.media_item_guid == MediaItem.guid)
        .where(*visible)
        .distinct()
        .cte(recursive=True)
    )
    parents = parents.union(
        select(MediaItem.parent_guid, parents.c.local)
        .join(parents, parents.c.guid == MediaItem.guid)
        .where(*visible)
    )
    local, linked = set(), set()
    for guid, on_disk in await db.execute(select(parents)):
        (local if on_disk else linked).add(guid)
    return local, linked


async def download_sources(db: AsyncSession) -> tuple[frozenset[str], set[str]]:
    """Transports and on-demand libraries shared by row selection and poster badges."""
    clients = await DownloaderService(db).get_models()
    link_types = DownloaderService.supported_link_types(clients)
    return link_types, await instant_categories(db) if link_types else set()


async def browse_sources(
    db: AsyncSession,
    max_age: int | None,
    media_type: str | None = None,
    *,
    include_parents: bool = True,
) -> BrowseSources:
    """Resolve the sources once per layout, before ranking, pagination and counts.

    File rows are the scanner's inventory. Opening a page neither stats the
    whole NAS nor treats a provider ID or the imported status as a download.
    """
    category = category_for(media_type)
    kinds = [t for t in MediaType if not category or category_for(t) == category]
    link_types, instant = await download_sources(db)
    downloadable = [
        k for k in kinds if k != MediaType.GAMES and category_for(k) in instant
    ]
    files = (
        select(MediaFile.media_item_guid)
        .where(MediaFile.file_path != "")
        .correlate(None)
    )
    offers = (
        select(MediaRelease.media_item_guid)
        .join(MediaItem, MediaItem.guid == MediaRelease.media_item_guid)
        .where(MediaItem.media_type.in_(downloadable), usable_release(link_types))
        .correlate(None)
    )
    local_ids: set[UUID] = set()
    linked_ids: set[UUID] = set()
    if include_parents and category != "MOVIES":
        local_ids, linked_ids = await _parent_sources(db, files, offers, kinds, max_age)
    editions = GameEditions()
    if MediaType.GAMES in kinds:
        games = select(MediaItem.guid, MediaItem.extra_data).where(
            MediaItem.media_type == MediaType.GAMES,
            MediaItem.extra_data.is_not(None),
            ~MediaItem.files.any(MediaFile.file_path != ""),
        )
        local_ids.update(
            row.guid for row in await db.execute(games) if configured_game_start(row)
        )
        if "GAMES" in instant:
            linked_ids.update(await game_release_targets(db, link_types))
        if include_parents:
            editions = await game_editions(db, max_age, offers=linked_ids)
    return BrowseSources(
        editions=editions,
        local=or_(
            MediaItem.files.any(MediaFile.file_path != ""), media_ids(db, local_ids)
        ),
        offers=or_(
            MediaItem.media_type.in_(downloadable)
            & MediaItem.releases.any(usable_release(link_types)),
            media_ids(db, linked_ids),
        ),
    )


async def visible_catalog(db, user, permissions=None) -> ColumnElement[bool]:
    """The viewer's library and age restrictions, independent of file availability."""
    from streamarr.modules.libraries.services.library import LibraryService
    from streamarr.modules.media.services.media_visibility import visibility_conditions
    from streamarr.modules.users.services.permission import PermissionService

    if permissions is None and not user.is_superuser:
        permissions = await PermissionService(db).resolve_user_permissions(user.guid)
    conditions = visibility_conditions(user, permissions, None)
    if disabled := await LibraryService(db).get_disabled_media_types():
        conditions.append(MediaItem.media_type.not_in(disabled))
    return and_(*conditions)


async def catalog_condition(
    db, user, permissions=None, *, sources: BrowseSources | None = None
) -> ColumnElement[bool]:
    """Apply both access and inventory checks to independently loaded rows."""
    from streamarr.modules.media.services.media_access import max_age_for_user

    if sources is None:
        sources = await browse_sources(db, max_age_for_user(user))
    return (await visible_catalog(db, user, permissions)) & sources.condition()
