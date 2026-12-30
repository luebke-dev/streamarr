"""Shared MediaItem ancestry for favorite membership, monitoring and retention."""

from uuid import UUID

from sqlalchemy import literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.collections.models.list import List, ListItem, ListType
from streamarr.modules.media.models.media import MediaItem

_MAX_DEPTH = 4  # A root, season/album and episode/song, plus one nested level.


def subtree(root_filter, *visibility):
    tree = (
        select(
            MediaItem.guid,
            MediaItem.parent_guid,
            literal_column("1").label("depth"),
            MediaItem.guid.label("origin"),
        )
        .where(root_filter, *visibility)
        .cte(recursive=True)
    )
    child = (
        select(
            MediaItem.guid,
            MediaItem.parent_guid,
            tree.c.depth + 1,
            tree.c.origin,
        )
        .join(tree, MediaItem.parent_guid == tree.c.guid)
        .where(tree.c.depth < _MAX_DEPTH, *visibility)
    )
    return tree.union_all(child)


def lineage(items):
    tree = (
        select(
            MediaItem.guid.label("origin"),
            MediaItem.guid.label("node"),
            MediaItem.parent_guid,
            literal_column("1").label("depth"),
        )
        .where(MediaItem.guid.in_(items))
        .cte(recursive=True)
    )
    parent = (
        select(
            tree.c.origin,
            MediaItem.guid,
            MediaItem.parent_guid,
            tree.c.depth + 1,
        )
        .join(tree, MediaItem.guid == tree.c.parent_guid)
        .where(tree.c.depth < _MAX_DEPTH)
    )
    return tree.union_all(parent)


def active_favorites():
    return (
        List.list_type == ListType.FAVORITES,
        List.is_active.is_(True),
        List.deleted_at.is_(None),
    )


def favorite_ids(owner_guid: UUID | None = None):
    query = (
        select(ListItem.item_guid)
        .join(List, List.guid == ListItem.list_guid)
        .where(*active_favorites())
    )
    return query if owner_guid is None else query.where(List.owner_guid == owner_guid)


def favorite_owners(items: set[UUID]):
    """Actual list membership, even while the asynchronous monitor catches up."""
    return (
        select(List.owner_guid)
        .join(ListItem, ListItem.list_guid == List.guid)
        .where(*active_favorites(), ListItem.item_guid.in_(items))
        .distinct()
    )


def has_favorite(owner_guid: UUID, item_guid: UUID):
    """SQL expression for a current favorite, including inside a locked file query."""
    return favorite_ids(owner_guid).where(ListItem.item_guid == item_guid).exists()


async def lock_lineage(db: AsyncSession, items: set[UUID]) -> set[UUID]:
    """Serialize different users and the cleanup worker on the same media rows."""
    tree = lineage(items)
    rows = await db.scalars(
        select(MediaItem.guid)
        .where(MediaItem.guid.in_(select(tree.c.node)))
        .order_by(MediaItem.guid)
        .with_for_update()
    )
    return set(rows)


async def protected_items(
    db: AsyncSession,
    items: set[UUID],
    *,
    favorites: bool = True,
    monitored: bool = True,
) -> set[UUID]:
    if not items:
        return set()
    tree = lineage(items)
    protected: set[UUID] = set()
    if favorites:
        selected = favorite_ids()
        protected.update(
            await db.scalars(select(tree.c.origin).where(tree.c.node.in_(selected)))
        )
    if monitored:
        protected.update(
            await db.scalars(
                select(tree.c.origin)
                .join(MediaItem, MediaItem.guid == tree.c.node)
                .where(MediaItem.monitored.is_(True))
            )
        )
    return protected
