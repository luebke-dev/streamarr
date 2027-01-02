"""Tests for the SettingsService."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.settings.models.setting import Setting
from streamarr.modules.settings.services import store as settings_module
from streamarr.modules.settings.services.store import SettingsService


class TestSettingsBasicOperations:
    """Test basic get/set/delete operations."""

    @pytest.mark.asyncio
    async def test_set_and_get_string(self, db_session: AsyncSession):
        """Test setting and getting a string value."""
        service = SettingsService(db_session)

        await service.set("test.key", "hello")
        result = await service.get("test.key")

        assert result == "hello"

    @pytest.mark.asyncio
    async def test_set_and_get_integer(self, db_session: AsyncSession):
        """Test setting and getting an integer value."""
        service = SettingsService(db_session)

        await service.set("test.number", 42)
        result = await service.get("test.number")

        assert result == 42

    @pytest.mark.asyncio
    async def test_set_and_get_boolean(self, db_session: AsyncSession):
        """Test setting and getting a boolean value."""
        service = SettingsService(db_session)

        await service.set("test.flag", True)
        result = await service.get("test.flag")

        assert result is True

    @pytest.mark.asyncio
    async def test_set_and_get_list(self, db_session: AsyncSession):
        """Test setting and getting a list value."""
        service = SettingsService(db_session)

        await service.set("test.list", ["a", "b", "c"])
        result = await service.get("test.list")

        assert result == ["a", "b", "c"]

    @pytest.mark.asyncio
    async def test_set_and_get_dict(self, db_session: AsyncSession):
        """Test setting and getting a dict value."""
        service = SettingsService(db_session)

        data = {"host": "localhost", "port": 5432}
        await service.set("test.dict", data)
        result = await service.get("test.dict")

        assert result == data

    @pytest.mark.asyncio
    async def test_get_nonexistent_returns_none(self, db_session: AsyncSession):
        """Test getting a non-existent key returns None."""
        service = SettingsService(db_session)

        result = await service.get("nonexistent.key")

        assert result is None

    @pytest.mark.asyncio
    async def test_get_with_default(self, db_session: AsyncSession):
        """Test getting a non-existent key with a default value."""
        service = SettingsService(db_session)

        result = await service.get("nonexistent.key", default="fallback")

        assert result == "fallback"

    @pytest.mark.asyncio
    async def test_get_returns_default_settings(self, db_session: AsyncSession):
        """Test that DEFAULT_SETTINGS are returned when no override exists."""
        service = SettingsService(db_session)

        # This key should exist in DEFAULT_SETTINGS
        result = await service.get("plugin.movies.enabled")

        assert result is True  # Default from DEFAULT_SETTINGS

    @pytest.mark.asyncio
    async def test_set_overwrites_existing(self, db_session: AsyncSession):
        """Test that setting an existing key overwrites it."""
        service = SettingsService(db_session)

        await service.set("test.key", "first")
        await service.set("test.key", "second")
        result = await service.get("test.key")

        assert result == "second"

    @pytest.mark.asyncio
    async def test_delete_setting(self, db_session: AsyncSession):
        """Test deleting a setting."""
        service = SettingsService(db_session)

        await service.set("test.delete.me", "value")
        deleted = await service.delete("test.delete.me")

        assert deleted is True
        result = await service.get("test.delete.me")
        assert result is None

    @pytest.mark.asyncio
    async def test_delete_nonexistent_setting(self, db_session: AsyncSession):
        """Test deleting a non-existent setting."""
        service = SettingsService(db_session)

        deleted = await service.delete("nonexistent.key")

        assert deleted is False


@pytest.mark.asyncio
async def test_standalone_reader_sees_runner_changes_without_a_subscriber(
    test_db_engine,
):
    """The installation probe reads policies directly while the API edits them."""
    from sqlalchemy import update
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from streamarr.modules.computing.services import runners

    sessions = async_sessionmaker(test_db_engine)
    secondary = {"id": "a" * 32, "roles": ["video"]}
    initial = [{"id": "default", "roles": ["video"]}, secondary]
    drained = [{"id": "default", "roles": []}, secondary]

    async def video_hosts():
        async with sessions() as reader:
            return [r.id for r in await runners.registry(reader) if "video" in r.roles]

    assert await video_hosts() == ["default"]
    async with sessions() as writer:
        writer.add(Setting(key=runners.STORAGE_KEY, value=initial))
        await writer.commit()
    assert await video_hosts() == ["default", secondary["id"]]
    async with sessions() as writer:
        await writer.execute(
            update(Setting)
            .where(Setting.key == runners.STORAGE_KEY)
            .values(value=drained)
        )
        await writer.commit()
    assert await video_hosts() == [secondary["id"]]
    assert settings_module._invalidator_task is None


@pytest.mark.usefixtures("subscribed_cache")
class TestSettingsCache:
    """Test settings caching behavior."""

    @pytest.mark.asyncio
    async def test_cache_is_populated_on_get(self, db_session: AsyncSession):
        """Test that cache is populated when getting a value."""
        service = SettingsService(db_session)

        await service.set("cached.key", "cached_value")
        # Clear internal cache
        settings_module._cache.clear()

        # First get populates cache
        result = await service.get("cached.key")
        assert result == "cached_value"
        assert "cached.key" in settings_module._cache

    @pytest.mark.asyncio
    async def test_cache_is_updated_on_set(self, db_session: AsyncSession):
        """Test that cache is updated when setting a value."""
        service = SettingsService(db_session)

        await service.set("cache.test", "value1")
        assert settings_module._cache.get("cache.test") == "value1"

        await service.set("cache.test", "value2")
        assert settings_module._cache.get("cache.test") == "value2"

    @pytest.mark.asyncio
    async def test_cache_is_cleared_on_delete(self, db_session: AsyncSession):
        """Test that cache is cleared when deleting a setting."""
        service = SettingsService(db_session)

        await service.set("cache.delete", "value")
        assert "cache.delete" in settings_module._cache

        await service.delete("cache.delete")
        assert "cache.delete" not in settings_module._cache

    @pytest.mark.asyncio
    async def test_cache_serves_subsequent_gets(self, db_session: AsyncSession):
        """Test that subsequent gets use the cache."""
        service = SettingsService(db_session)

        await service.set("cached.key", "value")
        # Manually change cache to verify it's used
        settings_module._cache["cached.key"] = "cached_override"

        result = await service.get("cached.key")
        assert result == "cached_override"


class TestSettingsBulkOperations:
    """Test bulk setting operations."""

    @pytest.mark.asyncio
    async def test_one_notification_for_a_committed_batch(
        self, db_session, monkeypatch
    ):
        from unittest.mock import AsyncMock

        notify = AsyncMock()
        monkeypatch.setattr(settings_module, "_publish_invalidate", notify)
        store = SettingsService(db_session)
        await store.set_many({"batch.one": 1, "batch.two": False, "batch.three": ""})
        notify.assert_awaited_once_with(settings_module._BROADCAST_ALL)
        notify.reset_mock()
        await store.set("batch.one", 2)
        notify.assert_awaited_once_with("batch.one")
        assert await store.get("batch.one") == 2
        assert await store.get("batch.two", True) is False
        assert await store.get("batch.three", "fallback") == ""

    @pytest.mark.asyncio
    async def test_missing_setting_does_not_cache_the_callers_fallback(
        self, db_session
    ):
        store = SettingsService(db_session)
        assert await store.get("system.locale", "first") == "first"
        assert await store.get_many(["system.locale"]) == {"system.locale": "de-DE"}
        assert await store.get("system.locale", "second") == "second"

    @pytest.mark.asyncio
    async def test_get_all(self, db_session: AsyncSession):
        """Test getting all settings."""
        service = SettingsService(db_session)

        await service.set("custom.key1", "val1")
        await service.set("custom.key2", "val2")

        all_settings = await service.get_all()

        # Should contain default settings plus custom ones
        assert "custom.key1" in all_settings
        assert "custom.key2" in all_settings
        assert all_settings["custom.key1"] == "val1"

    @pytest.mark.asyncio
    async def test_get_all_with_prefix(self, db_session: AsyncSession):
        """Test getting settings with a specific prefix."""
        service = SettingsService(db_session)

        await service.set("plugin.movies.custom", "movie_val")
        await service.set("plugin.shows.custom", "show_val")

        movie_settings = await service.get_all(prefix="plugin.movies.")

        assert "plugin.movies.custom" in movie_settings
        assert "plugin.shows.custom" not in movie_settings

    @pytest.mark.asyncio
    async def test_set_many(self, db_session: AsyncSession):
        """Test setting multiple values at once."""
        service = SettingsService(db_session)

        settings = {
            "batch.key1": "value1",
            "batch.key2": 42,
            "batch.key3": True,
        }
        results = await service.set_many(settings)

        assert len(results) == 3
        assert await service.get("batch.key1") == "value1"
        assert await service.get("batch.key2") == 42
        assert await service.get("batch.key3") is True

    @pytest.mark.asyncio
    async def test_get_many(self, db_session: AsyncSession):
        """Test getting multiple values at once."""
        service = SettingsService(db_session)

        await service.set("multi.a", "alpha")
        await service.set("multi.b", "beta")

        results = await service.get_many(["multi.a", "multi.b", "multi.c"])

        assert results["multi.a"] == "alpha"
        assert results["multi.b"] == "beta"
        assert results["multi.c"] is None


class TestSettingsConvenienceMethods:
    """Test convenience methods for common settings."""

    @pytest.mark.asyncio
    async def test_get_locale_default(self, db_session: AsyncSession):
        """Test getting locale with default value."""
        service = SettingsService(db_session)

        locale = await service.get_locale()

        assert locale == "de-DE"  # Default locale

    @pytest.mark.asyncio
    async def test_get_locale_custom(self, db_session: AsyncSession):
        """Test getting custom locale."""
        service = SettingsService(db_session)

        await service.set("system.locale", "en-US")
        locale = await service.get_locale()

        assert locale == "en-US"

    @pytest.mark.asyncio
    async def test_get_tmdb_api_key(self, db_session: AsyncSession):
        """Test getting TMDB API key."""
        service = SettingsService(db_session)

        await service.set("plugin.tmdb.api_key", "my-tmdb-key")
        key = await service.get_tmdb_api_key()

        assert key == "my-tmdb-key"

    @pytest.mark.asyncio
    async def test_get_igdb_credentials(self, db_session: AsyncSession):
        """Test getting IGDB credentials."""
        service = SettingsService(db_session)

        await service.set("plugin.igdb.client_id", "igdb-id")
        await service.set("plugin.igdb.client_secret", "igdb-secret")

        client_id, client_secret = await service.get_igdb_credentials()

        assert client_id == "igdb-id"
        assert client_secret == "igdb-secret"

    @pytest.mark.asyncio
    async def test_is_library_enabled_default(self, db_session: AsyncSession):
        """Test checking if a library is enabled with default."""
        service = SettingsService(db_session)

        enabled = await service.is_library_enabled("movies")

        assert enabled is True  # Default

    @pytest.mark.asyncio
    async def test_is_library_enabled_disabled(self, db_session: AsyncSession):
        """Test checking if a library is explicitly disabled."""
        service = SettingsService(db_session)

        await service.set("plugin.games.enabled", False)
        enabled = await service.is_library_enabled("games")

        assert enabled is False

    @pytest.mark.asyncio
    async def test_get_library_path_default(self, db_session: AsyncSession):
        """Test getting default library path."""
        service = SettingsService(db_session)

        path = await service.get_library_path("movies")

        assert path == "/library/movies"

    @pytest.mark.asyncio
    async def test_get_library_path_custom(self, db_session: AsyncSession):
        """Test getting custom library path."""
        service = SettingsService(db_session)

        await service.set("plugin.movies.library_path", "/data/movies")
        path = await service.get_library_path("movies")

        assert path == "/data/movies"

    @pytest.mark.asyncio
    async def test_is_oidc_enabled_default(self, db_session: AsyncSession):
        """Test OIDC disabled by default."""
        service = SettingsService(db_session)

        enabled = await service.is_oidc_enabled()

        assert enabled is False

    @pytest.mark.asyncio
    async def test_oidc_settings_mask_secret(
        self, db_session: AsyncSession, monkeypatch
    ):
        from unittest.mock import AsyncMock

        from streamarr.core.config import OIDCConfig, settings
        from streamarr.modules.auth.security.oidc_client import oidc_client
        from streamarr.modules.settings.services.sections import SettingsSections

        monkeypatch.setattr(settings, "oidc", OIDCConfig())
        monkeypatch.setattr(oidc_client, "_metadata", {"issuer": "old"})
        commit = AsyncMock(wraps=db_session.commit)
        monkeypatch.setattr(db_session, "commit", commit)
        service = SettingsSections(db_session)
        await service.update_oidc_settings(
            enabled=True,
            client_id="streamarr",
            client_secret="super-secret",
            scopes=["openid", "profile", "email"],
            open_registration=True,
            jwt_algorithm="ignored",
        )

        commit.assert_awaited_once()
        assert oidc_client._metadata is None
        assert settings.oidc.open_registration is True
        assert settings.oidc.jwt_algorithm != "ignored"
        result = await service.get_oidc_settings()

        assert result["enabled"] is True
        assert result["open_registration"] is True
        assert result["client_id"] == "streamarr"
        assert result["client_secret_configured"] is True
        assert "client_secret" not in result
        assert "jwt_secret_key" not in result
        assert "jwt_algorithm" not in result

        await service.update_oidc_settings(client_secret="")
        commit.assert_awaited_once()
        stored = await SettingsService(db_session).get("oidc.client_secret")
        assert stored == "super-secret"

    @pytest.mark.asyncio
    async def test_is_email_enabled_default(self, db_session: AsyncSession):
        """Test email disabled by default."""
        service = SettingsService(db_session)

        enabled = await service.is_email_enabled()

        assert enabled is False

    @pytest.mark.asyncio
    async def test_is_transcoding_enabled_default(self, db_session: AsyncSession):
        """Test transcoding disabled by default."""
        service = SettingsService(db_session)

        enabled = await service.is_transcoding_enabled()

        assert enabled is False

    @pytest.mark.asyncio
    async def test_is_invites_enabled_default(self, db_session: AsyncSession):
        """Test invites enabled by default."""
        service = SettingsService(db_session)

        enabled = await service.is_invites_enabled()

        assert enabled is True

    @pytest.mark.asyncio
    async def test_is_subscriptions_enabled_default(self, db_session: AsyncSession):
        """Test subscriptions disabled by default."""
        service = SettingsService(db_session)

        enabled = await service.is_subscriptions_enabled()

        assert enabled is False

    @pytest.mark.asyncio
    async def test_get_cors_origins_default(self, db_session: AsyncSession):
        """Test getting CORS origins default."""
        service = SettingsService(db_session)

        origins = await service.get_cors_origins()

        assert origins == []

    @pytest.mark.asyncio
    async def test_get_all_with_library_prefix(self, db_session: AsyncSession):
        """Test getting all settings for a library."""
        service = SettingsService(db_session)

        await service.set("plugin.movies.custom_setting", "custom")

        settings = await service.get_all("plugin.movies.")

        # Should include both defaults and custom settings
        assert "plugin.movies.enabled" in settings
        assert "plugin.movies.custom_setting" in settings


@pytest.mark.asyncio
@pytest.mark.usefixtures("subscribed_cache")
async def test_cache_missing_key_once_and_use_each_callers_default(db_session, monkeypatch):
    from unittest.mock import AsyncMock

    service = SettingsService(db_session)
    execute = AsyncMock(wraps=db_session.execute)
    monkeypatch.setattr(db_session, "execute", execute)
    key = "test.missing.distinct_defaults"
    assert await service.get(key, 1) == 1
    assert await service.get(key, False) is False
    assert await service.get_many([key]) == {key: None}
    execute.assert_awaited_once()
    await service.set(key, 2)
    assert await service.get(key, 1) == 2


@pytest.mark.asyncio
async def test_missed_invalidation_expires_cached_values_and_misses(db_session, monkeypatch):
    from cachetools import TTLCache

    now = 0
    cache = TTLCache(maxsize=2, ttl=5, timer=lambda: now)
    monkeypatch.setattr(settings_module, "_cache", cache)
    service = SettingsService(db_session)
    cache["old"] = "stale"
    assert await service.get("new", "fallback") == "fallback"
    db_session.add_all([Setting(key="old", value="updated"), Setting(key="new", value=False)])
    await db_session.commit()
    assert await service.get_many(["old", "new"], default=1) == {"old": "stale", "new": 1}
    now = 6
    assert await service.get("old") == "updated"
    assert await service.get_many(["new", "new"]) == {"new": False}
    await service.get("third")
    assert len(cache) == 2 and "old" not in cache
    assert settings_module._invalidator_task is None


@pytest.mark.asyncio
async def test_runtime_subscribes_once_and_refreshes_after_reconnect(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    loaded = []
    ready = asyncio.Event()
    events = MagicMock()
    events.subscribe = AsyncMock()

    async def load():
        events.subscribe.assert_awaited_once()
        loaded.append(dict(settings_module._cache))
        if len(loaded) == 1:
            await asyncio.sleep(0)
            settings_module._cache.update({"old": True, "other": False})

    async def messages():
        yield {"type": "subscribe"}
        # A change made as the initial snapshot is being read must follow it.
        yield {"type": "message", "data": "old"}
        # Redis sends a fresh subscription acknowledgement on reconnect.
        yield {"type": "subscribe"}
        ready.set()
        await asyncio.Event().wait()

    events.listen = messages
    client = MagicMock()
    client.pubsub.return_value.__aenter__.return_value = events
    client.__aenter__.return_value = client
    monkeypatch.setattr(settings_module.redis, "from_url", lambda *a, **kw: client)
    monkeypatch.setattr(settings_module, "load_settings_from_database", load)
    try:
        await settings_module.start_runtime_settings()
        await settings_module.start_runtime_settings()
        await asyncio.wait_for(ready.wait(), timeout=2)
        events.subscribe.assert_awaited_once()
        assert loaded == [{}, {"other": False}, {}]
    finally:
        await settings_module.stop_runtime_settings()
    client.pubsub.return_value.__aexit__.assert_awaited_once()
    client.__aexit__.assert_awaited_once()
    assert settings_module._invalidator_task is None
    assert settings_module._cache is None


@pytest.mark.asyncio
async def test_runtime_uses_database_while_waiting_for_redis(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    allow_subscription = asyncio.Event()
    rejoined = asyncio.Event()
    load = AsyncMock()

    async def messages():
        await allow_subscription.wait()
        yield {"type": "subscribe"}
        rejoined.set()
        await asyncio.Event().wait()

    client = MagicMock()
    events = client.pubsub.return_value.__aenter__.return_value
    events.subscribe = AsyncMock()
    events.listen = messages
    client.__aenter__.return_value = client
    monkeypatch.setattr(settings_module, "_SUBSCRIBE_TIMEOUT", 0.02)
    monkeypatch.setattr(settings_module.redis, "from_url", lambda *a, **kw: client)
    monkeypatch.setattr(settings_module, "load_settings_from_database", load)
    try:
        await asyncio.wait_for(settings_module.start_runtime_settings(), timeout=1)
        load.assert_awaited_once()
        assert settings_module._cache is None
        allow_subscription.set()
        await asyncio.wait_for(rejoined.wait(), timeout=1)
        assert settings_module._cache is not None
        assert load.await_count == 2
    finally:
        await settings_module.stop_runtime_settings()
