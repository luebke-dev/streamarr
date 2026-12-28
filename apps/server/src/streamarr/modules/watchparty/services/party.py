"""Service for group watch sessions."""

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.users.models.user import User
from streamarr.modules.watchparty.models.party import WatchParty, WatchPartyMember
from streamarr.modules.watchparty.schemas.party import (
    PlaybackSync,
    WatchPartyAdminResponse,
    WatchPartyCreate,
    WatchPartyDirectory,
    WatchPartyListResponse,
    WatchPartyMemberResponse,
    WatchPartyResponse,
    WatchPartyUpdate,
)
from streamarr.modules.watchparty.services import games
from streamarr.modules.watchparty.services.access import (
    active_party,
    connected_member,
    discoverable,
    participating,
    party_viewer,
    playable_party,
    require_party,
    set_party_media,
)

logger = logging.getLogger(__name__)


class WatchPartyService:
    """Service for managing group watch sessions."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_session(
        self, user_id: uuid.UUID, data: WatchPartyCreate
    ) -> WatchPartyResponse:
        """
        Create a new group session.

        Args:
            user_id: ID of the user creating the session
            data: Session creation data

        Returns:
            Created session information
        """
        _, permissions = await party_viewer(self.db, user_id)
        require_party(permissions, create=True)
        session = WatchParty(
            owner_id=user_id,
            name=data.name,
            allow_control=data.allow_control,
            game_mode=data.game_mode,
        )
        if data.media_id is not None:
            await set_party_media(self.db, session, user_id, data.media_id)
        self.db.add(session)
        await self.db.flush()

        # Add owner as first member and host
        member = WatchPartyMember(
            party_id=session.guid,
            user_id=user_id,
            is_host=True,
        )
        self.db.add(member)
        await self.db.commit()
        await self.db.refresh(session, ["members"])

        logger.info("Created group session %s for user %s", session.guid, user_id)

        return await self._session_to_response(session)

    async def join_session(
        self,
        user_id: uuid.UUID,
        party_code: str | None = None,
        *,
        party_id: uuid.UUID | None = None,
    ) -> WatchPartyResponse:
        """Recheck visibility on every join, even if the group was just listed."""
        if (party_id is None) == (party_code is None):
            raise ValueError("Provide either party_id or party_code")
        stmt = (
            select(WatchParty)
            .where(active_party(), await playable_party(self.db, user_id))
            .options(selectinload(WatchParty.members))
            .with_for_update(of=WatchParty)
        )
        if party_code is not None:
            stmt = stmt.where(WatchParty.party_code == party_code.upper())
        else:
            friends_only = await SettingsService(self.db).is_friends_enabled()
            stmt = stmt.where(
                WatchParty.guid == party_id, discoverable(user_id, friends_only)
            )
        result = await self.db.execute(stmt)
        session = result.scalar_one_or_none()

        if not session:
            raise ValueError("Session not found or expired")

        # Check if already a member
        existing_member = next(
            (m for m in session.members if m.user_id == user_id), None
        )
        if existing_member:
            if existing_member.is_connected:
                if party_id is not None:
                    return await self._session_to_response(session)
                raise ValueError("You are already in this session")
            # Rejoin - mark as connected again
            existing_member.is_connected = True
            existing_member.left_at = None
            existing_member.last_heartbeat = datetime.now(UTC)
            await self.db.commit()
            await self.db.refresh(session, ["members"])
            logger.info("User %s rejoined session %s", user_id, session.guid)
            return await self._session_to_response(session)

        # Add new member
        member = WatchPartyMember(
            party_id=session.guid,
            user_id=user_id,
            is_host=False,
        )
        self.db.add(member)
        await self.db.commit()
        await self.db.refresh(session, ["members"])

        logger.info("User %s joined session %s", user_id, session.guid)

        return await self._session_to_response(session)

    async def leave_session(self, user_id: uuid.UUID, party_id: uuid.UUID):
        """
        Leave a session.

        Args:
            user_id: ID of the user leaving
            party_id: ID of the session to leave
        """
        # Serialize departure with a concurrent controller reservation.
        room = (
            await self.db.execute(
                select(WatchParty.game_host_id, WatchParty.game_session_id)
                .where(WatchParty.guid == party_id)
                .with_for_update(of=WatchParty)
            )
        ).one_or_none()
        stmt = select(WatchPartyMember).where(
            WatchPartyMember.party_id == party_id,
            WatchPartyMember.user_id == user_id,
        )
        result = await self.db.execute(stmt)
        member = result.scalar_one_or_none()

        if member:
            member.is_connected = False
            member.left_at = datetime.now(UTC)
            await self.db.commit()

            logger.info("User %s left session %s", user_id, party_id)

            # If owner left, end the session
            if member.is_host:
                await self.end_session(party_id)
            elif room and room.game_session_id:
                await games.depart(
                    self.db, party_id, room.game_host_id, room.game_session_id, user_id
                )

    async def kick_member(
        self, party_id: uuid.UUID, host_id: uuid.UUID, target_user_id: uuid.UUID
    ):
        """
        Remove a member from the session (host only).

        Args:
            party_id: ID of the session
            host_id: ID of the host performing the kick
            target_user_id: ID of the user to kick

        Raises:
            ValueError: If session not found, user not host, or target not found
        """
        stmt = (
            select(WatchParty)
            .where(
                WatchParty.guid == party_id,
                active_party(),
                await playable_party(self.db, host_id),
            )
            .with_for_update(of=WatchParty)
            .options(selectinload(WatchParty.members))
        )
        result = await self.db.execute(stmt)
        session = result.scalar_one_or_none()

        if not session:
            raise ValueError("Session not found or inactive")

        if session.owner_id != host_id:
            raise ValueError("Only the host can remove members")

        target_member = next(
            (m for m in session.members if m.user_id == target_user_id), None
        )
        if not target_member:
            raise ValueError("Member not found in session")

        if target_member.is_host:
            raise ValueError("Cannot remove the host")

        game_session_id = session.game_session_id
        game_host_id = session.game_host_id
        target_member.is_connected = False
        target_member.left_at = datetime.now(UTC)
        await self.db.commit()

        await games.depart(
            self.db, party_id, game_host_id, game_session_id, target_user_id
        )
        logger.info(
            "Host %s kicked user %s from session %s", host_id, target_user_id, party_id
        )

    async def end_session(self, party_id: uuid.UUID, host_id: uuid.UUID | None = None):
        """
        End a session. If host_id is provided, validates ownership.

        Args:
            party_id: ID of the session to end
            host_id: If provided, validates that this user is the host

        Raises:
            ValueError: If session not found or user is not the host
        """
        stmt = (
            select(WatchParty)
            .where(WatchParty.guid == party_id)
            .with_for_update(of=WatchParty)
        )
        result = await self.db.execute(stmt)
        session = result.scalar_one_or_none()

        if not session:
            raise ValueError("Session not found")

        if host_id is not None and session.owner_id != host_id:
            raise ValueError("Only the host can end the session")

        owner, game = session.game_host_id, session.game_session_id
        session.is_active = False
        session.ended_at = datetime.now(UTC)
        await self.db.commit()

        await games.revoke(party_id, owner, game)
        logger.info("Ended session %s", party_id)

    async def update_session(
        self, party_id: uuid.UUID, host_id: uuid.UUID, data: WatchPartyUpdate
    ) -> WatchPartyResponse:
        """
        Update session settings (host only).

        Args:
            party_id: ID of the session
            host_id: ID of the user performing the update
            data: Update data

        Returns:
            Updated session information

        Raises:
            ValueError: If session not found or user is not host
        """
        stmt = (
            select(WatchParty)
            .where(
                WatchParty.guid == party_id,
                active_party(),
                await playable_party(self.db, host_id),
            )
            .with_for_update(of=WatchParty)
            .options(selectinload(WatchParty.members))
        )
        result = await self.db.execute(stmt)
        session = result.scalar_one_or_none()

        if not session:
            raise ValueError("Session not found")

        if session.owner_id != host_id:
            raise ValueError("Only the host can update the session")

        if data.game_mode is not None and data.game_mode != session.game_mode:
            if session.game_session_id:
                raise ValueError(
                    "Choose the controller layout before launching the game"
                )
            session.game_mode = data.game_mode

        # Update fields if provided
        if data.name is not None:
            session.name = data.name
        if data.allow_control is not None and session.media_type != "game":
            session.allow_control = data.allow_control

        if data.media_id is not None and data.media_id != session.media_id:
            if session.game_session_id:
                raise ValueError("End the shared game before changing titles")
            await set_party_media(self.db, session, host_id, data.media_id)
            session.current_time = 0
            session.is_playing = False
            session.last_sync_at = datetime.now(UTC)

        await self.db.commit()
        await self.db.refresh(session, ["members"])

        logger.info("Updated session %s", party_id)

        return await self._session_to_response(session)

    async def sync_playback(
        self, party_id: uuid.UUID, user_id: uuid.UUID, sync_data: PlaybackSync
    ) -> WatchPartyResponse:
        """
        Update playback state for a session.

        Args:
            party_id: ID of the session
            user_id: ID of the user sending the update
            sync_data: Playback state data

        Returns:
            Updated session information

        Raises:
            ValueError: If session not found or user not authorized
        """
        stmt = (
            select(WatchParty)
            .where(
                WatchParty.guid == party_id,
                active_party(),
                await playable_party(self.db, user_id),
            )
            .options(selectinload(WatchParty.members))
        )
        result = await self.db.execute(stmt)
        session = result.scalar_one_or_none()

        if not session:
            raise ValueError("Session not found or inactive")

        # Check if user is a member
        member = next((m for m in session.members if m.user_id == user_id), None)
        if not member or not member.is_connected:
            raise ValueError("You are not a member of this session")

        # Check if user has control permission
        if session.media_type == "game":
            raise ValueError("Game parties use controller input")
        if not session.allow_control and not member.is_host:
            raise ValueError("Only the host can control playback")

        # Update session state
        session.current_time = sync_data.current_time
        session.is_playing = sync_data.is_playing
        session.playback_rate = sync_data.playback_rate
        session.last_sync_at = datetime.now(UTC)

        # Update member position
        member.last_position = sync_data.current_time
        member.last_heartbeat = datetime.now(UTC)

        await self.db.commit()
        await self.db.refresh(session, ["members"])

        return await self._session_to_response(session)

    async def get_session(
        self, party_id: uuid.UUID, user_id: uuid.UUID
    ) -> WatchPartyResponse | None:
        stmt = (
            select(WatchParty)
            .where(
                WatchParty.guid == party_id,
                active_party(),
                await playable_party(self.db, user_id),
            )
            .options(selectinload(WatchParty.members))
        )
        session = await self.db.scalar(stmt)
        if session is None:
            return None
        if session.owner_id != user_id and not any(
            m.user_id == user_id and m.is_connected for m in session.members
        ):
            raise ValueError("You are not a member of this session")
        result = await self._session_to_response(session)
        await games.populate_controllers(result)
        return result

    async def directory(self, user_id: uuid.UUID) -> WatchPartyDirectory:
        """List eligible parties in one projection without loading secrets or rosters."""
        friends_only = await SettingsService(self.db).is_friends_enabled()
        connected = (
            select(func.count(WatchPartyMember.guid))
            .where(
                WatchPartyMember.party_id == WatchParty.guid,
                WatchPartyMember.is_connected,
            )
            .scalar_subquery()
        )
        stmt = (
            select(
                WatchParty.guid,
                WatchParty.name,
                User.first_name.label("owner_name"),
                MediaItem.title.label("media_title"),
                WatchParty.media_type,
                connected.label("member_count"),
                (WatchParty.owner_id == user_id).label("is_owner"),
                participating(user_id).label("is_member"),
                WatchParty.created_at,
            )
            .select_from(WatchParty)
            .join(User, User.guid == WatchParty.owner_id)
            .outerjoin(MediaItem, MediaItem.guid == WatchParty.media_id)
            .where(
                active_party(),
                await playable_party(self.db, user_id),
                discoverable(user_id, friends_only),
            )
            .order_by(WatchParty.created_at.desc(), WatchParty.guid)
        )
        rows = (await self.db.execute(stmt)).mappings()
        return WatchPartyDirectory(
            friends_only=friends_only,
            parties=[WatchPartyListResponse.model_validate(row) for row in rows],
        )

    async def heartbeat(self, party_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """Only renew a connected membership while the title remains accessible."""
        room = (
            await self.db.execute(
                select(
                    WatchParty.game_host_id,
                    WatchParty.game_session_id,
                    (await playable_party(self.db, user_id)).label("allowed"),
                ).where(
                    WatchParty.guid == party_id,
                    active_party(),
                    participating(user_id),
                )
            )
        ).one_or_none()
        if not room:
            return False
        if not room.allowed:
            # Stop the input path on the first denied heartbeat. The short
            # Coordinator lease is the fallback during a network failure.
            if room.game_session_id:
                await games.depart(
                    self.db, party_id, room.game_host_id, room.game_session_id, user_id
                )
            return False
        renewed = await self.db.scalar(
            update(WatchPartyMember)
            .where(
                WatchPartyMember.party_id == party_id,
                connected_member(user_id),
            )
            .values(last_heartbeat=datetime.now(UTC))
            .returning(WatchPartyMember.guid)
        )
        await self.db.commit()
        if renewed is not None and room.game_session_id:
            return await games.keep_alive(
                self.db, party_id, room.game_host_id, room.game_session_id, user_id
            )
        return renewed is not None

    async def _session_to_response(self, session: WatchParty) -> WatchPartyResponse:
        """Convert session model to response schema."""
        # Batch-fetch user info for all members in one query
        user_ids = [m.user_id for m in session.members]
        if user_ids:
            stmt = select(User).where(User.guid.in_(user_ids))
            result = await self.db.execute(stmt)
            users = {u.guid: u for u in result.scalars().all()}
        else:
            users = {}

        members = []
        for m in session.members:
            user = users.get(m.user_id)
            username = f"{user.first_name} {user.last_name}" if user else "Unknown"
            members.append(
                WatchPartyMemberResponse(
                    guid=m.guid,
                    user_id=m.user_id,
                    username=username,
                    is_host=m.is_host,
                    is_connected=m.is_connected,
                    last_position=m.last_position,
                    last_heartbeat=m.last_heartbeat,
                    joined_at=m.joined_at,
                )
            )

        # Compute adjusted position for late joiners
        adjusted_time = session.current_time
        if session.is_playing and session.last_sync_at:
            last_sync = session.last_sync_at
            if last_sync.tzinfo is None:
                last_sync = last_sync.replace(tzinfo=UTC)
            elapsed = (datetime.now(UTC) - last_sync).total_seconds()
            if elapsed > 0:
                adjusted_time += elapsed * session.playback_rate

        return WatchPartyResponse(
            guid=session.guid,
            party_code=session.party_code,
            name=session.name,
            owner_id=session.owner_id,
            media_id=session.media_id,
            media_type=session.media_type,
            game_session_id=session.game_session_id,
            game_host_id=session.game_host_id,
            game_mode=session.game_mode,
            media_title=session.media_title,
            current_time=session.current_time,
            adjusted_current_time=adjusted_time,
            is_playing=session.is_playing,
            playback_rate=session.playback_rate,
            last_sync_at=session.last_sync_at,
            is_active=session.is_active,
            allow_control=session.allow_control,
            created_at=session.created_at,
            expires_at=session.expires_at,
            members=members,
        )

    async def get_all_active_sessions(self) -> list[WatchPartyAdminResponse]:
        """
        Get all active watch parties (admin only).

        Returns:
            List of all active watch parties with details
        """
        stmt = (
            select(WatchParty)
            .where(
                active_party(),
            )
            .options(
                selectinload(WatchParty.members),
                selectinload(WatchParty.owner),
            )
            .order_by(WatchParty.created_at.desc())
        )
        result = await self.db.execute(stmt)
        sessions = result.scalars().all()

        return [
            WatchPartyAdminResponse(
                guid=s.guid,
                party_code=s.party_code,
                name=s.name,
                owner_name=f"{s.owner.first_name} {s.owner.last_name}",
                media_title=s.media_title,
                member_count=len(s.members),
                connected_count=sum(1 for m in s.members if m.is_connected),
                is_active=s.is_active,
                allow_control=s.allow_control,
                created_at=s.created_at,
                expires_at=s.expires_at,
            )
            for s in sessions
        ]

    async def admin_end_session(self, party_id: uuid.UUID):
        """End a group and revoke its controllers as an authorized administrator."""
        await self.end_session(party_id)
