"""Permission Service - Central permission resolver with Global > Group > User-Override priority."""

import logging
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.gaming.services.game_offerings import SETTING as GAME_PLATFORMS
from streamarr.modules.gaming.services.game_offerings import (
    configured_platforms,
    platform_permissions,
)
from streamarr.modules.libraries.types.categories import (
    MEDIA_TYPE_TO_LIBRARY as MEDIA_TYPE_TO_LIBRARY,
)
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.group import EffectivePermissions, UserPermissions
from streamarr.modules.users.services.group import (
    AUDIO_QUALITY_RANKS,
    RATE_PERIODS,
    VIDEO_QUALITY_RANKS,
    GroupService,
    quality_allowed,
    rate_windows,
)
from streamarr.modules.users.services.library_rules import resolve_library_access
from streamarr.modules.users.services.server_permissions import server_permissions

logger = logging.getLogger(__name__)

# Mapping from library names used in groups to plugin setting keys
LIBRARY_TO_PLUGIN = {
    "movies": "movies",
    "series": "shows",
    "games": "games",
    "books": "books",
    "music": "music",
}


def _account_hours(sources: list[list[dict] | None]) -> tuple[list[dict], bool]:
    """Intersect login hours independently of library-specific playback clocks."""
    hours = None
    for schedules in sources:
        if not schedules:
            continue
        selected = {
            (row["day_of_week"], h)
            for row in schedules
            if isinstance(row, dict) and "day_of_week" in row
            for h in range(row.get("start_hour", 0), row.get("end_hour", 24))
        }
        hours = selected if hours is None else hours & selected
    if hours is None:
        return [], True
    days = (
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    )
    now = datetime.now()
    windows: list[dict] = []
    for day in days:
        for h in range(24):
            if (day, h) not in hours:
                continue
            if (
                windows
                and windows[-1]["day_of_week"] == day
                and windows[-1]["end_hour"] == h
            ):
                windows[-1]["end_hour"] = h + 1
            else:
                windows.append({"day_of_week": day, "start_hour": h, "end_hour": h + 1})
    return windows, (days[now.weekday()], now.hour) in hours


def _rate_limits(user: User, group_perms: UserPermissions, global_perms: dict) -> dict:
    """Keep the server cap alongside an account or inherited group rate."""
    rates: dict = {}
    extra = {}
    for name, default in RATE_PERIODS.items():
        limit, period = f"{name}_limit", f"{name}_period_minutes"
        minutes = global_perms[period] or default
        candidates = []
        if global_perms[limit] is not None:
            candidates.append((global_perms[limit], minutes))
        if getattr(user, limit) is not None:
            candidates.append((getattr(user, limit), getattr(user, period) or minutes))
        elif group_perms.group_names and getattr(group_perms, limit) is not None:
            candidates.append(
                (getattr(group_perms, limit), getattr(group_perms, period))
            )
            candidates.extend(group_perms.additional_rate_limits.get(name, []))
        windows = rate_windows(candidates)
        if name == "offline_download":
            # The device list also has an active-copy ceiling.
            windows.sort()
        rates[limit], rates[period] = windows[0] if windows else (None, minutes)
        if len(windows) > 1:
            extra[name] = windows[1:]
    rates["additional_rate_limits"] = extra
    return rates


class PermissionService:
    """Resolves effective permissions: Global > Group > User-Override."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.settings = SettingsService(db)
        self.group_service = GroupService(db)

    async def _get_library_options(self) -> tuple[set[str], frozenset[str]]:
        """Get set of globally enabled libraries (checking plugin.X.enabled)."""
        keys = {
            name: f"plugin.{plugin}.enabled"
            for name, plugin in LIBRARY_TO_PLUGIN.items()
        }
        values = await self.settings.get_many(
            [*keys.values(), GAME_PLATFORMS], default=True
        )
        platforms = values[GAME_PLATFORMS]
        return {
            name for name, key in keys.items() if values[key]
        }, configured_platforms(platforms if isinstance(platforms, list) else [])

    async def _get_user(self, user_id: uuid.UUID) -> User | None:
        result = await self.db.execute(select(User).where(User.guid == user_id))
        return result.scalar_one_or_none()

    async def resolve_user_permissions(
        self, user_id: uuid.UUID
    ) -> EffectivePermissions:
        """
        Compute effective permissions for a user.

        Priority: Global (cap) > Group (merged) > User-Override
        - User-Override fields (when not None) take precedence over group
        - Group permissions are merged from all user groups
        - Global settings are always the upper bound (cap)
        - Disabled libraries (plugin.X.enabled=False) are always removed
        """
        user = await self._get_user(user_id)
        if not user:
            logger.warning(
                "Permission resolution for non-existent user_id=%s, returning empty permissions",
                user_id,
            )
            return self._empty_permissions(user_id)

        global_perms = await server_permissions(self.settings)
        group_perms = await self.group_service.compute_user_permissions(user_id)
        # MCP is opt-in. Restrictions apply even to keys owned by admins.
        mcp_enabled = (
            global_perms.get("mcp_enabled") is True
            and group_perms.mcp_enabled
            and user.mcp_enabled is not False
        )
        has_groups = bool(group_perms.group_names)
        # Personal preferences override groups, but cannot disable global permanence.
        permanent = user.favorites_permanent
        if permanent is None:
            permanent = has_groups and group_perms.favorites_permanent
        favorites_permanent = global_perms["favorites_permanent"] or permanent

        if user.is_superuser:
            return await self._superuser_permissions(
                user_id,
                mcp_enabled=mcp_enabled,
                favorites_permanent=favorites_permanent,
            )

        enabled_libraries, offered = await self._get_library_options()
        source = "global"

        # Resolve each field: user-override → group → global
        # Libraries
        if user.allowed_libraries is not None:
            allowed_libraries = user.allowed_libraries
            source = "user_override"
        elif has_groups:
            allowed_libraries = group_perms.allowed_libraries
            source = "group"
        else:
            allowed_libraries = global_perms["allowed_libraries"]

        # Cap by global + enabled libraries
        global_libs = set(global_perms["allowed_libraries"])
        allowed_libraries = sorted(
            set(allowed_libraries) & global_libs & enabled_libraries
        )

        # Integer fields: user-override → group → global, capped by global
        max_concurrent_streams = self._resolve_int(
            user.max_concurrent_streams,
            group_perms.max_concurrent_streams if has_groups else None,
            global_perms["max_concurrent_streams"],
            cap=global_perms["max_concurrent_streams"],
        )
        max_game_streams = self._resolve_int(
            user.max_game_streams,
            group_perms.max_game_streams if has_groups else None,
            global_perms["max_game_streams"],
            cap=global_perms["max_game_streams"],
        )
        max_concurrent_transcodings = self._resolve_int(
            user.max_concurrent_transcodings,
            group_perms.max_concurrent_transcodings if has_groups else None,
            global_perms["max_concurrent_transcodings"],
            cap=global_perms["max_concurrent_transcodings"],
        )

        # Quality fields: user-override → group → global, capped by global
        max_video_quality = self._resolve_quality(
            user.max_video_quality,
            group_perms.max_video_quality if has_groups else None,
            global_perms["max_video_quality"],
            VIDEO_QUALITY_RANKS,
        )
        max_audio_quality = self._resolve_quality(
            user.max_audio_quality,
            group_perms.max_audio_quality if has_groups else None,
            global_perms["max_audio_quality"],
            AUDIO_QUALITY_RANKS,
        )

        rates = _rate_limits(user, group_perms, global_perms)

        library_access = await resolve_library_access(
            self.db, user, group_perms, global_perms
        )
        platforms = platform_permissions(offered, library_access["rule_sources"])
        access_schedules, access_schedule_active = _account_hours(
            [
                global_perms["access_schedules"],
                *group_perms.group_schedules,
                user.access_schedules,
            ]
        )
        if not global_perms["mcp_enabled"]:
            library_access["server_limits"].append("mcp_enabled")
        if global_perms["favorites_permanent"]:
            library_access["server_limits"].append("favorites_permanent")

        logger.debug(
            "Resolved permissions for user_id=%s source=%s libraries=%s groups=%s",
            user_id,
            source,
            allowed_libraries,
            group_perms.group_names,
        )

        # Validate the dynamically named limit/period pairs together with the
        # fixed permissions. A period is always required even for unlimited use.
        return EffectivePermissions.model_validate(
            {
                **library_access,
                "user_id": user_id,
                "allowed_libraries": allowed_libraries,
                "max_concurrent_streams": max_concurrent_streams,
                "max_game_streams": max_game_streams,
                "game_platforms": platforms,
                "game_launchers_enabled": (
                    library_access["game_launchers_enabled"] is True
                    and (platforms is None or "pc" in platforms)
                    and library_access["parental_max_age"] is None
                    and not any(
                        rule.only_allowed or rule.block
                        for source in library_access["rule_sources"]
                        if (rule := source.rules.get("games"))
                    )
                    and max_game_streams > 0
                    and "games" in allowed_libraries
                ),
                "max_video_quality": max_video_quality,
                "max_audio_quality": max_audio_quality,
                "max_concurrent_transcodings": max_concurrent_transcodings,
                **rates,
                "favorites_permanent": favorites_permanent,
                "mcp_enabled": mcp_enabled,
                "access_schedules": access_schedules,
                "access_schedule_active": access_schedule_active,
                "group_names": group_perms.group_names,
                "source": source,
            }
        )

    def _resolve_int(
        self,
        user_override: int | None,
        group_value: int | None,
        global_value: int,
        cap: int,
    ) -> int:
        """Resolve an integer permission: user-override → group → global, capped by global."""
        if user_override is not None:
            return min(user_override, cap)
        if group_value is not None:
            return min(group_value, cap)
        return global_value

    def _resolve_quality(
        self,
        user_override: str | None,
        group_value: str | None,
        global_value: str | None,
        ranks: dict[str, int],
    ) -> str | None:
        """Resolve a quality permission, capped by global."""
        if global_value is None:
            return None

        global_rank = ranks.get(global_value, 0)

        if user_override is not None:
            override_rank = ranks.get(user_override, 0)
            return user_override if override_rank <= global_rank else global_value

        if group_value is not None:
            group_rank = ranks.get(group_value, 0)
            return group_value if group_rank <= global_rank else global_value

        return global_value

    def _empty_permissions(self, user_id: uuid.UUID) -> EffectivePermissions:
        """Return minimal permissions for non-existent user."""
        return EffectivePermissions(
            user_id=user_id,
            allowed_libraries=[],
            max_concurrent_streams=0,
            max_game_streams=0,
            max_video_quality=None,
            max_audio_quality=None,
            max_concurrent_transcodings=0,
            offline_download_limit=0,
            offline_download_period_minutes=1440,
            prefetch_limit=0,
            prefetch_period_minutes=1440,
            on_demand_fetch_limit=0,
            on_demand_fetch_period_minutes=1440,
            indexer_api_requests_limit=0,
            indexer_api_requests_period_minutes=60,
            indexer_downloads_limit=0,
            indexer_downloads_period_minutes=1440,
            playback_limit=0,
            playback_period_minutes=1440,
            favorites_permanent=False,
            remote_access_enabled=False,
            access_schedules=[],
            access_schedule_active=False,
            group_names=[],
            source="global",
            party_join=False,
            party_create=False,
            party_control=False,
        )

    async def _superuser_permissions(
        self, user_id: uuid.UUID, *, mcp_enabled: bool, favorites_permanent: bool
    ) -> EffectivePermissions:
        """Return maximum permissions for superuser."""
        enabled_libraries, offered = await self._get_library_options()
        return EffectivePermissions(
            user_id=user_id,
            allowed_libraries=sorted(enabled_libraries),
            max_concurrent_streams=999,
            max_game_streams=999,
            game_platforms=platform_permissions(offered, []),
            game_launchers_enabled="games" in enabled_libraries and "pc" in offered,
            max_video_quality="uhd",
            max_audio_quality="lossless",
            max_concurrent_transcodings=999,
            offline_download_limit=None,
            offline_download_period_minutes=1,
            prefetch_limit=None,
            prefetch_period_minutes=1,
            on_demand_fetch_limit=None,
            on_demand_fetch_period_minutes=1,
            indexer_api_requests_limit=None,
            indexer_api_requests_period_minutes=1,
            indexer_downloads_limit=None,
            indexer_downloads_period_minutes=1,
            playback_limit=None,
            playback_period_minutes=1,
            favorites_permanent=favorites_permanent,
            remote_access_enabled=True,
            mcp_enabled=mcp_enabled,
            access_schedules=[],
            access_schedule_active=True,
            group_names=[],
            source="superuser",
        )

    # Convenience check methods

    async def check_library_access(self, user_id: uuid.UUID, library_type: str) -> bool:
        perms = await self.resolve_user_permissions(user_id)
        allowed = library_type in perms.allowed_libraries
        if not allowed:
            logger.warning(
                "Library access denied: user_id=%s library=%s", user_id, library_type
            )
        return allowed

    async def check_video_quality(
        self, user_id: uuid.UUID, requested_quality: str
    ) -> bool:
        perms = await self.resolve_user_permissions(user_id)
        allowed = quality_allowed(
            requested_quality, perms.max_video_quality, VIDEO_QUALITY_RANKS
        )
        if not allowed:
            logger.warning(
                "Video quality denied: user_id=%s requested=%s max=%s",
                user_id,
                requested_quality,
                perms.max_video_quality,
            )
        return allowed

    async def check_audio_quality(
        self, user_id: uuid.UUID, requested_quality: str
    ) -> bool:
        perms = await self.resolve_user_permissions(user_id)
        allowed = quality_allowed(
            requested_quality, perms.max_audio_quality, AUDIO_QUALITY_RANKS
        )
        if not allowed:
            logger.warning(
                "Audio quality denied: user_id=%s requested=%s max=%s",
                user_id,
                requested_quality,
                perms.max_audio_quality,
            )
        return allowed
