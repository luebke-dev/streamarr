"""One source for the administrative form and every effective permission check."""

from streamarr.modules.settings.models.setting import DEFAULT_SETTINGS
from streamarr.modules.settings.services.store import SettingsService

# The network and collection services use these same stored keys.
KEYS = {
    key.removeprefix("permissions."): key
    for key in DEFAULT_SETTINGS
    if key.startswith("permissions.")
}
KEYS.update(
    favorites_permanent="favorites.permanent",
    remote_access_enabled="network.remote_access_enabled",
)


async def server_permissions(store: SettingsService) -> dict:
    settings = await store.get_all("permissions.")
    settings.update(
        await store.get_many(["network.remote_access_enabled", "favorites.permanent"])
    )
    return {
        field: settings.get(key, DEFAULT_SETTINGS[key]) for field, key in KEYS.items()
    }


async def set_permissions(store: SettingsService, updates: dict) -> None:
    await store.set_many({KEYS[key]: value for key, value in updates.items()})
