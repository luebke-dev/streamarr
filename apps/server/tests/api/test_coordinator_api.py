"""Tests for coordinator API endpoints (/api/coordinator/*)."""

import json
import time
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.artwork.models.overlay import OverlayMediaScope, OverlayTemplate
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.media.models.media import MediaItem, MediaType
from streamarr.modules.users.models.user import User


@pytest.fixture
async def game_card_switches(db_session):
    rows = [
        OverlayTemplate(
            name=field,
            media_scope=OverlayMediaScope.GAME,
            badge=field,
            enabled=True,
            is_system=True,
            continue_card=True,
        )
        for field in ("year", "live_preview")
    ]
    db_session.add_all(rows)
    await db_session.commit()
    return rows


@pytest.fixture
async def movie_media(db_session: AsyncSession) -> MediaItem:
    _now = datetime.now(UTC)
    library = Library(
        guid=uuid.uuid4(),
        name="Movies Library",
        type="MOVIES",
        plugin_id="movies",
        path="/library/movies",
        enabled=True,
        created_at=_now,
        updated_at=_now,
    )
    db_session.add(library)
    await db_session.flush()

    media = MediaItem(
        guid=uuid.uuid4(),
        title="Test Movie",
        media_type=MediaType.MOVIES,
        library_guid=library.guid,
    )
    db_session.add(media)
    await db_session.commit()
    await db_session.refresh(media)
    return media


# ---------------------------------------------------------------------------
# POST /api/coordinator/launch/{media_id}
# ---------------------------------------------------------------------------
class TestCoordinatorLaunch:
    async def test_launch_success(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
        game_media: MediaItem,
    ):
        with patch(
            "streamarr.modules.gaming.routes.coordinator.launch_session",
            new_callable=AsyncMock,
            return_value={
                "session_id": "sess-123",
                "websocket_url": "ws://localhost:8009/api/coordinator-ws/sess-123",
                "ws_ticket": "ws-ticket-abc",
                "ice_servers": [],
            },
        ):
            resp = await client.post(
                f"/api/coordinator/launch/{game_media.guid}",
                json={"width": 1920, "height": 1080, "fps": 60, "bitrate_kbps": 10000},
                headers=user_headers,
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["session_id"] == "sess-123"
            assert data["websocket_url"] == "ws://localhost:8009/api/coordinator-ws/sess-123"
            assert data["ws_ticket"] == "ws-ticket-abc"

    async def test_launch_passes_media_id_for_atomic_bookkeeping(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
        game_media: MediaItem,
    ):
        """The endpoint delegates bookkeeping to launch_session via media_id
        (single record_session path with built-in rollback)."""
        launch_mock = AsyncMock(
            return_value={
                "session_id": "sess-123",
                "websocket_url": "ws://x",
                "ws_ticket": "",
                "ice_servers": [],
            }
        )
        with patch("streamarr.modules.gaming.routes.coordinator.launch_session", launch_mock):
            resp = await client.post(
                f"/api/coordinator/launch/{game_media.guid}",
                json={"width": 1920, "height": 1080, "fps": 60, "bitrate_kbps": 10000},
                headers=user_headers,
            )

        assert resp.status_code == 200
        assert launch_mock.await_args.kwargs["media_id"] == str(game_media.guid)

    async def test_launch_uses_game_docker_image(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
        game_media: MediaItem,
    ):
        game_media.extra_data = json.dumps(
            {"coordinator": {"docker_image": "ghcr.io/example/game-runtime:latest"}}
        )
        db_session.add(game_media)
        await db_session.commit()
        await db_session.refresh(game_media)

        launch_mock = AsyncMock(
            return_value={
                "session_id": "sess-123",
                "websocket_url": "ws://localhost:8009/api/coordinator-ws/sess-123",
                "ws_ticket": "ws-ticket-abc",
                "ice_servers": [],
            }
        )
        with patch("streamarr.modules.gaming.routes.coordinator.launch_session", launch_mock):
            resp = await client.post(
                f"/api/coordinator/launch/{game_media.guid}",
                json={"width": 1920, "height": 1080, "fps": 60, "bitrate_kbps": 10000},
                headers=user_headers,
            )

        assert resp.status_code == 200
        assert launch_mock.await_args.kwargs["docker_image"] == (
            "ghcr.io/example/game-runtime:latest"
        )

    async def test_launch_rejects_invalid_game_docker_image(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
        game_media: MediaItem,
    ):
        game_media.extra_data = json.dumps(
            {"coordinator": {"docker_image": "https://example.com/image"}}
        )
        db_session.add(game_media)
        await db_session.commit()
        await db_session.refresh(game_media)

        with patch(
            "streamarr.modules.gaming.routes.coordinator.launch_session", new_callable=AsyncMock
        ) as launch_mock:
            resp = await client.post(
                f"/api/coordinator/launch/{game_media.guid}",
                json={"width": 1920, "height": 1080, "fps": 60, "bitrate_kbps": 10000},
                headers=user_headers,
            )

        assert resp.status_code == 400
        assert "Docker image" in resp.json()["detail"]
        launch_mock.assert_not_awaited()

    async def test_launch_media_not_found(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        fake_id = uuid.uuid4()
        resp = await client.post(
            f"/api/coordinator/launch/{fake_id}",
            json={"width": 1920, "height": 1080, "fps": 60, "bitrate_kbps": 10000},
            headers=user_headers,
        )
        assert resp.status_code == 404

    async def test_launch_not_a_game(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
        movie_media: MediaItem,
    ):
        resp = await client.post(
            f"/api/coordinator/launch/{movie_media.guid}",
            json={"width": 1920, "height": 1080, "fps": 60, "bitrate_kbps": 10000},
            headers=user_headers,
        )
        assert resp.status_code == 400
        assert "only available for games" in resp.json()["detail"]

    async def test_launch_denies_disallowed_games_library(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
        game_media: MediaItem,
    ):
        test_user.allowed_libraries = ["movies"]
        db_session.add(test_user)
        await db_session.commit()

        resp = await client.post(
            f"/api/coordinator/launch/{game_media.guid}",
            json={"width": 1920, "height": 1080, "fps": 60, "bitrate_kbps": 10000},
            headers=user_headers,
        )
        assert resp.status_code == 403

    @pytest.mark.parametrize("min_age", [None, 18])
    async def test_launch_denies_parental_blocked_game(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        user_headers,
        game_media: MediaItem,
        min_age,
    ):
        test_user.parental_max_age = 12
        game_media.min_age = min_age
        db_session.add_all([test_user, game_media])
        await db_session.commit()

        resp = await client.post(
            f"/api/coordinator/launch/{game_media.guid}",
            json={"width": 1920, "height": 1080, "fps": 60, "bitrate_kbps": 10000},
            headers=user_headers,
        )
        assert resp.status_code == 403

        preflight = await client.post(
            f"/api/coordinator/preflight/{game_media.guid}",
            headers={**user_headers, "X-Streamarr-Remote": "1"},
        )
        assert preflight.status_code == 403

        record = {"user_id": str(test_user.guid), "media_id": str(game_media.guid)}
        with patch("streamarr.modules.gaming.routes.coordinator.get_session_record", return_value=record):
            reconnect = await client.post(
                "/api/coordinator/reconnect", json={"session_id": "sess-123"}, headers=user_headers
            )
        assert reconnect.status_code == 403

        with (
            patch("streamarr.modules.gaming.services.session_updates.owned_sessions", return_value=([record], [])),
            patch("streamarr.modules.gaming.routes.coordinator.preview_ticket") as ticket,
        ):
            cards = await client.get(
                "/api/coordinator/sessions?previews=true&live_preview=true", headers=user_headers,
            )
            assert cards.status_code == 200 and cards.json() == []
            ticket.assert_not_called()

    async def test_launch_session_exception(
        self,
        client: AsyncClient,
        test_user: User,
        user_headers,
        game_media: MediaItem,
    ):
        with (
            patch("streamarr.modules.gaming.routes.coordinator.reserve_session_slot", return_value="placeholder"),
            patch("streamarr.modules.gaming.routes.coordinator.release_session_slot") as release,
            patch("streamarr.modules.gaming.routes.coordinator.launch_session", side_effect=RuntimeError("Container failed")),
        ):
            resp = await client.post(
                f"/api/coordinator/launch/{game_media.guid}",
                json={"width": 1920, "height": 1080, "fps": 60, "bitrate_kbps": 10000},
                headers=user_headers,
            )
            assert resp.status_code == 502
            assert "Coordinator running" in resp.json()["detail"]
            release.assert_awaited_once_with(str(test_user.guid), "placeholder")

    async def test_launch_unauthenticated(self, client: AsyncClient):
        resp = await client.post(
            f"/api/coordinator/launch/{uuid.uuid4()}",
            json={"width": 1920, "height": 1080, "fps": 60, "bitrate_kbps": 10000},
        )
        assert resp.status_code in (401, 403)

    async def test_launch_rejects_invalid_dimensions(
        self, client: AsyncClient, test_user: User, user_headers, game_media: MediaItem
    ):
        resp = await client.post(
            f"/api/coordinator/launch/{game_media.guid}",
            json={"width": 32, "height": 1080, "fps": 60, "bitrate_kbps": 10000},
            headers=user_headers,
        )
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# POST /api/coordinator/stop
# ---------------------------------------------------------------------------
class TestCoordinatorStop:
    async def test_stop_success(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        with patch(
            "streamarr.modules.gaming.services.session_control.stop_session",
            new_callable=AsyncMock,
            return_value={"status": "stopped"},
        ), patch(
            "streamarr.modules.gaming.services.session_control.get_session_record",
            new_callable=AsyncMock,
            return_value={"user_id": str(test_user.guid), "media_id": str(uuid.uuid4())},
        ):
            resp = await client.post(
                "/api/coordinator/stop",
                json={"session_id": "sess-123"},
                headers=user_headers,
            )
            assert resp.status_code == 200

    async def test_stop_exception(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        with patch(
            "streamarr.modules.gaming.services.session_control.stop_session",
            new_callable=AsyncMock,
            side_effect=RuntimeError("Stop failed"),
        ), patch(
            "streamarr.modules.gaming.services.session_control.get_session_record",
            new_callable=AsyncMock,
            return_value={"user_id": str(test_user.guid), "media_id": str(uuid.uuid4())},
        ):
            resp = await client.post(
                "/api/coordinator/stop",
                json={"session_id": "sess-123"},
                headers=user_headers,
            )
            assert resp.status_code == 502

    async def test_stop_unauthenticated(self, client: AsyncClient):
        resp = await client.post(
            "/api/coordinator/stop",
            json={"session_id": "sess-123"},
        )
        assert resp.status_code in (401, 403)

    async def test_stop_denies_other_user_session(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        with patch(
            "streamarr.modules.gaming.services.session_control.get_session_record",
            new_callable=AsyncMock,
            return_value={"user_id": str(uuid.uuid4()), "media_id": str(uuid.uuid4())},
        ):
            resp = await client.post(
                "/api/coordinator/stop",
                json={"session_id": "sess-123"},
                headers=user_headers,
            )
            assert resp.status_code == 403

    async def test_stop_unknown_session_fails_closed(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        """No Redis record => unknown session => 404, never proxied on."""
        with patch(
            "streamarr.modules.gaming.services.session_control.get_session_record",
            new_callable=AsyncMock,
            return_value=None,
        ), patch(
            "streamarr.modules.gaming.services.session_control.stop_session", new_callable=AsyncMock
        ) as stop_mock:
            resp = await client.post(
                "/api/coordinator/stop",
                json={"session_id": "sess-unknown"},
                headers=user_headers,
            )
            assert resp.status_code == 404
            stop_mock.assert_not_awaited()


# ---------------------------------------------------------------------------
# GET /api/coordinator/stats/{session_id}
# ---------------------------------------------------------------------------
class TestCoordinatorStats:
    async def test_stats_success(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        with patch(
            "streamarr.modules.gaming.routes.coordinator.get_stats",
            new_callable=AsyncMock,
            return_value={"cpu": 50.0, "memory": 1024},
        ), patch(
            "streamarr.modules.gaming.services.session_control.get_session_record",
            new_callable=AsyncMock,
            return_value={"user_id": str(test_user.guid), "media_id": str(uuid.uuid4())},
        ):
            resp = await client.get(
                "/api/coordinator/stats/sess-123",
                headers=user_headers,
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["cpu"] == 50.0

    async def test_stats_exception(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        with patch(
            "streamarr.modules.gaming.routes.coordinator.get_stats",
            new_callable=AsyncMock,
            side_effect=RuntimeError("Stats failed"),
        ), patch(
            "streamarr.modules.gaming.services.session_control.get_session_record",
            new_callable=AsyncMock,
            return_value={"user_id": str(test_user.guid), "media_id": str(uuid.uuid4())},
        ):
            resp = await client.get(
                "/api/coordinator/stats/sess-123",
                headers=user_headers,
            )
            assert resp.status_code == 502

    async def test_stats_unauthenticated(self, client: AsyncClient):
        resp = await client.get("/api/coordinator/stats/sess-123")
        assert resp.status_code in (401, 403)

    async def test_stats_denies_other_user_session(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        with patch(
            "streamarr.modules.gaming.services.session_control.get_session_record",
            new_callable=AsyncMock,
            return_value={"user_id": str(uuid.uuid4()), "media_id": str(uuid.uuid4())},
        ):
            resp = await client.get(
                "/api/coordinator/stats/sess-123",
                headers=user_headers,
            )
            assert resp.status_code == 403

    async def test_stats_unknown_session_fails_closed(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        """No Redis record => unknown session => 404, never proxied on."""
        with patch(
            "streamarr.modules.gaming.services.session_control.get_session_record",
            new_callable=AsyncMock,
            return_value=None,
        ), patch(
            "streamarr.modules.gaming.routes.coordinator.get_stats", new_callable=AsyncMock
        ) as stats_mock:
            resp = await client.get(
                "/api/coordinator/stats/sess-unknown",
                headers=user_headers,
            )
            assert resp.status_code == 404
            stats_mock.assert_not_awaited()


# ---------------------------------------------------------------------------
# POST /api/coordinator/steam/import  +  GET /api/coordinator/steam/status
# ---------------------------------------------------------------------------
class TestCoordinatorSteamImport:
    async def test_only_admins_can_publish_steam_launch_data(self, client, user_headers):
        response = await client.post("/api/coordinator/steam/import", headers=user_headers)
        assert response.status_code == 403

    @pytest.mark.parametrize("games", [None, []])
    async def test_import_no_inventory_returns_409(
        self, client: AsyncClient, admin_headers, games
    ):
        with patch(
            "streamarr.modules.gaming.services.launchers.steam_games", return_value=games
        ), patch(
            "streamarr.modules.gaming.routes.coordinator.import_steam_games", new_callable=AsyncMock
        ) as import_mock:
            resp = await client.post("/api/coordinator/steam/import", headers=admin_headers)

        assert resp.status_code == 409
        assert "Steam" in resp.json()["detail"]
        import_mock.assert_not_awaited()

    async def test_import_happy_path_calls_import_and_returns_counts(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        """Report with installed games => import_steam_games is called and counts
        are surfaced in the response."""
        games = [
            {"app_id": "440", "name": "Team Fortress 2", "installed": True},
            {"app_id": "570", "name": "Dota 2", "installed": True},
        ]
        import_mock = AsyncMock(
            return_value={
                "created": 1,
                "updated": 1,
                "skipped": 0,
                "items": ["guid-a", "guid-b"],
            }
        )
        with patch(
            "streamarr.modules.gaming.services.launchers.steam_games", return_value=games
        ), patch("streamarr.modules.gaming.routes.coordinator.import_steam_games", import_mock):
            resp = await client.post(
                "/api/coordinator/steam/import", headers=admin_headers
            )

        assert resp.status_code == 200
        data = resp.json()
        assert data["created"] == 1
        assert data["updated"] == 1
        assert data["skipped"] == 0
        assert data["read"] == 2
        assert data["items"] == ["guid-a", "guid-b"]
        # import_steam_games received the parsed game list.
        import_mock.assert_awaited_once()
        assert import_mock.await_args.args[1] == games

    async def test_import_unauthenticated(self, client: AsyncClient):
        resp = await client.post("/api/coordinator/steam/import")
        assert resp.status_code in (401, 403)


class TestCoordinatorSteamStatus:
    async def test_status_not_linked(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        with patch("streamarr.modules.gaming.services.launchers.steam_games", return_value=None):
            resp = await client.get(
                "/api/coordinator/steam/status", headers=user_headers
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["linked"] is False
        assert data["games"] == 0

    async def test_status_linked_reports_game_count(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        games = [
            {"app_id": "440", "name": "Team Fortress 2", "installed": True},
            {"app_id": "570", "name": "Dota 2", "installed": True},
            {"app_id": "620", "name": "Portal 2", "installed": True},
        ]
        with patch(
            "streamarr.modules.gaming.services.launchers.steam_games", return_value=games
        ):
            resp = await client.get(
                "/api/coordinator/steam/status", headers=user_headers
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["linked"] is True
        assert data["games"] == 3

    async def test_status_unauthenticated(self, client: AsyncClient):
        resp = await client.get("/api/coordinator/steam/status")
        assert resp.status_code in (401, 403)


class TestCoordinatorReconnect:
    async def test_only_own_game(
        self, client: AsyncClient, test_user: User, user_headers, game_media
    ):
        from jose import jwt

        from streamarr.modules.gaming.services import coordinator

        record = {"user_id": str(test_user.guid), "media_id": str(game_media.guid)}
        with (
            patch("streamarr.modules.gaming.routes.coordinator.get_session_record", return_value=record),
            patch.object(coordinator, "COORDINATOR_JWT_SECRET", "test-only"),
        ):
            resp = await client.post(
                "/api/coordinator/reconnect",
                json={"session_id": "sess-123"},
                headers=user_headers,
            )
        assert resp.status_code == 200
        claims = jwt.decode(
            resp.json()["ws_ticket"],
            "test-only",
            algorithms=["HS256"],
            audience=coordinator.COORDINATOR_JWT_AUDIENCE,
        )
        assert claims["sid"] == "sess-123"
        assert claims["scope"] == "coordinator:ws"
        assert claims["sub"] == str(test_user.guid)
        assert claims["exp"] - claims["iat"] <= 120

    @pytest.mark.parametrize(
        "record", [None, {"user_id": "someone-else", "media_id": str(uuid.uuid4())}]
    )
    async def test_denies_unknown_or_foreign(
        self, client: AsyncClient, user_headers, record
    ):
        with patch(
            "streamarr.modules.gaming.routes.coordinator.get_session_record", return_value=record
        ):
            resp = await client.post(
                "/api/coordinator/reconnect",
                json={"session_id": "sess-123"},
                headers=user_headers,
            )
        assert resp.status_code == 404

    @pytest.mark.parametrize("mode", ["takeover", "join"])
    async def test_attach_existing(
        self, client, test_user, user_headers, game_media, mode
    ):
        from jose import jwt

        from streamarr.modules.gaming.services import coordinator

        record = {"user_id": str(test_user.guid), "media_id": str(game_media.guid)}
        row = {"session_id": "sess-123", "media_id": record["media_id"], "devices": 1}
        with (
            patch("streamarr.modules.gaming.routes.coordinator.get_session_record", return_value=record),
            patch(
                "streamarr.modules.gaming.routes.coordinator.owned_sessions", return_value=([row], [])
            ),
            patch.object(coordinator, "COORDINATOR_JWT_SECRET", "test-only"),
        ):
            body = {**row, "mode": mode, "width": 1920, "height": 1080}
            response = await client.post(
                "/api/coordinator/reconnect", json=body, headers=user_headers
            )
            assert response.status_code == 200
            claims = jwt.get_unverified_claims(response.json()["ws_ticket"])
            assert response.json()["websocket_url"].endswith("?fit_width=1920&fit_height=1080")
            assert claims["scope"] == f"coordinator:ws coordinator:{mode}"
            assert claims["sid"] == row["session_id"]
            row["devices"] = 2
            assert (
                await client.post(
                    "/api/coordinator/reconnect", json=body, headers=user_headers
                )
            ).status_code == 409

    async def test_notification_stop_denies_foreign_session(self, client, user_headers):
        with patch(
            "streamarr.modules.gaming.services.session_control.get_session_record",
            return_value={"user_id": "other"},
        ):
            result = await client.post(
                "/api/coordinator/sessions/stop",
                json={"session_id": "foreign"},
                headers=user_headers,
            )
            assert result.status_code == 403

    async def test_admin_notification_is_owner_only(self, client, admin_headers, test_superuser):
        other = {"user_id": "someone-else", "media_id": str(uuid.uuid4())}
        with (
            patch("streamarr.modules.gaming.services.session_control.get_session_record", return_value=other),
            patch("streamarr.modules.gaming.services.session_updates.owned_sessions", return_value=([], [])) as owned,
            patch("streamarr.modules.gaming.services.session_control.stop_session") as stop,
        ):
            response = await client.get("/api/coordinator/sessions", headers=admin_headers)
            assert response.json() == []
            owned.assert_awaited_once_with(str(test_superuser.guid), previews=False)
            result = await client.post(
                "/api/coordinator/sessions/stop", json={"session_id": "other"}, headers=admin_headers
            )
            assert result.status_code == 403
            stop.assert_not_called()

    async def test_live_preview_ticket_is_bound_to_owner_and_preview(
        self, client, user_headers, test_user, game_card_switches
    ):
        with (
            patch(
                "streamarr.modules.gaming.services.session_updates.session_cards",
                return_value=[{"session_id": "s1"}],
            ) as cards,
            patch(
                "streamarr.modules.gaming.services.coordinator.COORDINATOR_JWT_SECRET",
                "test-only",
            ),
            patch(
                "streamarr.modules.gaming.services.coordinator.create_coordinator_token",
                return_value="preview",
            ) as mint,
        ):
            url = "/api/coordinator/sessions?previews=true"
            assert (await client.get(url, headers=user_headers)).json() == [{"session_id": "s1"}]
            mint.assert_not_called()
            result = await client.get(url + "&live_preview=true", headers=user_headers)
            assert cards.await_args.args[2] is False
            assert result.json() == [{"session_id": "s1", "preview_ticket": "preview", "preview_views":{"hero":"live","card":"live"}}]
            mint.assert_called_once_with(
                str(test_user.guid),
                expires_minutes=1,
                scope="coordinator:ws",
                session_id="preview:s1",
                secret="test-only",
                preview={"card":6, "hero":30, "width":2560, "parked":"live", "via_link":False},
            )

    async def test_live_game_caption_year(
        self, client, user_headers, game_media, db_session, game_card_switches
    ):
        game_media.release_date = datetime(2018, 10, 26)
        await db_session.commit()
        card = {"session_id": "s1", "media_id": str(game_media.guid)}
        with patch("streamarr.modules.gaming.services.session_updates.session_cards", return_value=[card]):
            result = await client.get(
                "/api/coordinator/sessions?previews=true&live_preview=true", headers=user_headers
            )
            assert result.json()[0]["year"] == 2018

    async def test_continue_card_disables_snapshot_and_ticket_but_keeps_artwork(
        self, client, user_headers, game_media, db_session, game_card_switches
    ):
        for row in game_card_switches:
            row.enabled = False
        game_media.release_date = datetime(2018, 10, 26)
        game_media.poster_path = "/cover.jpg"
        await db_session.commit()
        card = {"session_id": "s1", "media_id": str(game_media.guid)}
        with (
            patch(
                "streamarr.modules.gaming.services.session_updates.session_cards",
                return_value=[card],
            ) as load,
            patch("streamarr.modules.gaming.routes.coordinator.preview_ticket") as mint,
        ):
            result = await client.get(
                "/api/coordinator/sessions?previews=true&live_preview=true",
                headers=user_headers,
            )
            assert result.status_code == 200
            assert load.await_args.args[2] is False
            mint.assert_not_called()
            data = result.json()[0]
            assert data["artwork"] == "/cover.jpg"
            assert "year" not in data and "preview_ticket" not in data

    async def test_previews_opt_in_and_private(self, client, user_headers, test_user, game_card_switches):
        with patch("streamarr.modules.gaming.services.session_updates.owned_sessions", return_value=([], [])) as owned:
            result = await client.get("/api/coordinator/sessions?previews=true", headers=user_headers)
            assert result.status_code == 200
            assert "no-store" in result.headers["cache-control"]
            owned.assert_awaited_once_with(str(test_user.guid), previews=True)

    async def test_inactivity_settings(self, client, admin_headers, user_headers):
        url = "/api/coordinator/inactivity"
        default = {"enabled": True, "minutes": 30}
        assert (await client.get(url, headers=admin_headers)).json() == default
        assert (await client.put(url, headers=user_headers, json=default)).status_code == 403
        for minutes in (0, 1441, 1.5, True):
            invalid = await client.put(url, headers=admin_headers, json={"minutes": minutes})
            assert invalid.status_code == 422

        row = {"session_id": "mine", "input_idle_seconds": 600}
        with patch("streamarr.modules.gaming.services.session_updates.owned_sessions", return_value=([row], [])):
            for enabled, minutes in [(True, 10), (False, 10), (True, 30)]:
                data = {"enabled": enabled, "minutes": minutes}
                assert (await client.put(url, headers=admin_headers, json=data)).json() == data
                assert (await client.get(url, headers=admin_headers)).json() == data
                result = await client.get("/api/coordinator/sessions", headers=user_headers)
                assert result.json()[0]["inactivity_minutes"] == (minutes if enabled else 0)
                assert result.json()[0]["input_idle_seconds"] == 600

    async def test_audio_falls_back_after_a_lost_device(self):
        from streamarr.modules.gaming.services.coordinator import _device_state

        pc = {"id": "pc", "kind": "desktop", "action": "join"}
        phone = {"id": "phone", "kind": "android", "action": "join"}
        state, _ = _device_state({}, pc, 0)
        state, _ = _device_state(state, phone, 1)
        state, writer = _device_state(state, pc, 4)
        assert not writer and state["owner"] == "phone"
        pc["action"] = "pulse"
        state, writer = _device_state(state, pc, 13)
        assert writer and state["owner"] == "pc"
        assert list(state["clients"]) == ["pc"]

    async def test_device_audio_and_targeted_disconnect(self, client, user_headers, test_user):
        from streamarr.infrastructure.cache.redis_client import get_redis
        from streamarr.modules.gaming.services.coordinator import _session_key

        sid, pc, phone = (str(uuid.uuid4()) for _ in range(3))
        movie = {"guid": str(uuid.uuid4()), "kind": "movie", "position": 60, "paused": False}

        async def send(device, action, **extra):
            body = {"session_id": sid, "fps": 60, "ping": 1, "loss": 0, "resolution": "",
                    "device": {"id": device, "kind": "android" if device == phone else "desktop",
                               "action": action, "target": extra.pop("target", None)}, **extra}
            response = await client.post("/api/coordinator/sessions/context", headers=user_headers, json=body)
            assert response.status_code == 200
            return response.json()["devices"]

        with patch("streamarr.modules.gaming.routes.coordinator.get_session_record",
                   return_value={"user_id": str(test_user.guid)}):
            assert (await send(pc, "join", media=movie))["owner"] == pc
            state = await send(phone, "join")
            assert state["owner"] == phone and set(state["clients"]) == {pc, phone}
            assert (await send(pc, "pulse", media=None))["owner"] == phone
            redis = await get_redis()
            assert json.loads(await redis.hget(_session_key(sid) + ":context", "media")) == movie
            from streamarr.modules.gaming.services.coordinator import (
                request_companion_stop,
            )

            movie["playback_id"] = str(uuid.uuid4())
            await request_companion_stop(sid, movie["playback_id"], movie["guid"])
            assert "stop_playback_id" not in await send(pc, "pulse", media=movie)
            assert (await send(phone, "pulse", media=movie))["stop_playback_id"] == movie["playback_id"]
            movie["playback_id"] = str(uuid.uuid4())
            assert "stop_playback_id" not in await send(phone, "pulse", media=movie)
            assert (await send(pc, "listen"))["owner"] == pc
            assert (await send(pc, "disconnect", target=phone))["clients"][phone]["disconnect"]
            assert (await send(phone, "listen"))["owner"] == pc
            assert list((await send(phone, "leave"))["clients"]) == [pc]
            assert not (await send(pc, "leave"))["clients"]

    async def test_private_context(self, client, user_headers, test_user):
        from streamarr.infrastructure.cache.redis_client import get_redis
        from streamarr.modules.gaming.services.coordinator import _session_key

        sid = str(uuid.uuid4())
        body = {"session_id": sid, "fps": 60, "ping": 12, "loss": 0.5,
                "resolution": "1920x1080", "media": {"guid": str(uuid.uuid4()),
                "kind": "episode", "position": 34, "paused": False,
                "audio_language": "de", "subtitle_language": "en", "subtitles_off": False,
                "game_volume": 40, "video_volume": 0}}
        path = "/api/coordinator/sessions/context"
        with patch("streamarr.modules.gaming.routes.coordinator.get_session_record") as record:
            record.return_value = {"user_id": "other"}
            assert (await client.post(path, headers=user_headers, json=body)).status_code == 404
            record.return_value = {"user_id": str(test_user.guid), "started_at": str(time.time() - 3661)}
            response = await client.post(path, headers=user_headers, json=body)
            assert response.status_code == 200
            assert 3661 <= response.json()["elapsed_seconds"] < 3671
            invalid = {**body, "media": {**body["media"], "video_volume": 101}}
            assert (await client.post(path, headers=user_headers, json=invalid)).status_code == 422
            invalid = {**body, "media": {**body["media"], "music_volume": -1}}
            assert (await client.post(path, headers=user_headers, json=invalid)).status_code == 422
            media = body.pop("media")
            redis = await get_redis()
            key = _session_key(sid) + ":context"
            updated = await redis.hget(key, "media_updated_at")
            assert updated
            assert (await client.post(path, headers=user_headers, json=body)).status_code == 200
            redis = await get_redis()
            key = _session_key(sid) + ":context"
            assert await redis.hget(key, "media_updated_at") == updated
            assert json.loads(await redis.hget(key, "media")) == media
            assert 0 < await redis.ttl(key) <= 120
            await redis.delete(key)

    async def test_controller_profile_patch(self, client, user_headers):
        url = "/api/users/me/gaming-preferences"
        profiles = {"default": {"touchScale": 75}}
        saved = await client.put(url, headers=user_headers, json={"controller_profiles": profiles})
        assert saved.status_code == 200
        await client.put(url, headers=user_headers, json={"mouse_speed": 2})
        response = await client.get(url, headers=user_headers)
        assert response.json()["controller_profiles"] == profiles
        assert response.json()["mouse_speed"] == 2


async def test_game_monitor_only_admin(
    runner_pool, client, user_headers, admin_headers, test_user, test_superuser
):
    from httpx import Request, Response

    from streamarr.infrastructure.cache.redis_client import get_redis
    from streamarr.modules.gaming.services.coordinator import _session_key

    path = "/api/coordinator/admin/sessions"
    assert (await client.get(path, headers=user_headers)).status_code == 403
    redis = await get_redis()
    rows = []
    for user, devices, age in [(test_user, 2, 1), (test_superuser, 0, 1), (test_user, 1, 60)]:
        sid = uuid.uuid4().hex
        rows.append({"session_id": sid, "user_id": str(user.guid), "title": "AoE", "devices": devices, "preview": "secret"})
        key = _session_key(sid)
        await redis.hset(key, mapping={"user_id": str(user.guid), "started_at": time.time() - 70})
        await redis.hset(key + ":context", mapping={
            "sampled_at": time.time() - age, "fps": 60, "loss": 0.4,
            "media_updated_at": time.time() - age,
            "media": json.dumps({"kind": "episode", "guid": sid, "position": 42, "show": "secret"}),
        })

    from tests.computing.fixtures import node

    runner_pool(node(), None)
    response = Response(
        200, request=Request("GET", "http://test"), json={"sessions": rows}
    )
    with (
        patch(
            "streamarr.modules.gaming.services.coordinator.COORDINATOR_JWT_SECRET", "test"
        ),
        patch(
            "streamarr.modules.computing.services.runners.Host.headers", return_value={}
        ) as auth,
        patch(
            "streamarr.modules.gaming.services.coordinator.httpx.AsyncClient.get",
            return_value=response,
        ),
    ):
        # Transport patch must not intercept the ASGI test client's request.
        result = await client.request("GET", path, headers=admin_headers)
        auth.assert_called_once_with(str(test_superuser.guid), "coordinator:monitor")
    assert result.status_code == 200
    assert "no-store" in result.headers["cache-control"]
    assert "secret" not in result.text
    live, stale, parked = result.json()
    assert live["user_name"] == (test_user.preferred_username or f"{test_user.first_name} {test_user.last_name}")
    assert live["companion"] == {"kind": "episode", "guid": live["session_id"], "position": 42}
    assert "companion" not in stale and "companion" not in parked
    assert live["stats"]["fps"] == 60 and live["stats"]["loss"] == 0.4
    assert live["duration_seconds"] >= 70
    assert "stats" not in stale and "stats" not in parked
    assert parked["devices"] == 0


@pytest.mark.asyncio
async def test_runner_inventory_matches_shared_home(
    client, admin_headers, user_headers, game_media, db_session
):
    from streamarr.modules.gaming.services import container_profiles as cp

    profile = await cp.create(
        db_session,
        name="my-runner",
        kind="steam",
        docker_image="example/test",
        state_scope="user",
    )
    game_media.extra_data = {"coordinator": {"profile": str(profile.guid)}}
    await db_session.commit()
    url = "/api/game-runtimes"
    snapshot = {
        "runtime": "Docker",
        "compositor": "sway",
        "max_sessions": 2,
        "per_user": 1,
        "grace_seconds": 60,
        "memory_mb": None,
        "cpu_millis": 4000,
        "apps": [
            {
                "key": "my-runner",
                "group": "private",
                "image": "example/test",
                "mount_count": 1,
                "read_only": 1,
                "home": "/secret",
            }
        ],
    }
    with patch(
        "streamarr.modules.gaming.routes.game_runtimes.runner_inventory", return_value=snapshot
    ) as read:
        assert (
            await client.get(url + "/inventory", headers=user_headers)
        ).status_code == 403
        read.assert_not_called()
        result = await client.get(url + "/inventory", headers=admin_headers)
        assert result.status_code == 200
        assert "/secret" not in result.text
        assert result.json()["apps"][0]["games"][0]["guid"] == str(game_media.guid)
    path = f"{url}/{profile.guid}"
    assert (
        await client.put(path, headers=admin_headers, json={"name": "renamed"})
    ).status_code == 409
    assert (await client.delete(path, headers=admin_headers)).status_code == 409
    assert (
        await client.put(
            path, headers=admin_headers, json={"env": {"STREAMARR_MAX_FPS": "0"}}
        )
    ).status_code == 422


async def test_game_history_keeps_one_duration_across_devices_and_records_stop(
    client, test_user, user_headers, game_media
):
    from streamarr.infrastructure.cache.redis_client import get_redis
    from streamarr.modules.gaming.services import coordinator, session_control

    sid = str(uuid.uuid4())
    owner = str(test_user.guid)
    media = str(game_media.guid)
    with patch(
        "streamarr.modules.gaming.routes.coordinator.launch_session",
        return_value={"session_id": sid, "websocket_url": "/socket", "ice_servers": []},
    ):
        result = await client.post(
            f"/api/coordinator/launch/{media}",
            json={"width": 1920, "height": 1080, "fps": 60, "bitrate_kbps": 10000},
            headers=user_headers,
        )
        assert result.status_code == 200
    with patch.object(coordinator, "time") as clock:
        clock.time.return_value = time.time() - 70
        await coordinator.record_session(user_id=owner, session_id=sid, media_id=media)

    async def game_time():
        response = await client.get(
            "/api/viewing-history?content_type=game", headers=user_headers
        )
        assert response.status_code == 200
        (history,) = response.json()["items"]
        assert not history["is_completed"]
        assert history["progress_percentage"] == 0
        assert history["duration_seconds"] is None
        return history["progress_seconds"]

    async def pulse(device, action):
        response = await client.post(
            "/api/coordinator/sessions/context",
            headers=user_headers,
            json={
                "session_id": sid, "fps": 60, "ping": 12, "loss": 0.1, "resolution": "1920x1080",
                "device": {"id": device, "kind": "desktop", "action": action},
            },
        )
        assert response.status_code == 200

    assert await game_time() == 0
    pc, phone = str(uuid.uuid4()), str(uuid.uuid4())
    await pulse(pc, "join")
    saved = await game_time()
    assert 70 <= saved < 80
    cache = await get_redis()
    await cache.hset(coordinator._session_key(sid), "started_at", str(time.time() - 95))
    await pulse(phone, "join")
    assert await game_time() == saved
    await pulse(pc, "leave")
    assert 95 <= await game_time() < 105
    await cache.hset(coordinator._session_key(sid), "started_at", str(time.time() - 3723))
    with patch.object(session_control, "stop_session", return_value={"status": "stopped"}):
        result = await client.post(
            "/api/coordinator/stop", headers=user_headers, json={"session_id": sid}
        )
        assert result.status_code == 200
    assert 3723 <= await game_time() < 3733


async def test_game_time_never_revives_deleted_history_or_overwrites_new_session(
    db_session, test_user, game_media
):
    from streamarr.modules.playback.services.viewing_history import (
        ViewingHistoryService,
    )

    service = ViewingHistoryService(db_session)
    user, game = test_user.guid, game_media.guid
    await service.start_game(user, game, "old-session")
    await service.save_game_time(user, game, "old-session", 218)
    await service.start_game(user, game, "new-session")
    await service.save_game_time(user, game, "new-session", 34)
    await service.save_game_time(user, game, "old-session", 950)
    await service.save_game_time(user, game, "new-session", 20)
    row = await service.get_history_entry(user, game)
    assert row.progress_seconds == 34
    await db_session.delete(row)
    await db_session.commit()
    await service.save_game_time(user, game, "new-session", 70)
    assert await service.get_history_entry(user, game) is None


async def test_library_and_relay_policy_limit_tickets(client, user_headers, db_session, preview_switches):
    preview_switches["GAME"].preview = {"parked":"still","link_fps":6,"hero_width":1280,"card":"off"}
    await db_session.commit()
    rows = [{"session_id":"a", "devices":0}, {"session_id":"b","devices":2}]
    url = "/api/coordinator/sessions?previews=true&live_preview=true"
    with patch("streamarr.modules.gaming.services.session_updates.session_cards", return_value=rows), patch(
        "streamarr.modules.gaming.routes.coordinator.preview_ticket",return_value="test"
    ) as mint:
        data = (await client.get(url,headers={**user_headers,"X-Streamarr-Remote":"1"})).json()
        assert data[0]["preview_views"] == {"card":"off","hero":"still"}
        assert data[1]["preview_views"] == {"card":"off","hero":"live"}
        assert mint.await_args.args[2] == {"card":None,"hero":6,"width":1280,"parked":"still","via_link":True}
        preview_switches["GAME"].preview={"link":"off"}
        await db_session.commit()
        mint.reset_mock()
        rows.clear()
        rows.append({"session_id":"b","devices":1})
        data = (await client.get(url,headers={**user_headers,"X-Streamarr-Remote":"1"})).json()
        assert "preview_ticket" not in data[0]
        mint.assert_not_awaited()
