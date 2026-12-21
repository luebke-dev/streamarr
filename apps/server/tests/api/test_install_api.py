"""Tests for the install API endpoints."""

import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient

from streamarr.modules.auth.security.jwt_handler import jwt_handler
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.settings.models.setting import WIZARD_COMPLETED
from streamarr.modules.settings.services.store import SettingsService
from streamarr.runtime.models import User

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def setup_headers():
    from streamarr.modules.setup.services.setup_key import (
        issue_setup_key,
        revoke_setup_key,
    )

    try:
        yield {"X-Streamarr-Setup-Key": await issue_setup_key()}
    finally:
        await revoke_setup_key()



# ---------------------------------------------------------------------------
# GET /api/install/status
# ---------------------------------------------------------------------------
class TestGetInstallationStatus:
    async def test_status_not_installed(self, client: AsyncClient):
        """Returns installed=False and has_users=False when no users exist."""
        resp = await client.get("/api/install/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["installed"] is False
        assert data["has_users"] is False
        assert data["site_name"] is None

    async def test_status_installed(self, client: AsyncClient, db_session):
        """Returns installed=True and has_users=True when at least one user exists."""
        user = User(
            guid=uuid.uuid4(),
            email="installed@example.com",
            first_name="Admin",
            last_name="User",
            is_active=True,
            is_superuser=True,
            hashed_password="hashed",
        )
        db_session.add(user)
        await db_session.commit()

        resp = await client.get("/api/install/status")
        assert resp.status_code == 200
        data = resp.json()
        assert data["installed"] is True
        assert data["has_users"] is True


@pytest.fixture
async def onboarding(db_session):
    await SettingsService(db_session).set(WIZARD_COMPLETED, False)


class TestInstallWizardStatus:
    async def test_wizard_status_before_setup(self, setup_headers, client: AsyncClient):
        resp = await client.get("/api/install/wizard", headers=setup_headers)

        assert resp.status_code == 200
        data = resp.json()
        assert data["installed"] is False
        assert data["current_step"] == "admin_user"
        steps = {step["id"]: step for step in data["steps"]}
        assert steps["system"]["details"]["database"] is True
        assert "free_bytes" not in steps["system"]["details"]
        assert steps["admin_user"]["complete"] is False
        assert steps["libraries"]["complete"] is False

    @pytest.mark.usefixtures("onboarding")
    async def test_wizard_status_reports_configured_steps(
        self, client: AsyncClient, db_session
    ):
        user = User(
            guid=uuid.uuid4(),
            email="installed@example.com",
            first_name="Admin",
            last_name="User",
            is_active=True,
            is_superuser=True,
            hashed_password="hashed",
        )
        library = Library(
            guid=uuid.uuid4(),
            name="Movies",
            type="MOVIES",
            plugin_id="movies",
            path="/data/movies",
            enabled=True,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        db_session.add(user)
        db_session.add(library)
        await db_session.commit()

        from .conftest import auth_headers

        assert (await client.get("/api/install/wizard")).status_code == 401
        resp = await client.get("/api/install/wizard", headers=auth_headers(user))

        assert resp.status_code == 200
        data = resp.json()
        steps = {step["id"]: step for step in data["steps"]}
        assert data["installed"] is True
        assert "free_bytes" in steps["system"]["details"]
        assert steps["admin_user"]["complete"] is True
        assert steps["libraries"]["complete"] is True
        assert steps["libraries"]["details"]["library_count"] == 1


class TestInstallWizardRoutes:
    async def test_wizard_configuration_before_setup_with_key(
        self, setup_headers, client: AsyncClient
    ):
        resp = await client.get("/api/install/wizard/configuration", headers=setup_headers)

        assert resp.status_code == 200
        data = resp.json()
        assert data["server_name"] == "Streamarr"
        assert data["ui_culture"] == "de-DE"

    async def test_wizard_configuration_updates_existing_settings(
        self, setup_headers, client: AsyncClient, db_session
    ):
        payload = {
            "server_name": "New Server",
            "ui_culture": "en-US",
            "metadata_country_code": "US",
            "preferred_metadata_language": "en",
        }

        resp = await client.post("/api/install/wizard/configuration", headers=setup_headers, json=payload)

        assert resp.status_code == 204
        service = SettingsService(db_session)
        assert await service.get("system.site_name") == "New Server"
        assert await service.get("system.locale") == "en-US"
        assert await service.get("metadata.country_code") == "US"
        assert await service.get("metadata.preferred_language") == "en"

    async def test_wizard_routes_require_admin_after_setup(
        self, client: AsyncClient, test_superuser: User, test_user: User, user_headers
    ):
        unauthenticated = await client.get("/api/install/wizard/configuration")
        forbidden = await client.get(
            "/api/install/wizard/configuration", headers=user_headers
        )

        assert unauthenticated.status_code == 401
        assert forbidden.status_code == 403

    @pytest.mark.usefixtures("onboarding")
    async def test_wizard_configuration_allows_admin_during_onboarding(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.get(
            "/api/install/wizard/configuration", headers=admin_headers
        )

        assert resp.status_code == 200
        assert resp.json()["server_name"] == "Streamarr"

        remote = await client.get(
            "/api/install/wizard/configuration",
            headers={**admin_headers, "X-Streamarr-Remote": "1"},
        )
        assert remote.status_code == 403

    @pytest.mark.usefixtures("onboarding")
    async def test_wizard_remote_access_updates_existing_network_setting(
        self, client: AsyncClient, test_superuser: User, admin_headers, db_session
    ):
        resp = await client.post(
            "/api/install/wizard/remote-access",
            json={"enable_remote_access": False},
            headers=admin_headers,
        )

        assert resp.status_code == 204
        assert await SettingsService(db_session).get("network.remote_access_enabled") is False

    @pytest.mark.usefixtures("onboarding")
    async def test_wizard_user_reads_first_user(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.get("/api/install/wizard/user", headers=admin_headers)

        assert resp.status_code == 200
        assert resp.json()["name"] == test_superuser.first_name
        assert resp.json()["password"] is None

    @pytest.mark.usefixtures("onboarding")
    async def test_wizard_user_update_changes_first_user(
        self, client: AsyncClient, test_superuser: User, admin_headers, db_session
    ):
        resp = await client.post(
            "/api/install/wizard/user",
            json={"name": "Captain", "password": "NewPassword123!"},
            headers=admin_headers,
        )

        assert resp.status_code == 204
        await db_session.refresh(test_superuser)
        assert test_superuser.first_name == "Captain"
        assert test_superuser.preferred_username == "Captain"
        assert jwt_handler.verify_password(
            "NewPassword123!", test_superuser.hashed_password
        )

    @pytest.mark.usefixtures("onboarding")
    async def test_wizard_user_update_requires_password(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.post(
            "/api/install/wizard/user",
            json={"name": "Captain", "password": ""},
            headers=admin_headers,
        )

        assert resp.status_code == 400

    @pytest.mark.usefixtures("onboarding")
    async def test_wizard_complete_marks_wizard_completed(
        self, client: AsyncClient, test_superuser: User, admin_headers, db_session
    ):
        resp = await client.post("/api/install/wizard/complete", headers=admin_headers)

        assert resp.status_code == 204
        assert await SettingsService(db_session).get(
            "system.install_wizard_completed"
        ) is True


# ---------------------------------------------------------------------------
# POST /api/install/setup
# ---------------------------------------------------------------------------
class TestInitialSetup:
    _VALID_PAYLOAD = {
        "email": "admin@example.com",
        "password": "Admin123!",
        "first_name": "Admin",
        "last_name": "User",
        "site_name": "My Media Server",
        "locale": "en-US",
    }

    async def test_setup_success(self, setup_headers, client: AsyncClient):
        """Creates the first admin user and returns success response."""
        resp = await client.post("/api/install/setup", headers=setup_headers, json=self._VALID_PAYLOAD)
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert data["user_email"] == "admin@example.com"
        assert data["site_name"] == "My Media Server"

    async def test_graphics_choices(self, setup_headers, client, db_session):

        payload = dict(self._VALID_PAYLOAD, graphics={"gaming": "/dev/dri/renderD128"})
        assert (await client.post("/api/install/setup", headers=setup_headers, json=payload)).status_code == 422
        payload["graphics"] = {"gaming": "cpu", "video": "cpu", "ai": "cpu"}
        assert (await client.post("/api/install/setup", headers=setup_headers, json=payload)).status_code == 200
        service = SettingsService(db_session)
        from streamarr.modules.computing.services import runners

        (primary,) = await runners.registry(db_session)
        assert primary.id == runners.PRIMARY
        assert primary.gaming_gpu == primary.video_gpu == "cpu"
        assert await service.get("computing.ai_device") == "cpu"

    async def test_setup_success_default_site_name(self, setup_headers, client: AsyncClient):
        """When site_name is omitted, defaults to 'Streamarr'."""
        payload = {
            "email": "admin@example.com",
            "password": "Admin123!",
            "first_name": "Admin",
            "last_name": "User",
        }
        resp = await client.post("/api/install/setup", headers=setup_headers, json=payload)
        assert resp.status_code == 200
        data = resp.json()
        assert data["site_name"] == "Streamarr"

    async def test_setup_already_installed(
        self, client: AsyncClient, db_session
    ):
        """Returns 403 when a user already exists (system already set up)."""
        user = User(
            guid=uuid.uuid4(),
            email="existing@example.com",
            first_name="Existing",
            last_name="Admin",
            is_active=True,
            is_superuser=True,
            hashed_password="hashed",
        )
        db_session.add(user)
        await db_session.commit()

        resp = await client.post("/api/install/setup", json=self._VALID_PAYLOAD)
        assert resp.status_code == 403

    async def test_setup_password_too_short(self, client: AsyncClient):
        """Returns 422 when the password is shorter than 8 characters."""
        payload = {**self._VALID_PAYLOAD, "password": "Ab1"}
        resp = await client.post("/api/install/setup", json=payload)
        assert resp.status_code == 422

    async def test_setup_password_no_uppercase(self, client: AsyncClient):
        """Returns 422 when the password has no uppercase letter."""
        payload = {**self._VALID_PAYLOAD, "password": "admin123!"}
        resp = await client.post("/api/install/setup", json=payload)
        assert resp.status_code == 422

    async def test_setup_password_no_lowercase(self, client: AsyncClient):
        """Returns 422 when the password has no lowercase letter."""
        payload = {**self._VALID_PAYLOAD, "password": "ADMIN123!"}
        resp = await client.post("/api/install/setup", json=payload)
        assert resp.status_code == 422

    async def test_setup_password_no_digit(self, client: AsyncClient):
        """Returns 422 when the password has no digit."""
        payload = {**self._VALID_PAYLOAD, "password": "AdminPass!"}
        resp = await client.post("/api/install/setup", json=payload)
        assert resp.status_code == 422

    async def test_setup_invalid_email(self, client: AsyncClient):
        """Returns 422 when the email is not a valid address."""
        payload = {**self._VALID_PAYLOAD, "email": "not-an-email"}
        resp = await client.post("/api/install/setup", json=payload)
        assert resp.status_code == 422

    async def test_setup_email_already_in_use(self, setup_headers, client: AsyncClient):
        """Returns 400 when the email is already taken (mocked duplicate check)."""
        from streamarr.core.database import get_db_session
        from streamarr.runtime.api import app

        mock_db = AsyncMock()
        mock_db.get_bind = MagicMock()

        mock_db.scalar.return_value = None
        marker_result = MagicMock()
        marker_result.all.return_value = []

        # Simulate the duplicate email check seeing a concurrently created account.
        email_result = MagicMock()
        email_result.scalar_one_or_none.return_value = MagicMock()

        mock_db.execute = AsyncMock(side_effect=[marker_result, email_result])

        async def _mock_db():
            yield mock_db

        original = app.dependency_overrides.get(get_db_session)
        app.dependency_overrides[get_db_session] = _mock_db
        try:
            resp = await client.post("/api/install/setup", headers=setup_headers, json=self._VALID_PAYLOAD)
            assert resp.status_code == 400
        finally:
            if original is not None:
                app.dependency_overrides[get_db_session] = original
            else:
                app.dependency_overrides.pop(get_db_session, None)

    async def test_setup_db_exception_returns_500(self, setup_headers, client: AsyncClient):
        """Returns 500 when an unexpected exception occurs during DB operations."""
        from streamarr.modules.setup.routes.install import jwt_handler

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                jwt_handler,
                "get_password_hash",
                lambda v: (_ for _ in ()).throw(Exception("DB failure")),
            )
            resp = await client.post("/api/install/setup", headers=setup_headers, json=self._VALID_PAYLOAD)
        assert resp.status_code == 500

async def test_setup_key_is_required_rotatable_and_revoked(client, setup_headers):
    from fastapi import HTTPException

    from streamarr.modules.setup.services.setup_key import (
        issue_setup_key,
        require_setup_key,
    )

    payload = TestInitialSetup._VALID_PAYLOAD
    for headers in ({}, {"X-Streamarr-Setup-Key": "wrong"}):
        assert (await client.get("/api/install/wizard", headers=headers)).status_code == 403
        assert (await client.post("/api/install/wizard/complete", headers=headers)).status_code == 403
        assert (await client.post("/api/install/setup", headers=headers, json=payload)).status_code == 403
    new = await issue_setup_key()
    assert (await client.get("/api/install/wizard", headers=setup_headers)).status_code == 403
    headers = {"X-Streamarr-Setup-Key": new}
    assert (await client.get("/api/install/wizard", headers=headers)).status_code == 200
    assert (await client.post("/api/install/setup", headers=headers, json=payload)).status_code == 200
    with pytest.raises(HTTPException):
        await require_setup_key(new)
    assert (await client.get("/api/install/wizard", headers=headers)).status_code == 401
    assert (await client.post("/api/install/setup", headers=headers, json=payload)).status_code == 403


async def test_first_admin_onboarding_closes_all_wizard_endpoints(client, db_session, setup_headers):
    from sqlalchemy import select

    from .conftest import auth_headers

    url = "/api/install/wizard"
    assert (await client.post(f"{url}/complete", headers=setup_headers)).status_code == 403
    created = await client.post("/api/install/setup", headers=setup_headers, json=TestInitialSetup._VALID_PAYLOAD)
    assert created.status_code == 200
    user = (await db_session.execute(select(User))).scalar_one()
    headers = auth_headers(user)
    assert (await client.get(url, headers=headers)).status_code == 200
    assert (await client.post(f"{url}/complete", headers=headers)).status_code == 204
    for path in ("", "/user", "/configuration"):
        assert (await client.get(url + path, headers=headers)).status_code == 403
    for path, body in (
        ("/complete", {}),
        ("/configuration", {"server_name": "Changed"}),
        ("/user", {"name": "Changed", "password": "OtherPassword1!"}),
        ("/remote-access", {"enable_remote_access": True}),
    ):
        assert (await client.post(url + path, headers=headers, json=body)).status_code == 403
    assert (await client.get("/api/settings/system", headers=headers)).status_code == 200

    # A local setup key cannot bootstrap the same installation after account removal.
    await db_session.delete(user)
    await db_session.commit()
    assert (await client.get("/api/install/status")).json()["installed"] is True
    from streamarr.modules.setup.services.setup_key import issue_setup_key

    result = await client.post(
        "/api/install/setup",
        headers={"X-Streamarr-Setup-Key": await issue_setup_key()},
        json=TestInitialSetup._VALID_PAYLOAD,
    )
    assert result.status_code == 403


async def test_existing_install_without_marker_stays_closed(client, admin_headers):
    assert (await client.get("/api/install/wizard", headers=admin_headers)).status_code == 403


async def test_config_import_cannot_reset_local_installation_state(client, db_session, admin_headers):
    state = await SettingsService(db_session).set(WIZARD_COMPLETED, True)
    migrated = await client.post(
        "/api/backups/settings/restore", headers=admin_headers,
        json={"settings": {WIZARD_COMPLETED: False, "system.installed": False, "system.site_name": "Migrated"}},
    )
    assert migrated.status_code == 200
    assert migrated.json()["skipped_count"] == 2
    assert migrated.json()["restored_count"] == 1
    for key in (WIZARD_COMPLETED, "renamed"):
        row = {"id": str(state.id), "key": key, "value": False}
        snapshot = await client.post(
            "/api/backups/database/restore", headers=admin_headers,
            json={"tables": {"settings": [row]}, "dry_run": False},
        )
        assert snapshot.status_code == 200
        assert snapshot.json()["skipped_rows"] == 1
    await db_session.refresh(state)
    assert state.key == WIZARD_COMPLETED and state.value is True
    assert (await client.get("/api/install/wizard", headers=admin_headers)).status_code == 403
