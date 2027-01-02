"""Test the grouped settings used by the API."""

from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.core.config import settings
from streamarr.modules.settings.services.sections import SettingsSections
from streamarr.modules.settings.services.store import SettingsService


@pytest_asyncio.fixture
async def system_settings(db_session: AsyncSession) -> SettingsSections:
    """Create a SettingsSections instance."""
    return SettingsSections(db_session)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "section, prefix", [("lyrics", "lyrics"), ("subtitles", "subtitle")]
)
async def test_provider_settings_preserve_saved_keys(
    system_settings, db_session, section, prefix, monkeypatch
):
    store = SettingsService(db_session)
    key = f"{section}.provider_api_keys"
    await store.set(key, {"saved": "retained"})
    commit = AsyncMock(wraps=db_session.commit)
    monkeypatch.setattr(db_session, "commit", commit)
    update = getattr(system_settings, f"update_{prefix}_settings")
    body = {
        f"{prefix}_providers": ["saved", "added"],
        f"{prefix}_provider_urls": {"added": "https://provider.example.org"},
        f"{prefix}_provider_api_keys": {"saved": "  ", "added": "new-value"},
    }
    if section == "subtitles":
        body.update(fallback_font_enabled=False, fallback_font_family="Example")
    response = await update(**body)
    commit.assert_awaited_once()
    assert await store.get(key) == {"saved": "retained", "added": "new-value"}
    for field, value in body.items():
        if not field.endswith("api_keys"):
            assert response[field] == value
    assert response[f"{prefix}_provider_api_key_configured"] == {
        "saved": True,
        "added": True,
    }
    assert f"{prefix}_provider_api_keys" not in response
    assert "retained" not in str(response)
    assert "new-value" not in str(response)


@pytest.mark.asyncio
@pytest.mark.usefixtures("subscribed_cache")
async def test_provider_edit_does_not_change_cache_before_commit(
    system_settings, db_session, monkeypatch
):
    store = SettingsService(db_session)
    await store.set("lyrics.provider_api_keys", {"first": "keep"})
    monkeypatch.setattr(
        db_session, "commit", AsyncMock(side_effect=RuntimeError("write failed"))
    )
    with pytest.raises(RuntimeError, match="write failed"):
        await system_settings.update_lyrics_settings(
            lyrics_provider_api_keys={"first": "replacement"},
            lyrics_providers=["first"],
        )
    await db_session.rollback()
    assert await store.get("lyrics.provider_api_keys") == {"first": "keep"}
    assert await store.get("lyrics.providers") == []


@pytest.mark.asyncio
async def test_system_edit_only_publishes_after_commit(
    system_settings, db_session, monkeypatch
):
    monkeypatch.setattr(settings, "app_url", "https://before.example.org")
    monkeypatch.setattr(settings.metadata, "locale", "de-DE")
    before = await system_settings.get_system_settings()
    monkeypatch.setattr(
        db_session, "commit", AsyncMock(side_effect=RuntimeError("write failed"))
    )
    with pytest.raises(RuntimeError, match="write failed"):
        await system_settings.update_system_settings(
            site_name="After", locale="en-US", app_url="https://after.example.org"
        )
    await db_session.rollback()
    assert settings.app_url == "https://before.example.org"
    assert settings.metadata.locale == "de-DE"
    assert await system_settings.get_system_settings() == before


@pytest.mark.asyncio
@pytest.mark.usefixtures("subscribed_cache")
@pytest.mark.parametrize(
    "section", ["network", "storage", "system", "lyrics", "subtitle"]
)
async def test_settings_section_reads_all_fields_in_one_query(
    system_settings, db_session, section, monkeypatch
):
    execute = AsyncMock(wraps=db_session.execute)
    monkeypatch.setattr(db_session, "execute", execute)
    read = getattr(system_settings, f"get_{section}_settings")
    values = await read()
    assert len(values) >= 3
    execute.assert_awaited_once()
    assert await read() == values
    execute.assert_awaited_once()


class TestTranscodingSettings:
    """Tests for transcoding settings."""

    @pytest.mark.asyncio
    async def test_get_transcoding_settings_defaults(
        self, system_settings: SettingsSections
    ):
        """Test default transcoding settings."""
        result = await system_settings.get_transcoding_settings()

        assert result["enabled"] is False
        assert result["max_resolution"] == "1080p"
        assert "hardware_acceleration" not in result
        assert "hardware_acceleration_device" not in result
        assert result["ffmpeg_image"] is None

    @pytest.mark.asyncio
    async def test_update_transcoding_settings(
        self, system_settings: SettingsSections
    ):
        """Test updating transcoding settings."""
        result = await system_settings.update_transcoding_settings(
            enabled=True,
            max_resolution="4k",
            ffmpeg_image="lscr.io/linuxserver/ffmpeg:7.0",
        )

        assert result["enabled"] is True
        assert result["max_resolution"] == "4k"
        assert result["ffmpeg_image"] == "lscr.io/linuxserver/ffmpeg:7.0"
        reset = await system_settings.update_transcoding_settings(ffmpeg_image=None)
        assert reset["ffmpeg_image"] is None


class TestSettingsIntegration:
    """Integration tests across multiple setting categories."""

    @pytest.mark.asyncio
    async def test_full_settings_roundtrip(
        self, system_settings: SettingsSections, monkeypatch
    ):
        """Test a full get-update-get cycle across all settings categories."""
        monkeypatch.setattr(settings.invites, "enabled", True)
        await system_settings.update_network_settings(
            enable_https=True, remote_access_enabled=False
        )
        await system_settings.update_transcoding_settings(enabled=True)
        await system_settings.update_invite_enabled(invites_enabled=False)

        # Verify all changes persisted
        network = await system_settings.get_network_settings()
        assert network["enable_https"] is True
        assert network["remote_access_enabled"] is False

        transcoding = await system_settings.get_transcoding_settings()
        assert transcoding["enabled"] is True

        invites = await system_settings.get_invite_enabled()
        assert invites["invites_enabled"] is settings.invites.enabled is False


@pytest.mark.asyncio
async def test_transcoding_batch_preserves_false_zero_and_empty(system_settings, db_session, monkeypatch):
    commit = AsyncMock(wraps=db_session.commit)
    monkeypatch.setattr(db_session, "commit", commit)
    result = await system_settings.update_transcoding_settings(
        enabled=False, default_crf=0, allowed_audio_codecs=[], trickplay_cache_max_gb=0
    )
    commit.assert_awaited_once()
    assert result["enabled"] is False
    assert result["default_crf"] == 0
    assert result["allowed_audio_codecs"] == []
    assert result["trickplay_cache_max_gb"] == 0
    with pytest.raises(ValueError):
        await system_settings.update_transcoding_settings(enabled=True, trickplay_cache_max_gb=-1)
    commit.assert_awaited_once()
