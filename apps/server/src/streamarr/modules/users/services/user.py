"""
User Service

Handles all user-related business logic and database operations.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from streamarr.modules.auth.security.jwt_handler import jwt_handler
from streamarr.modules.auth.security.password import validate_password_strength
from streamarr.modules.auth.security.token_revocation import revoke_user_refresh_tokens
from streamarr.modules.playback.services.viewing_history import ViewingHistoryService
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.user import UserCreate, UserUpdate
from streamarr.modules.users.services.avatar import encode_avatar

logger = logging.getLogger(__name__)

UserSort = Literal[
    "created_at", "first_name", "last_name", "email", "is_active", "is_superuser"
]


def user_matches(term: str) -> ColumnElement[bool]:
    """Match names and email addresses literally in account directories."""
    return (
        (User.first_name + " " + User.last_name).icontains(term, autoescape=True)
        | User.email.icontains(term, autoescape=True)
        | User.preferred_username.icontains(term, autoescape=True)
    )


def display_preference_key(preference_id: str, client: str) -> str:
    return f"{client}:{preference_id}"


def display_preferences(user, preference_id: str, client: str) -> dict:
    preferences = getattr(user, "display_preferences", None) or {}
    raw = preferences.get(display_preference_key(preference_id, client))
    return raw if isinstance(raw, dict) else {}


class UserService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_users(
        self,
        *,
        skip: int = 0,
        limit: int = 50,
        search: str = "",
        order_by: UserSort = "created_at",
        order_desc: bool = True,
    ) -> list[User]:
        """Filter before paging, with a stable tie breaker for equal names and dates."""
        statement = select(User)
        if term := search.strip():
            statement = statement.where(user_matches(term))
        field = {
            "created_at": User.created_at,
            "first_name": func.lower(User.first_name),
            "last_name": func.lower(User.last_name),
            "email": func.lower(User.email),
            "is_active": User.is_active,
            "is_superuser": User.is_superuser,
        }[order_by]
        order = field.desc() if order_desc else field.asc()
        result = await self.db.scalars(
            statement.order_by(order, User.guid).offset(skip).limit(limit)
        )
        return list(result)

    async def get_by_guid(
        self, user_guid: uuid.UUID, *, for_update: bool = False
    ) -> User | None:
        """Fetch a single user by GUID, or None if not found."""
        stmt = select(User).where(User.guid == user_guid)
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def create_user(self, user_create: UserCreate) -> User:
        """Create a new user, hashing the password if provided."""
        user_data = user_create.model_dump(exclude={"password"})

        if user_create.password:
            user_data["hashed_password"] = await jwt_handler.hash_password_async(
                user_create.password
            )

        db_user = User(**user_data)
        self.db.add(db_user)
        await self.db.commit()
        await self.db.refresh(db_user)
        logger.info("Created user %s (%s)", db_user.guid, db_user.email)
        return db_user

    async def _protect_last_admin(self, user: User) -> None:
        """Serialize removals in a consistent order, including concurrent demotions."""
        admins = (
            await self.db.execute(
                select(
                    User.guid,
                    (User.hashed_password.is_not(None) | User.oidc_sub.is_not(None)),
                )
                .where(User.is_active, User.is_superuser)
                .order_by(User.guid)
                .with_for_update()
            )
        ).all()
        if any(guid == user.guid for guid, _ in admins) and not any(
            guid != user.guid and can_sign_in for guid, can_sign_in in admins
        ):
            raise HTTPException(
                409, "Keep at least one active administrator who can sign in"
            )

    async def update_user(self, user: User, user_update: UserUpdate) -> User:
        """Apply partial updates to an existing user model and persist."""
        update_data = user_update.model_dump(exclude_unset=True)
        if "avatar" in update_data:
            avatar = update_data.pop("avatar")
            # An empty string records an explicit choice of initials for an
            # OIDC account, distinct from a missing provider picture.
            if avatar is None:
                update_data["picture"] = "" if user.oidc_sub else None
            else:
                update_data["picture"] = await asyncio.to_thread(encode_avatar, avatar)
        for flag in ("is_active", "is_superuser"):
            if flag in update_data and update_data[flag] is None:
                raise HTTPException(422, "Account flags must be booleans")
        if (
            update_data.get("is_active") is False
            or update_data.get("is_superuser") is False
        ):
            await self._protect_last_admin(user)
        if update_data.get("is_active") is False:
            user.token_valid_after = datetime.now(UTC)

        address = update_data.pop("email", user.email)
        if not address:
            raise HTTPException(422, "Email required")
        if address.lower() != user.email.lower():
            if user.oidc_sub:
                raise HTTPException(400, "OIDC users cannot change their email address")
            from streamarr.modules.auth.services.auth import AuthService

            if not await AuthService(self.db).request_email_change(user, address):
                raise HTTPException(503, "Unable to deliver the confirmation email")
        for field, value in update_data.items():
            if hasattr(user, field):
                setattr(user, field, value)

        await self.db.commit()
        await self.db.refresh(user)
        logger.info("Updated user %s, fields: %s", user.guid, list(update_data.keys()))
        return user

    async def delete_user(self, user: User) -> None:
        """Delete a user from the database."""
        await self._protect_last_admin(user)
        await self.db.delete(user)
        await self.db.commit()

    async def change_password(self, user: User, new_password: str) -> None:
        """Apply the same policy and account-wide revocation to changes and resets."""
        validate_password_strength(new_password)
        user.pending_email_change_id = None
        user.hashed_password = await jwt_handler.hash_password_async(new_password)
        user.token_valid_after = datetime.now(UTC)
        await self.db.commit()
        await revoke_user_refresh_tokens(user.guid)
        logger.info("Changed password for user %s", user.guid)

    async def update_language_settings(self, user: User, update_data: dict) -> User:
        """Update language-related fields on the user."""
        for field, value in update_data.items():
            if hasattr(user, field):
                setattr(user, field, value)
        await self.db.commit()
        await self.db.refresh(user)
        logger.info("Updated language settings for user %s", user.guid)
        return user

    async def update_codec_settings(self, user: User, codec_data: dict) -> User:
        """Merge codec settings into quality_preferences and persist."""
        qp = dict(user.quality_preferences or {})
        qp.update(codec_data)
        user.quality_preferences = qp
        await self.db.commit()
        await self.db.refresh(user)
        return user

    async def update_playback_preferences(self, user: User, prefs_data: dict) -> User:
        """Keep independent music and video settings when either editor saves."""
        user.playback_preferences = {**(user.playback_preferences or {}), **prefs_data}
        await self.db.commit()
        await self.db.refresh(user)
        logger.info("Updated playback preferences for user %s", user.guid)
        return user

    async def update_gaming_preferences(self, user: User, prefs_data: dict) -> User:
        """Merge gaming_preferences on the user and persist."""
        # Concurrent clients may acknowledge different launchers or update
        # their controller layout. Merge with the current row, not a stale copy.
        await self.db.refresh(user, ["gaming_preferences"], with_for_update=True)
        existing = user.gaming_preferences or {}
        merged = {**existing, **prefs_data}
        if "launcher_acknowledgements" in prefs_data:
            merged["launcher_acknowledgements"] = sorted(
                set(existing.get("launcher_acknowledgements", ()))
                | set(prefs_data["launcher_acknowledgements"])
            )
        user.gaming_preferences = merged
        await self.db.commit()
        await self.db.refresh(user)
        logger.info("Updated gaming preferences for user %s", user.guid)
        return user

    async def update_display_preferences(
        self, user: User, preference_key: str, prefs_data: dict
    ) -> User:
        """Update one display-preference entry and persist."""
        merged = dict(user.display_preferences or {})
        merged[preference_key] = prefs_data
        user.display_preferences = merged
        await self.db.commit()
        await self.db.refresh(user)
        logger.info(
            "Updated display preferences for user %s key %s",
            user.guid,
            preference_key,
        )
        return user

    async def update_permission_overrides(self, user: User, overrides: dict) -> User:
        """Apply permission override fields to user and persist."""
        if user.is_superuser and (
            overrides.get("parental_max_age") is not None
            or overrides.get("library_rules")
        ):
            from fastapi import HTTPException

            raise HTTPException(400, "Administrators have unrestricted access")
        for field, value in overrides.items():
            setattr(user, field, value)
        await self.db.commit()
        await self.db.refresh(user)
        logger.info(
            "Updated permission overrides for user %s, fields: %s",
            user.guid,
            list(overrides.keys()),
        )
        return user

    async def get_user_stats(self, user_guid: uuid.UUID) -> dict:
        """Use the same playback and episode definitions as the personal history."""
        return await ViewingHistoryService(self.db).get_stats(user_guid)
