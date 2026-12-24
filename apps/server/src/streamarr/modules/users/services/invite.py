"""
Invite Service

This service handles all invite-related operations for user invitations.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

from streamarr.core.config import settings
from streamarr.modules.auth.security.jwt_handler import jwt_handler
from streamarr.modules.users.models.invite import Invite
from streamarr.modules.users.schemas.invite import InviteCreate, InviteUpdate
from streamarr.modules.users.services.user import user_matches

logger = logging.getLogger(__name__)

InviteSort = Literal["created_at", "expires_at", "current_uses", "description"]


def _expiry_window(expires_at: datetime, now: datetime) -> timedelta:
    remaining = expires_at - now
    maximum = settings.invites.max_expiry_hours
    if remaining <= timedelta(0):
        raise ValueError("An invite must expire in the future")
    if remaining > timedelta(hours=maximum):
        raise ValueError(f"Expiry time cannot exceed {maximum} hours")
    return remaining


class InviteService:
    """Service for managing user invitations"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create(
        self,
        invite_create: InviteCreate,
        created_by_user_id: UUID,
        token: str,
        expires_at: datetime,
    ) -> Invite:
        """Create a new invite"""
        db_invite = Invite(
            created_by_user_id=created_by_user_id,
            token=token,
            expires_at=expires_at,
            description=invite_create.description,
            max_uses=invite_create.max_uses,
        )
        self.db.add(db_invite)
        await self.db.commit()
        await self.db.refresh(db_invite)
        return db_invite

    async def create_invite_with_token(
        self,
        invite_create: InviteCreate,
        created_by_user_id: UUID,
    ) -> Invite:
        """
        Create an invite with auto-generated JWT token and computed expiry.

        Handles expiry calculation from either expires_at or expiry_hours,
        validates against max_expiry_hours, and generates the JWT token.

        Returns:
            The created Invite.

        Raises:
            ValueError: If expiry_hours exceeds the configured maximum.
        """
        now = datetime.now(UTC)
        if invite_create.expires_at and invite_create.expiry_hours is not None:
            raise ValueError("Choose either an expiry date or a lifetime")
        if invite_create.expires_at:
            expires_at = invite_create.expires_at.astimezone(UTC)
        else:
            hours = invite_create.expiry_hours or settings.invites.default_expiry_hours
            expires_at = now + timedelta(hours=hours)
        remaining = _expiry_window(expires_at, now)

        token_data = {
            "created_by_user_id": str(created_by_user_id),
            "expires_at": expires_at.isoformat(),
        }
        token = jwt_handler.create_invite_token(token_data, remaining)

        invite = await self.create(
            invite_create=invite_create,
            created_by_user_id=created_by_user_id,
            token=token,
            expires_at=expires_at,
        )
        logger.info(
            "Created invite %s by user %s, expires %s, max_uses=%d",
            invite.guid, created_by_user_id, expires_at, invite.max_uses,
        )
        return invite

    async def get_by_id(self, invite_id: UUID) -> Invite | None:
        """Get invite by ID"""
        result = await self.db.execute(
            select(Invite)
            .options(selectinload(Invite.created_by), selectinload(Invite.used_by))
            .where(Invite.guid == invite_id)
        )
        return result.scalar_one_or_none()

    async def get_by_token(self, token: str) -> Invite | None:
        """Get invite by token"""
        result = await self.db.execute(
            select(Invite)
            .options(selectinload(Invite.created_by), selectinload(Invite.used_by))
            .where(Invite.token == token)
        )
        return result.scalar_one_or_none()

    async def get_valid_by_token(self, token: str) -> Invite | None:
        """Get valid (active, not expired, not fully used) invite by token"""
        now = datetime.now(UTC)
        result = await self.db.execute(
            select(Invite)
            .options(selectinload(Invite.created_by), selectinload(Invite.used_by))
            .where(
                and_(
                    Invite.token == token,
                    Invite.is_active,
                    Invite.expires_at > now,
                    Invite.current_uses < Invite.max_uses,
                )
            )
        )
        return result.scalar_one_or_none()

    async def get_by_user(
        self, user_id: UUID, skip: int = 0, limit: int = 100
    ) -> list[Invite]:
        """Get invites created by a user"""
        result = await self.db.execute(
            select(Invite)
            .options(selectinload(Invite.used_by))
            .where(Invite.created_by_user_id == user_id)
            .order_by(Invite.created_at.desc())
            .offset(skip)
            .limit(limit)
        )
        return list(result.scalars().all())

    async def get_by_user_paginated(
        self, user_id: UUID, skip: int = 0, limit: int = 100, *, activity_only: bool = False
    ) -> tuple[list[Invite], int]:
        """Get invites created by a user with total count"""
        # Get total count
        count_result = await self.db.execute(
            select(func.count(Invite.guid)).where(Invite.created_by_user_id == user_id)
        )
        total = count_result.scalar() or 0

        query = select(Invite)
        if activity_only:
            query = query.options(defer(Invite.token, raiseload=True))
        else:
            query = query.options(selectinload(Invite.created_by), selectinload(Invite.used_by))
        result = await self.db.execute(
            query.where(Invite.created_by_user_id == user_id)
            .order_by(Invite.created_at.desc(), Invite.guid.desc())
            .offset(skip)
            .limit(limit)
        )
        invites = list(result.scalars().all())

        return invites, total

    async def get_all(
        self, skip: int = 0, limit: int = 100, include_expired: bool = False
    ) -> list[Invite]:
        """Get all invites"""
        query = select(Invite).options(
            selectinload(Invite.created_by), selectinload(Invite.used_by)
        )

        if not include_expired:
            now = datetime.now(UTC)
            query = query.where(Invite.expires_at > now)

        query = query.order_by(Invite.created_at.desc()).offset(skip).limit(limit)

        result = await self.db.execute(query)
        return list(result.scalars().all())

    async def get_all_paginated(
        self,
        skip: int = 0,
        limit: int = 100,
        include_expired: bool = False,
        *,
        search: str = "",
        order_by: InviteSort = "created_at",
        order_desc: bool = True,
    ) -> tuple[list[Invite], int]:
        """Filter the administrator directory before counting and paging."""
        query = select(Invite)
        if not include_expired:
            query = query.where(Invite.expires_at > datetime.now(UTC))
        if term := search.strip():
            account = user_matches(term)
            query = query.where(
                Invite.description.icontains(term, autoescape=True)
                | Invite.created_by.has(account)
                | Invite.used_by.has(account)
            )
        total = await self.db.scalar(query.with_only_columns(func.count(Invite.guid)))
        field = {
            "created_at": Invite.created_at,
            "expires_at": Invite.expires_at,
            "current_uses": Invite.current_uses,
            "description": func.lower(Invite.description),
        }[order_by]
        order = field.desc() if order_desc else field.asc()
        invites = await self.db.scalars(
            query.options(selectinload(Invite.created_by), selectinload(Invite.used_by))
            .order_by(order, Invite.guid)
            .offset(skip)
            .limit(limit)
        )
        return list(invites), total or 0

    async def update(
        self, invite_id: UUID, invite_update: InviteUpdate
    ) -> Invite | None:
        """Limit changes by the original signed validity and actual redemption count."""
        result = await self.db.execute(
            select(Invite).where(Invite.guid == invite_id).with_for_update().execution_options(populate_existing=True)
        )
        db_invite = result.scalar_one_or_none()

        if not db_invite:
            return None

        update_data = invite_update.model_dump(exclude_unset=True)
        if any(update_data[k] is None for k in ("expires_at", "max_uses", "is_active") if k in update_data):
            raise ValueError("Invite limits cannot be removed")
        if "expires_at" in update_data:
            expiry = update_data["expires_at"].astimezone(UTC)
            _expiry_window(expiry, datetime.now(UTC))
            existing = db_invite.expires_at
            if existing.tzinfo is None:
                existing = existing.replace(tzinfo=UTC)
            if expiry > existing:
                raise ValueError("Create a new invite to extend its lifetime")
            update_data["expires_at"] = expiry
        if "max_uses" in update_data and update_data["max_uses"] < db_invite.current_uses:
            raise ValueError("Limit cannot be lower than the number of redemptions")
        for field, value in update_data.items():
            setattr(db_invite, field, value)

        await self.db.commit()
        await self.db.refresh(db_invite)
        return db_invite

    async def use_invite(self, invite_id: UUID, used_by_user_id: UUID) -> Invite | None:
        """
        Atomically consume one use of an invite.

        The increment is performed as a single guarded UPDATE so two concurrent
        redemptions of the same limited-use invite cannot both succeed: the
        ``current_uses < max_uses`` guard is re-evaluated under the row lock, so
        the loser sees ``rowcount == 0`` and is rejected. Returns ``None`` when
        the invite is missing, inactive, expired, or already exhausted.
        """
        now = datetime.now(UTC)
        result = await self.db.execute(
            update(Invite)
            .where(
                Invite.guid == invite_id,
                Invite.is_active,
                Invite.expires_at > now,
                Invite.current_uses < Invite.max_uses,
            )
            .values(current_uses=Invite.current_uses + 1)
        )

        if result.rowcount == 0:
            # Lost the race / invalid / exhausted — nothing was consumed.
            await self.db.rollback()
            logger.info("Invite %s could not be consumed (invalid or exhausted)", invite_id)
            return None

        # Reload the freshly-incremented row to finalise usage metadata.
        reload_result = await self.db.execute(
            select(Invite).where(Invite.guid == invite_id)
        )
        db_invite = reload_result.scalar_one_or_none()
        if db_invite is None:
            await self.db.rollback()
            return None

        if used_by_user_id is not None:
            db_invite.used_by_user_id = used_by_user_id

        # If this was the last use, mark as used
        if db_invite.current_uses >= db_invite.max_uses:
            db_invite.is_used = True
            db_invite.used_at = datetime.now(UTC)
            logger.info("Invite %s fully consumed (%d/%d uses)", invite_id, db_invite.current_uses, db_invite.max_uses)
        else:
            logger.info("Invite %s used by user %s (%d/%d uses)", invite_id, used_by_user_id, db_invite.current_uses, db_invite.max_uses)

        await self.db.commit()
        await self.db.refresh(db_invite)
        return db_invite

    async def deactivate(self, invite_id: UUID) -> Invite | None:
        """Deactivate an invite (prevents further usage)"""
        result = await self.db.execute(select(Invite).where(Invite.guid == invite_id))
        db_invite = result.scalar_one_or_none()

        if not db_invite:
            return None

        db_invite.is_active = False
        await self.db.commit()
        await self.db.refresh(db_invite)
        return db_invite

    async def delete(self, invite_id: UUID) -> bool:
        """Delete an invite"""
        result = await self.db.execute(select(Invite).where(Invite.guid == invite_id))
        db_invite = result.scalar_one_or_none()

        if not db_invite:
            return False

        await self.db.delete(db_invite)
        await self.db.commit()
        return True

    async def cleanup_expired(self) -> int:
        """
        Delete expired invites.

        Returns the number of invites deleted.
        """
        now = datetime.now(UTC)
        result = await self.db.execute(
            delete(Invite).where(Invite.expires_at < now)
        )
        await self.db.commit()
        count = result.rowcount
        if count > 0:
            logger.info("Cleaned up %d expired invites", count)
        return count
