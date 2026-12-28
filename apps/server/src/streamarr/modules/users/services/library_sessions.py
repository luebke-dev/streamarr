"""Read active devices, game clocks and party seats from their existing owners."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.acquisition.models.media_watch import StreamAccessRequest
from streamarr.modules.admin.services.admin_playbacks import current_players
from streamarr.modules.computing.services import runners
from streamarr.modules.gaming.services import coordinator
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.users.models.group import Group, UserGroupLink
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.library_usage import as_utc
from streamarr.modules.watchparty.models.party import WatchParty, WatchPartyMember
from streamarr.modules.watchparty.services import games
from streamarr.modules.watchparty.services.access import active_party

logger = logging.getLogger(__name__)
# Heartbeats arrive every five seconds. Do not spend unobserved background time.
FRESH = 15


@dataclass(frozen=True)
class Session:
    user: UUID
    media: UUID
    reference: str
    device_id: str | None = None
    device: UUID | None = None
    since: float | None = None
    game: str | None = None
    companion: str | None = None
    party: UUID | None = None
    host: UUID | None = None
    played: int | None = None
    platform: str | None = None
    parked: bool = False


async def restricted_users(db: AsyncSession) -> set[UUID]:
    server = await SettingsService(db).get_many(
        [
            "permissions.parental_max_age",
            "permissions.library_rules",
            "permissions.access_schedules",
            "permissions.max_game_streams",
            "permissions.allowed_libraries",
            "plugin.games.allowed_platforms",
            "permissions.party_join",
        ]
    )
    if (
        server["permissions.parental_max_age"] is not None
        or server["permissions.library_rules"]
        or server["plugin.games.allowed_platforms"]
        or server["permissions.access_schedules"]
        or server["permissions.max_game_streams"] == 0
        or not server["permissions.party_join"]
        or not {"games", "series", "movies", "books", "music"}.issubset(
            server["permissions.allowed_libraries"]
        )
    ):
        return set(await db.scalars(select(User.guid).where(~User.is_superuser)))
    # Every active membership can change library access or streaming rights.
    # Only the permission resolver should decide what a group grants.
    groups = (
        select(UserGroupLink.user_id)
        .join(Group, Group.guid == UserGroupLink.group_id)
        .where(Group.is_active)
    )
    grants = select(StreamAccessRequest.user_guid).where(
        StreamAccessRequest.status.in_(("active", "starting")),
        StreamAccessRequest.media_item_guid.is_not(None),
        StreamAccessRequest.expires_at > datetime.now(UTC),
    )
    return set(
        await db.scalars(
            select(User.guid).where(
                ~User.is_superuser,
                or_(
                    User.is_active.is_(False),
                    User.access_schedules.is_not(None),
                    User.allowed_libraries.is_not(None),
                    User.max_game_streams == 0,
                    User.library_rules.is_not(None),
                    User.parental_max_age.is_not(None),
                    User.party_join.is_(False),
                    User.game_launchers_enabled.is_not(None),
                    User.guid.in_(groups),
                    User.guid.in_(grants),
                ),
            )
        )
    )


async def active_media(
    db: AsyncSession, users: set[UUID], now: datetime
) -> list[Session]:
    sessions = []
    for device, _ in await current_players(db):
        stamp = device.playback_updated_at
        if not (
            device.user_id in users
            and device.current_media_guid
            and device.is_playing
            and stamp
            and 0 <= (now - as_utc(stamp)).total_seconds() <= FRESH
        ):
            continue
        info = device.device_info or {}
        clock = info.get("playback_clock")
        since = clock.get("since") if isinstance(clock, dict) else None
        sessions.append(
            Session(
                user=device.user_id,
                media=device.current_media_guid,
                reference="media:" + str(info.get("playback_ref") or ""),
                device_id=device.device_id,
                device=device.guid,
                since=since if type(since) in (float, int) else None,
            )
        )
    return sessions


def _guid(raw) -> UUID | None:
    try:
        return UUID(str(raw))
    except ValueError:
        return None


async def _guests(db, rows: dict[str, dict], users: set[UUID]) -> list[Session]:
    memberships = await db.execute(
        select(
            WatchParty.guid,
            WatchParty.game_session_id,
            WatchParty.game_host_id,
            WatchParty.media_id,
            WatchPartyMember.user_id,
        )
        .join(WatchPartyMember, WatchPartyMember.party_id == WatchParty.guid)
        .where(
            active_party(),
            WatchParty.game_session_id.in_(rows.keys()),
            WatchPartyMember.is_connected,
            WatchPartyMember.user_id.in_(users),
            WatchPartyMember.user_id != WatchParty.game_host_id,
        )
    )
    result = []
    viewers = {}
    for room, sid, host, media, member in memberships:
        if str(host) != rows[sid]["user_id"] or str(media) != rows[sid]["media_id"]:
            continue
        if sid not in viewers:
            try:
                state = await games.command(host, sid, room, "players")
                viewers[sid] = set(state.get("viewers", []))
            except HTTPException:
                viewers[sid] = set()
        # Lobby membership alone never spends a child's time.
        if str(member) in viewers[sid]:
            result.append(
                Session(
                    member,
                    media,
                    "guest:" + sid,
                    game=sid,
                    host=host,
                    party=room,
                    platform=rows[sid].get("platform"),
                )
            )
    return result


async def active_games(db: AsyncSession, users: set[UUID]) -> list[Session]:
    try:
        rows = await coordinator.monitored_sessions(str(UUID(int=0)), timing=True)
    except runners.Unavailable:
        logger.debug("No game host available for library usage")
        return []
    result = []
    playing = {}
    for row in rows:
        owner = _guid(row["user_id"])
        media = _guid(row.get("media_id"))
        if not owner or not media:
            continue
        sid = row["session_id"]
        parked = row.get("parked", not row["devices"])
        if not parked:
            playing[sid] = row
        if owner not in users:
            continue
        result.append(
            Session(
                owner,
                media,
                "game:" + sid,
                game=sid,
                parked=parked,
                played=row.get("play_seconds"),
                platform=row.get("platform"),
            )
        )
        companion = row.get("companion") or {}
        guid = _guid(companion.get("guid"))
        if not parked and guid and companion.get("playback_id"):
            result.append(
                Session(
                    owner,
                    guid,
                    "media:" + str(companion.get("encoder_ref") or ""),
                    game=sid,
                    companion=companion["playback_id"],
                )
            )
    if playing:
        result.extend(await _guests(db, playing, users))
    return result
