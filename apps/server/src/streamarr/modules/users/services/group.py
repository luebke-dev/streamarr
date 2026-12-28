import logging
import uuid
from typing import Literal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.users.models.group import Group, UserGroupLink
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import (
    GroupCreate,
    GroupRead,
    GroupUpdate,
    UserPermissions,
    UserWithGroups,
)
from streamarr.modules.users.schemas.library_rules import PARTY_RIGHTS, REQUEST_RIGHTS
from streamarr.modules.users.services.library_rules import validate_titles

logger = logging.getLogger(__name__)

GroupSort = Literal["name", "member_count", "is_active"]


VIDEO_QUALITY_RANKS = {"sd": 1, "hd": 2, "fhd": 3, "uhd": 4}
AUDIO_QUALITY_RANKS = {"lossy": 1, "lossless": 2}

# Periods used for users without groups. An unlimited group retains the
# historical 60-minute placeholder period.
RATE_PERIODS = {
    "indexer_api_requests": 60,
    "indexer_downloads": 1440,
    "playback": 1440,
    "offline_download": 1440,
    "prefetch": 1440,
    "on_demand_fetch": 1440,
}


def quality_allowed(requested: str, maximum: str | None, ranks: dict[str, int]) -> bool:
    return (
        maximum is not None
        and requested in ranks
        and ranks[requested] <= ranks.get(maximum, 0)
    )


def _highest_quality(qualities, ranks: dict[str, int]) -> str | None:
    return max(
        (q for q in qualities if q in ranks), key=ranks.__getitem__, default=None
    )


def rate_windows(candidates: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Keep simultaneous limits, dropping any covered by a longer, tighter window."""
    kept: list[tuple[int, int]] = []
    for count, minutes in sorted(set(candidates), key=lambda p: (-p[1], p[0])):
        if not kept or kept[-1][0] > count:
            kept.append((count, minutes))
    if kept and kept[-1][0] == 0:
        return kept[-1:]
    return sorted(kept, key=lambda p: p[0] / p[1])


def _group_rates(groups: list[Group]) -> dict:
    """Keep the original limit and period of the lowest per-minute rate."""
    extra: dict[str, list[tuple[int, int]]] = {}
    rates: dict = {"additional_rate_limits": extra}
    for name, period in RATE_PERIODS.items():
        limit_key, period_key = f"{name}_limit", f"{name}_period_minutes"
        candidates = []
        for group in groups:
            limit = getattr(group, limit_key)
            if limit is None:
                continue
            minutes = getattr(group, period_key)
            # Old invalid periods must not turn a restricted action into an unlimited one.
            candidates.append(
                (limit, minutes) if minutes and minutes > 0 else (0, period)
            )
        windows = rate_windows(candidates)
        if len(windows) > 1:
            extra[name] = windows[1:]
        rates[limit_key], rates[period_key] = (
            windows[0] if windows else (None, 60) if groups else (0, period)
        )
    return rates


def _right_sources(groups: list[Group]) -> dict[str, list[str]]:
    origins = {}
    for name in (
        REQUEST_RIGHTS
        + PARTY_RIGHTS
        + ("game_launchers_enabled", "remote_access_enabled")
    ):
        choices = [getattr(group, name) for group in groups]
        decisive = name in REQUEST_RIGHTS or (
            name == "game_launchers_enabled" and False not in choices
        )
        matching = [g.name for g in groups if getattr(g, name) is decisive]
        origins[name] = matching or [
            g.name for g in groups if getattr(g, name) is not None
        ]
    return origins


class GroupService:
    """Service for managing user groups and permissions"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_group(self, group_data: GroupCreate) -> Group:
        """Create a new group"""
        await validate_titles(self.db, group_data.library_rules)
        group = Group(**group_data.model_dump())
        self.db.add(group)
        await self.db.commit()
        await self.db.refresh(group)
        logger.info("Created group %s (%s)", group.guid, group.name)
        return group

    async def get_group(self, group_id: uuid.UUID) -> Group | None:
        """Get a group by ID"""
        result = await self.db.execute(select(Group).where(Group.guid == group_id))
        return result.scalar_one_or_none()

    async def get_group_by_name(self, name: str) -> Group | None:
        """Get a group by name"""
        result = await self.db.execute(select(Group).where(Group.name == name))
        return result.scalar_one_or_none()

    @staticmethod
    def _group_query(include_inactive: bool):
        query = select(Group)
        return query if include_inactive else query.where(Group.is_active)

    async def list_groups(
        self, skip: int = 0, limit: int = 100, include_inactive: bool = False
    ) -> list[Group]:
        """List groups for consumers that don't need member counts."""
        query = self._group_query(include_inactive).order_by(Group.name, Group.guid)
        return list(await self.db.scalars(query.offset(skip).limit(limit)))

    async def update_group(
        self, group_id: uuid.UUID, group_data: GroupUpdate
    ) -> Group | None:
        """Update a group"""
        group = await self.get_group(group_id)
        if not group:
            logger.warning("Group %s not found for update", group_id)
            return None

        # Update only provided fields
        await validate_titles(self.db, group_data.library_rules)
        update_data = group_data.model_dump(exclude_unset=True)
        if update_data.get("mcp_enabled") is None:
            update_data.pop("mcp_enabled", None)
        for field, value in update_data.items():
            setattr(group, field, value)

        await self.db.commit()
        await self.db.refresh(group)
        logger.info("Updated group %s (%s)", group.guid, group.name)
        return group

    async def delete_group(self, group_id: uuid.UUID) -> bool:
        """Delete a group and all its user links"""
        group = await self.get_group(group_id)
        if not group:
            logger.warning("Group %s not found for deletion", group_id)
            return False

        logger.info("Deleted group %s (%s)", group.guid, group.name)
        await self.db.delete(group)
        await self.db.commit()
        return True

    async def get_group_member_count(self, group_id: uuid.UUID) -> int:
        """Get the number of users in a group"""
        result = await self.db.execute(
            select(func.count(UserGroupLink.guid)).where(
                UserGroupLink.group_id == group_id
            )
        )
        return result.scalar_one()

    async def add_user_to_group(
        self, user_id: uuid.UUID, group_id: uuid.UUID
    ) -> UserGroupLink | None:
        """Add a user to a group"""
        # Check if link already exists
        result = await self.db.execute(
            select(UserGroupLink)
            .where(UserGroupLink.user_id == user_id)
            .where(UserGroupLink.group_id == group_id)
        )
        existing = result.scalar_one_or_none()
        if existing:
            logger.debug("User %s already in group %s", user_id, group_id)
            return existing

        # Create new link
        link = UserGroupLink(user_id=user_id, group_id=group_id)
        self.db.add(link)
        await self.db.commit()
        await self.db.refresh(link)
        logger.info("Added user %s to group %s", user_id, group_id)
        return link

    async def add_users_to_group(
        self, user_ids: list[uuid.UUID], group_id: uuid.UUID
    ) -> int:
        """Bulk-add users to a group, skipping any that are already members.

        Returns the number of links newly created.
        """
        if not user_ids:
            return 0

        existing_result = await self.db.execute(
            select(UserGroupLink.user_id).where(
                UserGroupLink.group_id == group_id,
                UserGroupLink.user_id.in_(user_ids),
            )
        )
        existing_user_ids = {row[0] for row in existing_result.all()}

        new_links = [
            UserGroupLink(user_id=uid, group_id=group_id)
            for uid in user_ids
            if uid not in existing_user_ids
        ]
        if not new_links:
            return 0

        self.db.add_all(new_links)
        await self.db.commit()
        return len(new_links)

    async def remove_user_from_group(
        self, user_id: uuid.UUID, group_id: uuid.UUID
    ) -> bool:
        """Remove a user from a group"""
        result = await self.db.execute(
            delete(UserGroupLink)
            .where(UserGroupLink.user_id == user_id)
            .where(UserGroupLink.group_id == group_id)
        )
        await self.db.commit()
        removed = result.rowcount > 0
        if removed:
            logger.info("Removed user %s from group %s", user_id, group_id)
        else:
            logger.warning(
                "User %s not found in group %s for removal", user_id, group_id
            )
        return removed

    async def get_user_groups(self, user_id: uuid.UUID) -> list[Group]:
        """Get all groups a user belongs to"""
        result = await self.db.execute(
            select(Group)
            .join(UserGroupLink)
            .where(UserGroupLink.user_id == user_id)
            .where(Group.is_active)
            .order_by(Group.name)
        )
        return list(result.scalars().all())

    async def get_group_members(self, group_id: uuid.UUID) -> list[User]:
        """Get all users in a group"""
        result = await self.db.execute(
            select(User)
            .join(UserGroupLink)
            .where(UserGroupLink.group_id == group_id)
            .where(User.is_active)
            .order_by(User.email)
        )
        return list(result.scalars().all())

    async def compute_user_permissions(self, user_id: uuid.UUID) -> UserPermissions:
        """Merge active groups before personal overrides and global caps are applied."""
        groups = await self.get_user_groups(user_id)
        libraries = {lib for group in groups for lib in group.allowed_libraries or []}
        return UserPermissions.model_validate(
            {
                "user_id": user_id,
                "allowed_libraries": sorted(libraries),
                "max_video_quality": _highest_quality(
                    (g.max_video_quality for g in groups), VIDEO_QUALITY_RANKS
                ),
                "max_audio_quality": _highest_quality(
                    (g.max_audio_quality for g in groups), AUDIO_QUALITY_RANKS
                ),
                "max_concurrent_streams": max(
                    (g.max_concurrent_streams for g in groups), default=0
                ),
                "max_game_streams": max(
                    (g.max_game_streams for g in groups), default=0
                ),
                "max_concurrent_transcodings": max(
                    (g.max_concurrent_transcodings for g in groups), default=0
                ),
                "favorites_permanent": any(g.favorites_permanent for g in groups),
                "remote_access_enabled": all(
                    g.remote_access_enabled is not False for g in groups
                ),
                "game_launchers_enabled": any(
                    g.game_launchers_enabled is True for g in groups
                )
                and all(g.game_launchers_enabled is not False for g in groups),
                "group_schedules": [
                    g.access_schedules for g in groups if g.access_schedules
                ],
                # A single active group can block MCP even if another allows it.
                "mcp_enabled": all(g.mcp_enabled is True for g in groups),
                "access_schedules": [],
                "access_schedule_active": True,
                "group_names": [g.name for g in groups],
                # Requests need a grant. For existing party features, any
                # explicit group restriction wins unless the account overrides it.
                **{
                    name: any(getattr(g, name) is True for g in groups)
                    for name in REQUEST_RIGHTS
                },
                **{
                    name: all(getattr(g, name) is not False for g in groups)
                    for name in PARTY_RIGHTS
                },
                "right_sources": _right_sources(groups),
                "rule_sources": [
                    {
                        "group": g.name,
                        "parental_max_age": g.parental_max_age,
                        "rules": g.library_rules or {},
                    }
                    for g in groups
                    if g.parental_max_age is not None or g.library_rules
                ],
                **_group_rates(groups),
            }
        )

    async def list_groups_with_count(
        self,
        skip: int = 0,
        limit: int = 100,
        include_inactive: bool = False,
        *,
        search: str = "",
        order_by: GroupSort = "name",
        order_desc: bool = False,
    ) -> list[GroupRead]:
        """Sort by the actual member count across pages without loading the members."""
        count = (
            select(func.count())
            .select_from(UserGroupLink)
            .where(UserGroupLink.group_id == Group.guid)
            .correlate(Group)
            .scalar_subquery()
            .label("member_count")
        )
        query = self._group_query(include_inactive).add_columns(count)
        if term := search.strip():
            query = query.where(
                Group.name.icontains(term, autoescape=True)
                | Group.description.icontains(term, autoescape=True)
            )
        field = {
            "name": func.lower(Group.name),
            "member_count": count,
            "is_active": Group.is_active,
        }[order_by]
        order = field.desc() if order_desc else field.asc()
        rows = await self.db.execute(
            query.order_by(order, Group.name, Group.guid).offset(skip).limit(limit)
        )
        return [GroupRead(**group.__dict__, member_count=n) for group, n in rows]

    async def get_group_read_with_count(self, group_id: uuid.UUID) -> GroupRead | None:
        """Get a group as GroupRead with member count, or None if not found."""
        group = await self.get_group(group_id)
        if not group:
            return None
        member_count = await self.get_group_member_count(group.guid)
        return GroupRead(**group.__dict__, member_count=member_count)

    async def get_user_by_id(self, user_id: uuid.UUID) -> User | None:
        """Get a user by ID."""
        result = await self.db.execute(select(User).where(User.guid == user_id))
        return result.scalar_one_or_none()

    async def get_user_with_groups(self, user_id: uuid.UUID) -> UserWithGroups | None:
        """Get a user with their group assignments. Returns None if user not found."""
        user = await self.get_user_by_id(user_id)
        if not user:
            return None

        groups = await self.get_user_groups(user_id)
        group_ids = [group.guid for group in groups]

        return UserWithGroups(
            user_id=user.guid,
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            group_ids=group_ids,
        )

    async def check_library_access(self, user_id: uuid.UUID, library_type: str) -> bool:
        """Check if user has access to a specific library"""
        permissions = await self.compute_user_permissions(user_id)
        return library_type in permissions.allowed_libraries

    async def check_video_quality_access(
        self, user_id: uuid.UUID, requested_quality: str
    ) -> bool:
        """Check if user can access a specific video quality"""
        permissions = await self.compute_user_permissions(user_id)
        return quality_allowed(
            requested_quality, permissions.max_video_quality, VIDEO_QUALITY_RANKS
        )

    async def check_audio_quality_access(
        self, user_id: uuid.UUID, requested_quality: str
    ) -> bool:
        """Check if user can access a specific audio quality"""
        permissions = await self.compute_user_permissions(user_id)
        return quality_allowed(
            requested_quality, permissions.max_audio_quality, AUDIO_QUALITY_RANKS
        )

    async def check_transcoding_allowed(
        self, user_id: uuid.UUID, concurrent_count: int = 1
    ) -> bool:
        """Check if user is allowed to use transcoding with specified concurrent sessions"""
        permissions = await self.compute_user_permissions(user_id)
        return concurrent_count <= permissions.max_concurrent_transcodings
