"""Tests for the Settings API endpoints (/api/settings/*)."""

import pytest
from httpx import AsyncClient

from streamarr.core.config import settings
from streamarr.modules.users.models.user import User

# ============================================================================
# SUBSCRIPTION SETTINGS
# ============================================================================


class TestSubscriptionSettings:
    async def test_get_subscription_unauthenticated(self, client: AsyncClient):
        resp = await client.get("/api/settings/subscriptions")
        assert resp.status_code == 401

    async def test_get_subscription_as_user(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get("/api/settings/subscriptions", headers=user_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "subscriptions_enabled" in data

    async def test_get_subscription_settings(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.get("/api/settings/subscriptions", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "subscriptions_enabled" in data

    async def test_update_subscription_forbidden_for_user(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.put(
            "/api/settings/subscriptions",
            headers=user_headers,
            json={"subscriptions_enabled": True},
        )
        assert resp.status_code == 403

    async def test_update_subscription_settings(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.put(
            "/api/settings/subscriptions",
            headers=admin_headers,
            json={"subscriptions_enabled": True},
        )
        assert resp.status_code == 200

    async def test_update_and_verify_subscription(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        await client.put(
            "/api/settings/subscriptions",
            headers=admin_headers,
            json={"subscriptions_enabled": False},
        )
        resp = await client.get("/api/settings/subscriptions", headers=admin_headers)
        assert resp.json()["subscriptions_enabled"] is False


# ============================================================================
# INVITE SETTINGS
# ============================================================================


class TestInviteSettings:
    async def test_get_invite_unauthenticated(self, client: AsyncClient):
        resp = await client.get("/api/settings/invites")
        assert resp.status_code == 401

    async def test_get_invite_as_user(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get("/api/settings/invites", headers=user_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "invites_enabled" in data

    async def test_get_invite_settings(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.get("/api/settings/invites", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "invites_enabled" in data

    async def test_update_invite_forbidden_for_user(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.put(
            "/api/settings/invites",
            headers=user_headers,
            json={"invites_enabled": True},
        )
        assert resp.status_code == 403

    async def test_update_invite_settings(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.put(
            "/api/settings/invites",
            headers=admin_headers,
            json={"invites_enabled": True},
        )
        assert resp.status_code == 200

    async def test_update_and_verify_invite(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        await client.put(
            "/api/settings/invites",
            headers=admin_headers,
            json={"invites_enabled": False},
        )
        resp = await client.get("/api/settings/invites", headers=admin_headers)
        assert resp.json()["invites_enabled"] is False


# ============================================================================
# TRANSCODING SETTINGS
# ============================================================================


class TestTranscodingSettings:
    async def test_unset_rate_is_preserved_and_null_restores_constant_quality(
        self, client: AsyncClient, admin_headers
    ):
        async def update(**payload):
            return await client.put(
                "/api/settings/transcoding", json=payload, headers=admin_headers
            )

        assert (await update(default_video_bitrate="5000k")).status_code == 200
        assert (await update(enabled=True)).json()["default_video_bitrate"] == "5000k"
        cleared = await update(default_video_bitrate=None, default_crf=19)
        assert cleared.json()["default_video_bitrate"] is None
        assert cleared.json()["default_crf"] == 19
        assert (await update(ffmpeg_image="example.org/foreign:1")).status_code == 422
        assert (await update(hardware_acceleration=True)).status_code == 422

    async def test_get_transcoding_unauthenticated(self, client: AsyncClient):
        resp = await client.get("/api/settings/transcoding")
        assert resp.status_code == 401

    async def test_get_transcoding_as_user(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get("/api/settings/transcoding", headers=user_headers)
        assert resp.status_code == 200

    async def test_get_transcoding_settings(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.get("/api/settings/transcoding", headers=admin_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "enabled" in data
        assert "max_resolution" in data
        assert {
            "hardware_acceleration",
            "hardware_acceleration_device",
            "temp_path",
        }.isdisjoint(data)
        assert "allowed_video_codecs" in data

    async def test_update_transcoding_forbidden_for_user(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.put(
            "/api/settings/transcoding",
            headers=user_headers,
            json={"enabled": True},
        )
        assert resp.status_code == 403

    async def test_update_transcoding_settings(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.put(
            "/api/settings/transcoding",
            headers=admin_headers,
            json={"enabled": True, "max_resolution": "1080p"},
        )
        assert resp.status_code == 200

    async def test_update_transcoding_codecs(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.put(
            "/api/settings/transcoding",
            headers=admin_headers,
            json={
                "allowed_video_codecs": ["h264", "h265"],
                "allowed_audio_codecs": ["aac", "opus"],
            },
        )
        assert resp.status_code == 200


# ============================================================================
# SYSTEM SETTINGS
# ============================================================================


class TestSystemSettings:
    async def test_get_system_unauthenticated(self, client: AsyncClient):
        resp = await client.get("/api/settings/system")
        assert resp.status_code == 401

    async def test_get_system_as_user(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get("/api/settings/system", headers=user_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert "site_name" in data
        assert "locale" in data

    async def test_desktop_update_policy_follows_installed_version(
        self, client: AsyncClient, user_headers, admin_headers, monkeypatch
    ):
        from streamarr.core import version

        monkeypatch.setattr(version, "version", lambda _: "2027.1.0b3")
        expected = {"minimum": "2026.12.0-beta.2", "recommended": "2027.1.0-beta.3"}
        response = await client.get("/api/settings/system", headers=user_headers)
        assert response.json()["desktop_update"] == expected
        # The recommendation and the download origin are never writable settings.
        response = await client.put(
            "/api/settings/system",
            headers=admin_headers,
            json={"site_name": "Library", "desktop_update": {"recommended": "2027.4.0"}},
        )
        assert response.json()["desktop_update"] == expected
        monkeypatch.setattr(version, "version", lambda _: "2027.1.0")
        response = await client.get("/api/settings/system", headers=user_headers)
        assert response.json()["desktop_update"]["recommended"] == "2027.1.0"

    async def test_update_system_forbidden_for_user(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.put(
            "/api/settings/system",
            headers=user_headers,
            json={"site_name": "Test"},
        )
        assert resp.status_code == 403

    async def test_update_system_settings(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.put(
            "/api/settings/system",
            headers=admin_headers,
            json={"site_name": "My Media Server", "locale": "en-US"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["site_name"] == "My Media Server"
        assert data["locale"] == "en-US"

    @pytest.mark.parametrize(
        "address",
        [
            "server",
            "https:server",
            "https:///server",
            "ftp://server",
            "https://user@server",
            "https://server?q=1",
            "https://server#",
            "https://ser ver",
            "https://server\\path",
            "https://server:99999",
            "https://server/path",
            "https://server/a/..",
        ],
    )
    async def test_invalid_public_address_is_not_saved(
        self, client, admin_headers, address
    ):
        response = await client.put(
            "/api/settings/system", headers=admin_headers, json={"app_url": address}
        )
        assert response.status_code == 422

    async def test_can_normalize_and_clear_public_address(
        self, client, admin_headers, monkeypatch
    ):
        from streamarr.core.config import connection_settings, get_app_url

        monkeypatch.setattr(
            connection_settings, "app_url", "https://deployment.example.org/"
        )
        monkeypatch.setattr(settings, "app_url", "")
        for value, expected in (
            ("https://Media.example.org:443/", "https://media.example.org"),
            ("http://127.0.0.1:8080", "http://127.0.0.1:8080"),
            ("https://[::1]:8443/", "https://[::1]:8443"),
            ("", ""),
        ):
            response = await client.put(
                "/api/settings/system", headers=admin_headers, json={"app_url": value}
            )
            assert response.status_code == 200
            assert response.json()["app_url"] == expected
            assert get_app_url() == (expected or "https://deployment.example.org")

    async def test_update_and_verify_system(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        await client.put(
            "/api/settings/system",
            headers=admin_headers,
            json={"site_name": "Custom Name"},
        )
        resp = await client.get("/api/settings/system", headers=admin_headers)
        assert resp.json()["site_name"] == "Custom Name"


# ============================================================================
# STORAGE SETTINGS
# ============================================================================


class TestAutomationSettings:
    async def test_get_and_update_library_scan_interval(
        self, client: AsyncClient, admin_headers
    ):
        get_response = await client.get(
            "/api/settings/automation", headers=admin_headers
        )
        assert get_response.status_code == 200
        assert get_response.json()["library_scan_interval_hours"] == 12

        update_response = await client.put(
            "/api/settings/automation",
            headers=admin_headers,
            json={"library_scan_interval_hours": 6},
        )
        assert update_response.status_code == 200
        assert update_response.json()["library_scan_interval_hours"] == 6

    async def test_rejects_invalid_library_scan_interval(
        self, client: AsyncClient, admin_headers
    ):
        response = await client.put(
            "/api/settings/automation",
            headers=admin_headers,
            json={"library_scan_interval_hours": 0},
        )
        assert response.status_code == 422


class TestStorageSettings:
    async def test_get_storage_unauthenticated(self, client: AsyncClient):
        resp = await client.get("/api/settings/storage")
        assert resp.status_code == 401

    async def test_get_storage_forbidden_for_user(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get("/api/settings/storage", headers=user_headers)
        assert resp.status_code == 403

    async def test_get_storage_settings(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.get("/api/settings/storage", headers=admin_headers)
        assert resp.status_code == 200

    async def test_update_storage_forbidden_for_user(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.put(
            "/api/settings/storage",
            headers=user_headers,
            json={"temp_max_age_hours": 4.0},
        )
        assert resp.status_code == 403

    async def test_update_storage_settings(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.put(
            "/api/settings/storage",
            headers=admin_headers,
            json={
                "temp_max_age_hours": 6.0,
                "download_record_max_age_days": 60,
                "cleanup_orphaned_files": True,
            },
        )
        assert resp.status_code == 200


# ============================================================================
# STORAGE OVERVIEW & CLEANUP
# ============================================================================


class TestStorageOverviewAndCleanup:
    async def test_get_storage_overview(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        """GET /settings/storage/overview returns disk usage."""
        resp = await client.get(
            "/api/settings/storage/overview", headers=admin_headers
        )
        assert resp.status_code == 200

    async def test_get_storage_overview_forbidden(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        """Regular user cannot get storage overview."""
        resp = await client.get(
            "/api/settings/storage/overview", headers=user_headers
        )
        assert resp.status_code == 403

    async def test_trigger_cleanup(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        """POST /settings/storage/cleanup triggers manual cleanup."""
        resp = await client.post(
            "/api/settings/storage/cleanup", headers=admin_headers
        )
        assert resp.status_code == 200

    async def test_trigger_cleanup_forbidden(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        """Regular user cannot trigger cleanup."""
        resp = await client.post(
            "/api/settings/storage/cleanup", headers=user_headers
        )
        assert resp.status_code == 403
