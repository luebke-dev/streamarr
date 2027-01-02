"""Typed settings sections and validation over the shared key-value store."""

import logging
from collections.abc import Iterable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.core.config import apply_database_settings
from streamarr.core.config import settings as app_settings
from streamarr.infrastructure.storage import HLS_ROOT
from streamarr.modules.settings.schemas.settings import (
    AutomationSettingsResponse,
    AutomationSettingsUpdate,
    NetworkSettingsResponse,
    OIDCSettingsResponse,
    OIDCSettingsUpdate,
    StorageSettingsResponse,
    SystemSettingsUpdate,
    TranscodingSettingsUpdate,
)
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.settings.services.transcoding import read_transcoding_settings

logger = logging.getLogger(__name__)


class SettingsSections:
    """Read and update grouped server settings."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self._settings_service = SettingsService(session)

    async def _get_section(self, section: str, fields: Iterable[str]) -> dict[str, Any]:
        """Read only the section's declared fields using the store's defaults."""
        keys = {field: f"{section}.{field}" for field in fields}
        values = await self._settings_service.get_many(list(keys.values()))
        return {field: values[key] for field, key in keys.items()}

    async def _set_section(
        self, section: str, *, nullable: tuple[str, ...] = (), **values: Any
    ) -> dict[str, Any]:
        changes = {
            f"{section}.{key}": value
            for key, value in values.items()
            if value is not None or key in nullable
        }
        await self._settings_service.set_many(changes)
        return changes

    # Transcoding settings helpers
    async def get_transcoding_settings(self) -> dict[str, Any]:
        return await read_transcoding_settings(self._settings_service)

    async def update_transcoding_settings(self, **changes: Any) -> dict[str, Any]:
        """Validate all fields before committing the change as one transaction."""
        update = TranscodingSettingsUpdate.model_validate(changes)
        # An explicit null restores automatic video bitrate selection.
        # An omitted field preserves the administrator's existing ceiling.
        await self._set_section(
            "transcoding",
            nullable=("default_video_bitrate", "ffmpeg_image"),
            **update.model_dump(exclude_unset=True),
        )
        return await self.get_transcoding_settings()

    async def _provider_settings(
        self, section: str, prefix: str, extra: tuple[str, ...] = ()
    ) -> dict[str, Any]:
        """Expose the presence of subtitle or lyrics provider keys, never their values."""
        values = await self._get_section(
            section, ("providers", "provider_urls", "provider_api_keys", *extra)
        )
        keys = values["provider_api_keys"]
        return {
            **{name: values[name] for name in extra},
            f"{prefix}_providers": values["providers"],
            f"{prefix}_provider_urls": values["provider_urls"],
            f"{prefix}_provider_api_key_configured": {
                provider: bool(value) for provider, value in keys.items()
            }
            if isinstance(keys, dict)
            else {},
        }

    async def _save_provider_settings(
        self,
        section: str,
        providers: list[str] | None,
        urls: dict[str, str] | None,
        keys: dict[str, str] | None,
        **extra: Any,
    ) -> None:
        # Empty inputs mean "keep the saved key". Don't mutate the cached
        # dictionary before the transaction commits.
        changed = {name: key for name, key in (keys or {}).items() if key.strip()}
        if changed:
            saved = await self._settings_service.get(f"{section}.provider_api_keys")
            extra["provider_api_keys"] = {
                **(saved if isinstance(saved, dict) else {}),
                **changed,
            }
        await self._set_section(
            section, providers=providers, provider_urls=urls, **extra
        )

    async def get_subtitle_settings(self) -> dict[str, Any]:
        return await self._provider_settings(
            "subtitles",
            "subtitle",
            ("fallback_font_family", "fallback_font_path", "fallback_font_enabled"),
        )

    async def update_subtitle_settings(
        self,
        fallback_font_family: str | None = None,
        fallback_font_path: str | None = None,
        fallback_font_enabled: bool | None = None,
        subtitle_providers: list[str] | None = None,
        subtitle_provider_urls: dict[str, str] | None = None,
        subtitle_provider_api_keys: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Update subtitle rendering/provider settings."""
        await self._save_provider_settings(
            "subtitles",
            subtitle_providers,
            subtitle_provider_urls,
            subtitle_provider_api_keys,
            fallback_font_family=fallback_font_family,
            fallback_font_path=fallback_font_path,
            fallback_font_enabled=fallback_font_enabled,
        )
        return await self.get_subtitle_settings()

    async def get_lyrics_settings(self) -> dict[str, Any]:
        return await self._provider_settings("lyrics", "lyrics")

    async def update_lyrics_settings(
        self,
        lyrics_providers: list[str] | None = None,
        lyrics_provider_urls: dict[str, str] | None = None,
        lyrics_provider_api_keys: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Update lyrics provider settings."""
        await self._save_provider_settings(
            "lyrics", lyrics_providers, lyrics_provider_urls, lyrics_provider_api_keys
        )
        return await self.get_lyrics_settings()

    async def get_network_settings(self) -> dict[str, Any]:
        return await self._get_section("network", NetworkSettingsResponse.model_fields)

    async def update_network_settings(
        self,
        public_hostname: str | None = None,
        bind_host: str | None = None,
        bind_port: int | None = None,
        enable_https: bool | None = None,
        ssl_certificate_path: str | None = None,
        ssl_key_path: str | None = None,
        remote_access_enabled: bool | None = None,
    ) -> dict[str, Any]:
        """Update network and SSL settings."""
        await self._set_section(
            "network",
            public_hostname=public_hostname,
            bind_host=bind_host,
            bind_port=bind_port,
            enable_https=enable_https,
            ssl_certificate_path=ssl_certificate_path,
            ssl_key_path=ssl_key_path,
            remote_access_enabled=remote_access_enabled,
        )
        return await self.get_network_settings()

    async def get_storage_settings(self) -> dict[str, Any]:
        return await self._get_section("storage", StorageSettingsResponse.model_fields)

    async def update_storage_settings(
        self,
        temp_max_age_hours: float | None = None,
        temp_max_size_gb: float | None = None,
        download_record_max_age_days: int | None = None,
        cleanup_orphaned_files: bool | None = None,
        cleanup_duplicates: bool | None = None,
        cleanup_interval_hours: int | None = None,
    ) -> dict[str, Any]:
        """Update storage management settings."""
        await self._set_section(
            "storage",
            temp_max_age_hours=temp_max_age_hours,
            temp_max_size_gb=temp_max_size_gb,
            download_record_max_age_days=download_record_max_age_days,
            cleanup_orphaned_files=cleanup_orphaned_files,
            cleanup_duplicates=cleanup_duplicates,
            cleanup_interval_hours=cleanup_interval_hours,
        )
        return await self.get_storage_settings()

    async def get_system_settings(self) -> dict[str, Any]:
        return await self._get_section("system", SystemSettingsUpdate.model_fields)

    async def update_system_settings(
        self,
        site_name: str | None = None,
        locale: str | None = None,
        app_url: str | None = None,
    ) -> dict[str, Any]:
        """Publish the new origin and locale only after all settings have committed."""
        changes = await self._set_section(
            "system", site_name=site_name, locale=locale, app_url=app_url
        )
        apply_database_settings(changes)
        return await self.get_system_settings()

    # Subscription settings helpers
    async def get_subscription_settings(self) -> dict[str, bool]:
        """Get subscription settings."""
        return {
            "subscriptions_enabled": await self._settings_service.is_subscriptions_enabled(),
        }

    async def update_subscription_settings(
        self,
        subscriptions_enabled: bool | None = None,
    ) -> dict[str, bool]:
        """Update subscription settings."""
        if subscriptions_enabled is not None:
            logger.info("Subscriptions enabled=%s", subscriptions_enabled)
            await self._settings_service.set(
                "subscriptions.enabled", subscriptions_enabled
            )
        return await self.get_subscription_settings()

    # Invite enable/disable helpers
    async def get_invite_enabled(self) -> dict[str, bool]:
        """Get whether invites are enabled."""
        return {
            "invites_enabled": await self._settings_service.is_invites_enabled(),
        }

    async def update_invite_enabled(
        self,
        invites_enabled: bool | None = None,
    ) -> dict[str, bool]:
        """Update invite enabled setting."""
        if invites_enabled is not None:
            await self._settings_service.set("invites.enabled", invites_enabled)
            app_settings.invites.enabled = invites_enabled
        return await self.get_invite_enabled()

    # OIDC settings helpers
    async def get_oidc_settings(self) -> dict[str, Any]:
        """Get OIDC settings without exposing the client secret."""
        values = await self._settings_service.get_all("oidc.")
        result = {
            field: values[f"oidc.{field}"]
            for field in OIDCSettingsResponse.model_fields
            if field != "client_secret_configured"
        }
        result["client_secret_configured"] = bool(values.get("oidc.client_secret"))
        result["open_registration"] = result["open_registration"] is True
        return result

    async def update_oidc_settings(self, **kwargs) -> dict[str, Any]:
        """Commit provider and registration changes together before reloading."""
        update = OIDCSettingsUpdate.model_validate(kwargs).model_dump(exclude_none=True)
        if update.get("client_secret") == "":
            del update["client_secret"]
        if update:
            from streamarr.modules.auth.security.oidc_client import oidc_client

            changes = await self._set_section("oidc", **update)
            apply_database_settings(changes)
            oidc_client.invalidate_provider_cache()
            logger.info("Updated OIDC settings: %s", sorted(update))

        return await self.get_oidc_settings()

    # Favorites settings helpers
    async def get_favorites_settings(self) -> dict[str, bool]:
        """Get favorites settings."""
        return {
            "favorites_permanent": await self._settings_service.get(
                "favorites.permanent", False
            ),
        }

    async def update_favorites_settings(
        self,
        favorites_permanent: bool | None = None,
    ) -> dict[str, bool]:
        """Update favorites settings."""
        if favorites_permanent is not None:
            await self._settings_service.set("favorites.permanent", favorites_permanent)
        return await self.get_favorites_settings()

    # Automation (library scans / auto-download / upgrades / RSS sync)
    async def get_automation_settings(self) -> dict[str, object]:
        """Read the fields exposed by the API with the defaults used by workers."""
        return await self._get_section(
            "automation", AutomationSettingsResponse.model_fields
        )

    async def update_automation_settings(self, **kwargs) -> dict[str, object]:
        """Commit changes to the supported fields together."""
        fields = AutomationSettingsUpdate.model_fields
        await self._set_section(
            "automation", **{key: kwargs[key] for key in fields if key in kwargs}
        )
        return await self.get_automation_settings()

    # Friends enable/disable helpers
    async def get_friends_enabled(self) -> dict[str, bool]:
        """Get whether friends system is enabled."""
        return {
            "friends_enabled": await self._settings_service.is_friends_enabled(),
        }

    async def update_friends_enabled(
        self,
        friends_enabled: bool | None = None,
    ) -> dict[str, bool]:
        """Update friends enabled setting."""
        if friends_enabled is not None:
            logger.info("Friends enabled=%s", friends_enabled)
            await self._settings_service.set("friends.enabled", friends_enabled)
        return await self.get_friends_enabled()

    # Storage action helpers
    async def get_storage_overview(self) -> dict[str, Any]:
        """Get disk usage overview for all managed storage paths."""
        from streamarr.modules.storage.services.storage_cleanup import (
            StorageCleanupService,
        )

        downloads_path = await self._settings_service.get(
            "downloads.path", "/downloads"
        )

        cleanup_service = StorageCleanupService(self.session)
        return await cleanup_service.get_storage_overview(
            temp_path=str(HLS_ROOT),
            downloads_path=downloads_path,
        )

    async def trigger_storage_cleanup(self) -> dict[str, Any]:
        """Trigger a manual storage cleanup."""
        logger.info("Manual storage cleanup triggered")
        from streamarr.modules.storage.services.storage_cleanup import (
            StorageCleanupService,
        )

        temp_max_age = await self._settings_service.get(
            "storage.temp_max_age_hours", 2.0
        )
        temp_max_size = await self._settings_service.get(
            "storage.temp_max_size_gb", None
        )
        download_max_age = await self._settings_service.get(
            "storage.download_record_max_age_days", 30
        )

        cleanup_service = StorageCleanupService(self.session)
        return await cleanup_service.run_full_cleanup(
            temp_path=str(HLS_ROOT),
            temp_max_age_hours=temp_max_age,
            temp_max_size_gb=temp_max_size,
            download_max_age_days=download_max_age,
        )
