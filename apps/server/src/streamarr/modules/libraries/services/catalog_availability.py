"""Read-only inventory for Home and library rows. Never enqueue a release search here."""

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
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

from streamarr.modules.acquisition.services.policy import instant_categories
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.gaming.services.container_profiles import catalog_game_starts
from streamarr.modules.gaming.services.game_editions import GameEditions, game_editions
from streamarr.modules.gaming.services.game_releases import game_release_targets
from streamarr.modules.libraries.services.library_filters import MediaFilters
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import (
    AvailabilityStatus,
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaType,
    usable_release,
)
from streamarr.shared.age_rating import CatalogLimit, age_filter_clause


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
        self,
        db: AsyncSession,
        cards: Iterable[dict[str, Any]],
        *,
        include_unavailable: bool = False,
    ) -> None:
        """Stamp the returned cards without changing ORM data or creating per-card lookups."""
        by_guid: dict[UUID, list[dict[str, Any]]] = {}
        for entry in cards:
            guid, item = media_card(entry)
            if guid:
                by_guid.setdefault(guid, []).append(item)
        if not by_guid:
            return
        # Ordinary browse rows are already guaranteed to have at least one source.
        offers = self.offers if include_unavailable else literal(True)
        inventory = select(MediaItem.guid, self.local, offers).where(
            media_ids(db, set(by_guid))
        )
        for guid, local, downloadable in await db.execute(inventory):
            status = AvailabilityStatus.UNKNOWN
            if local:
                status = AvailabilityStatus.AVAILABLE
            elif downloadable:
                status = AvailabilityStatus.DOWNLOADABLE
            for item in by_guid[guid]:
                item["availability_status"] = status.value
                self.editions.label(guid, item)

    def missing_favorites(
        self,
        user_guid: UUID | None,
        max_age: CatalogLimit,
        allowed: list[MediaType] | None,
    ) -> ColumnElement[bool]:
        """Match a viewer's favorites once, even when only some children are installed."""
        from streamarr.modules.collections.services.favorite_scope import (
            favorite_ids,
            subtree,
        )

        if user_guid is None:
            return false()
        # Catalog dates are stored as naive UTC. A dated album can contain undated
        # songs. Do not flag unaired episodes or a future album's tracks.
        visibility = [
            age_filter_clause(max_age),
            or_(
                MediaItem.release_date <= datetime.now(UTC).replace(tzinfo=None),
                MediaItem.release_date.is_(None)
                & (MediaItem.media_type != MediaType.EPISODES),
            ),
        ]
        if allowed is not None:
            visibility.append(MediaItem.media_type.in_(allowed))
        tree = subtree(MediaItem.guid.in_(favorite_ids(user_guid)), *visibility)
        missing = (
            select(tree.c.origin)
            .join(MediaItem, MediaItem.guid == tree.c.guid)
            .where(
                MediaItem.media_type.in_(
                    (
                        MediaType.MOVIES,
                        MediaType.EPISODES,
                        MediaType.SONGS,
                        MediaType.GAMES,
                        MediaType.BOOKS,
                        MediaType.AUDIOBOOK_CHAPTERS,
                    )
                ),
                ~self.local,
            )
            .correlate(None)
        )
        return MediaItem.guid.in_(missing)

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
    max_age: CatalogLimit,
    media_type: str | None = None,
    *,
    include_parents: bool = True,
    downloads: tuple[frozenset[str], set[str]] | None = None,
) -> BrowseSources:
    """Resolve the sources once per layout, before ranking, pagination and counts.

    File rows are the scanner's inventory. Opening a page neither stats the
    whole NAS nor treats a provider ID or the imported status as a download.
    """
    category = category_for(media_type)
    kinds = [t for t in MediaType if not category or category_for(t) == category]
    link_types, instant = downloads or await download_sources(db)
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
    on_disk = MediaItem.files.any(MediaFile.file_path != "")
    if MediaType.GAMES in kinds:
        starts, omitted = await catalog_game_starts(db)
        local_ids.update(starts)
        if omitted:
            on_disk = on_disk & ~media_ids(db, omitted)
        if "GAMES" in instant:
            linked_ids.update(
                await game_release_targets(db, link_types, installed=on_disk)
            )
        if include_parents:
            editions = await game_editions(
                db, max_age, offers=linked_ids, omitted=omitted
            )
    return BrowseSources(
        editions=editions,
        local=or_(on_disk, media_ids(db, local_ids)),
        offers=or_(
            MediaItem.media_type.in_(downloadable)
            & MediaItem.releases.any(usable_release(link_types)),
            media_ids(db, linked_ids),
        ),
    )


async def bind_availability(
    db: AsyncSession,
    filters: MediaFilters,
    *,
    sources: BrowseSources | None = None,
    with_facets: bool = False,
) -> BrowseSources | None:
    """Resolve inventory once before copying the filters to rows, counts and facets."""
    mode = filters.pop("availability", None)
    max_age = filters.get("max_age")
    layout = sources is not None
    if sources is None:
        if mode not in {"ready", "local", "releases", "none", "missing_favorites"}:
            return None
        kind = filters.get("media_type")
        if isinstance(kind, tuple):
            categories = {category_for(k) for k in kind}
            kind = kind[0] if len(categories) == 1 else None
        sources = await browse_sources(db, max_age, None if with_facets else kind)

    if mode == "missing_favorites":
        condition = sources.missing_favorites(
            filters.get("user_guid"), max_age, filters.get("allowed_media_types")
        )
        if layout:
            condition = condition & sources.condition()
    else:
        # A saved page rule may narrow the available catalog, never invert it.
        condition = sources.condition("ready" if layout and mode == "none" else mode)
    current = filters.get("catalog_filter")
    filters["catalog_filter"] = condition if current is None else current & condition
    return sources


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
    from streamarr.modules.media.services.media_access import catalog_limit

    if sources is None:
        sources = await browse_sources(db, catalog_limit(user, permissions))
    return (await visible_catalog(db, user, permissions)) & sources.condition()
