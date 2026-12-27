"""Tests for the Page Layout API endpoints (/api/page-layouts/*)."""

import uuid

from httpx import AsyncClient

from streamarr.modules.users.models.user import User


class TestPublicLayoutEndpoints:
    async def test_get_layout_by_slug_unauthenticated(self, client: AsyncClient):
        resp = await client.get("/api/page-layouts/slug/home")
        assert resp.status_code == 401

    async def test_get_layout_by_slug_not_found(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get(
            "/api/page-layouts/slug/nonexistent", headers=user_headers
        )
        assert resp.status_code == 404

    async def test_get_layout_for_library_not_found(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get(
            f"/api/page-layouts/library/{uuid.uuid4()}", headers=user_headers
        )
        assert resp.status_code == 404


class TestAdminLayoutEndpoints:
    async def test_list_layouts_as_user_forbidden(
        self, client: AsyncClient, test_user: User, user_headers
    ):
        resp = await client.get("/api/page-layouts", headers=user_headers)
        assert resp.status_code == 403

    async def test_list_layouts_as_admin(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.get("/api/page-layouts", headers=admin_headers)
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

    async def test_create_layout(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.post(
            "/api/page-layouts",
            headers=admin_headers,
            json={
                "name": "Test Layout",
                "slug": "test-layout",
                "is_active": True,
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["name"] == "Test Layout"
        assert data["slug"] == "test-layout"

    async def test_get_layout_by_guid(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        create_resp = await client.post(
            "/api/page-layouts",
            headers=admin_headers,
            json={"name": "Detail Layout", "slug": "detail-layout", "is_active": True},
        )
        guid = create_resp.json()["guid"]

        resp = await client.get(f"/api/page-layouts/{guid}", headers=admin_headers)
        assert resp.status_code == 200
        assert resp.json()["guid"] == guid

    async def test_update_layout(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        create_resp = await client.post(
            "/api/page-layouts",
            headers=admin_headers,
            json={"name": "Old Name", "slug": "old-slug", "is_active": True},
        )
        guid = create_resp.json()["guid"]

        resp = await client.put(
            f"/api/page-layouts/{guid}",
            headers=admin_headers,
            json={"name": "New Name"},
        )
        assert resp.status_code == 200
        assert resp.json()["name"] == "New Name"

    async def test_delete_layout(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        create_resp = await client.post(
            "/api/page-layouts",
            headers=admin_headers,
            json={"name": "Delete Me", "slug": "delete-me", "is_active": True},
        )
        guid = create_resp.json()["guid"]

        resp = await client.delete(f"/api/page-layouts/{guid}", headers=admin_headers)
        assert resp.status_code == 204

    async def test_delete_layout_not_found(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        resp = await client.delete(
            f"/api/page-layouts/{uuid.uuid4()}", headers=admin_headers
        )
        assert resp.status_code == 404


class TestSectionManagement:
    async def test_add_and_delete_section(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        # Create layout
        layout_resp = await client.post(
            "/api/page-layouts",
            headers=admin_headers,
            json={"name": "Section Layout", "slug": "section-layout", "is_active": True},
        )
        layout_guid = layout_resp.json()["guid"]

        # Add section
        section_resp = await client.post(
            f"/api/page-layouts/{layout_guid}/sections",
            headers=admin_headers,
            json={
                "section_type": "continue_watching",
                "order_index": 0,
                "title": "Continue Watching",
                "is_enabled": True,
            },
        )
        assert section_resp.status_code == 201
        section_guid = section_resp.json()["guid"]

        # Delete section
        resp = await client.delete(
            f"/api/page-layouts/{layout_guid}/sections/{section_guid}",
            headers=admin_headers,
        )
        assert resp.status_code == 204

    async def test_add_latest_items_section(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        layout_resp = await client.post(
            "/api/page-layouts",
            headers=admin_headers,
            json={"name": "Latest Layout", "slug": "latest-layout", "is_active": True},
        )
        layout_guid = layout_resp.json()["guid"]

        resp = await client.post(
            f"/api/page-layouts/{layout_guid}/sections",
            headers=admin_headers,
            json={
                "section_type": "latest_items",
                "order_index": 0,
                "title": "Recently Added",
                "config": {"max_items": 12},
                "is_enabled": True,
            },
        )

        assert resp.status_code == 201
        data = resp.json()
        assert data["section_type"] == "latest_items"
        assert data["config"]["max_items"] == 12


# ===========================================================================
# Additional coverage tests
# ===========================================================================


class TestReorderSections:
    async def test_reorder_sections_success(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        """PUT /page-layouts/{layout_guid}/sections-order - successful reorder."""
        # Create layout
        layout_resp = await client.post(
            "/api/page-layouts",
            headers=admin_headers,
            json={
                "name": "Reorder Layout",
                "slug": "reorder-layout",
                "is_active": True,
            },
        )
        layout_guid = layout_resp.json()["guid"]

        # Add two sections
        s1_resp = await client.post(
            f"/api/page-layouts/{layout_guid}/sections",
            headers=admin_headers,
            json={
                "section_type": "continue_watching",
                "order_index": 0,
                "title": "Section A",
                "is_enabled": True,
            },
        )
        s1_guid = s1_resp.json()["guid"]

        s2_resp = await client.post(
            f"/api/page-layouts/{layout_guid}/sections",
            headers=admin_headers,
            json={
                "section_type": "favorites",
                "order_index": 1,
                "title": "Section B",
                "is_enabled": True,
            },
        )
        s2_guid = s2_resp.json()["guid"]

        # Reorder: B first, A second
        resp = await client.put(
            f"/api/page-layouts/{layout_guid}/sections-order",
            headers=admin_headers,
            json={"section_order": [s2_guid, s1_guid]},
        )
        assert resp.status_code == 200

    async def test_reorder_sections_layout_not_found(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        """PUT /page-layouts/{layout_guid}/sections-order - 404 for invalid layout."""
        resp = await client.put(
            f"/api/page-layouts/{uuid.uuid4()}/sections-order",
            headers=admin_headers,
            json={"section_order": []},
        )
        assert resp.status_code == 404


class TestGetLayoutBySlugSuccess:
    async def test_get_layout_by_slug_found(
        self, client: AsyncClient, test_user: User, test_superuser: User,
        user_headers, admin_headers
    ):
        """GET /page-layouts/slug/{slug} - success case with actual layout."""
        # Create layout as admin
        await client.post(
            "/api/page-layouts",
            headers=admin_headers,
            json={
                "name": "Home Layout",
                "slug": "home-test",
                "is_active": True,
            },
        )

        # Access as regular user
        resp = await client.get(
            "/api/page-layouts/slug/home-test", headers=user_headers
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["slug"] == "home-test"
        assert data["name"] == "Home Layout"


class TestGetLayoutForLibrary:
    async def test_get_layout_for_library_success(
        self, client: AsyncClient, test_user: User, test_superuser: User,
        user_headers, admin_headers
    ):
        """GET /page-layouts/library/{library_guid} - success with actual layout."""
        library_guid = str(uuid.uuid4())

        # Create layout bound to a library
        await client.post(
            "/api/page-layouts",
            headers=admin_headers,
            json={
                "name": "Library Layout",
                "slug": f"lib-{library_guid[:8]}",
                "is_active": True,
                "library_guid": library_guid,
            },
        )

        resp = await client.get(
            f"/api/page-layouts/library/{library_guid}", headers=user_headers
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "Library Layout"


class TestUpdateSection:
    async def test_update_section_success(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        """PUT /page-layouts/{layout_guid}/sections/{section_guid} - success."""
        # Create layout
        layout_resp = await client.post(
            "/api/page-layouts",
            headers=admin_headers,
            json={
                "name": "Update Section Layout",
                "slug": "update-section-layout",
                "is_active": True,
            },
        )
        layout_guid = layout_resp.json()["guid"]

        # Add section
        section_resp = await client.post(
            f"/api/page-layouts/{layout_guid}/sections",
            headers=admin_headers,
            json={
                "section_type": "continue_watching",
                "order_index": 0,
                "title": "Original Title",
                "is_enabled": True,
            },
        )
        section_guid = section_resp.json()["guid"]

        # Update section
        resp = await client.put(
            f"/api/page-layouts/{layout_guid}/sections/{section_guid}",
            headers=admin_headers,
            json={
                "title": "Updated Title",
                "order_index": 1,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["title"] == "Updated Title"

    async def test_update_section_not_found(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        """PUT /page-layouts/{layout_guid}/sections/{section_guid} - 404."""
        layout_resp = await client.post(
            "/api/page-layouts",
            headers=admin_headers,
            json={
                "name": "Sec Not Found Layout",
                "slug": "sec-nf-layout",
                "is_active": True,
            },
        )
        layout_guid = layout_resp.json()["guid"]

        resp = await client.put(
            f"/api/page-layouts/{layout_guid}/sections/{uuid.uuid4()}",
            headers=admin_headers,
            json={"title": "Ghost"},
        )
        assert resp.status_code == 404


class TestGetLayoutNotFound:
    async def test_get_layout_guid_not_found(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        """GET /page-layouts/{layout_guid} - 404 for nonexistent GUID."""
        resp = await client.get(
            f"/api/page-layouts/{uuid.uuid4()}", headers=admin_headers
        )
        assert resp.status_code == 404

    async def test_update_layout_not_found(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        """PUT /page-layouts/{layout_guid} - 404 for nonexistent GUID."""
        resp = await client.put(
            f"/api/page-layouts/{uuid.uuid4()}",
            headers=admin_headers,
            json={"name": "Ghost"},
        )
        assert resp.status_code == 404


class TestAddSectionLayoutNotFound:
    async def test_add_section_to_nonexistent_layout(
        self, client: AsyncClient, test_superuser: User, admin_headers
    ):
        """POST /page-layouts/{layout_guid}/sections - 404 for nonexistent layout."""
        resp = await client.post(
            f"/api/page-layouts/{uuid.uuid4()}/sections",
            headers=admin_headers,
            json={
                "section_type": "continue_watching",
                "order_index": 0,
                "title": "Orphan Section",
                "is_enabled": True,
            },
        )
        assert resp.status_code == 404


async def test_home_posters_preserve_ratings_for_favorites_and_for_you(
    client, db_session, test_user, user_headers
):
    from types import SimpleNamespace

    from streamarr.modules.collections.models.list import ListItemType
    from streamarr.modules.collections.routes.page_layouts import (
        _render_favorite_items,
        _render_list_section,
    )
    from streamarr.modules.collections.services.list import ListService
    from streamarr.modules.media.models.media import MediaItem, MediaType

    movie = MediaItem(
        title="Poster",
        media_type=MediaType.MOVIES,
        poster_path="/poster.jpg",
        content_rating="FSK 0",
        min_age=0,
    )
    db_session.add(movie)
    await db_session.commit()
    lists = ListService(db_session)
    recs = await lists.get_or_create_system_list(test_user.guid, update_source="rec:for_you:movies")
    await lists.replace_items(recs.guid, [(movie.guid, ListItemType.MOVIE, 0)])
    fav = await client.post(f"/api/favorites/movies/{movie.guid}", headers=user_headers)
    assert fav.status_code == 200
    favorites = await _render_favorite_items(db_session, SimpleNamespace(config={}), None, test_user)
    section = SimpleNamespace(config={"list_update_source_prefix": "rec:for_you:"})
    rendered = await _render_list_section(db_session, section, test_user)
    url = f"/api/lists/{recs.guid}/items"
    direct = (await client.get(url, headers=user_headers)).json()
    optimized = (await client.get(url + "/optimized", headers=user_headers)).json()
    for item in [
        favorites[0],
        rendered["rendered_prefix_lists"][0]["items"][0],
        direct["items"][0]["item_data"],
        optimized[0],
        (await client.get("/api/favorites", headers=user_headers)).json()["items"][0],
    ]:
        assert (item.get("media_item_guid") or item["guid"]) == str(movie.guid)
        assert item["content_rating"] == "FSK 0"
        assert item["min_age"] == 0
        assert item["updated_at"]


async def test_favorite_games_include_release_dates_in_home_library_and_api(
    client, db_session, test_user, user_headers
):
    from datetime import datetime
    from types import SimpleNamespace

    from streamarr.modules.collections.routes.page_layouts import _render_favorite_items
    from streamarr.modules.media.models.media import MediaItem, MediaType

    game = MediaItem(
        title="Dated game", media_type=MediaType.GAMES, release_date=datetime(1996, 6, 23)
    )
    undated = MediaItem(title="Undated game", media_type=MediaType.GAMES)
    db_session.add_all([game, undated])
    await db_session.commit()
    for item in (game, undated):
        response = await client.post(f"/api/favorites/games/{item.guid}", headers=user_headers)
        assert response.status_code == 200

    section = SimpleNamespace(config={})
    direct = await client.get("/api/favorites?type_prefix=games", headers=user_headers)
    assert direct.status_code == 200
    for rows in (
        direct.json()["items"],
        await _render_favorite_items(db_session, section, None, test_user),
        await _render_favorite_items(db_session, section, "GAMES", test_user),
    ):
        dates = {row["media_item_guid"]: row["release_date"] for row in rows}
        assert dates[str(game.guid)].startswith("1996-06-23")
        assert dates[str(undated.guid)] is None


async def test_empty_catalog_uses_the_viewers_visible_library(db_session, test_user):
    from types import SimpleNamespace

    from streamarr.modules.collections.models.page_layout import (
        PageLayout,
        PageSection,
        SectionType,
    )
    from streamarr.modules.collections.routes.page_layouts import _render_layout_payload
    from streamarr.modules.media.models.media import MediaItem, MediaType

    layout = PageLayout(name="Custom", slug="custom")
    layout.sections = [PageSection(section_type=SectionType.ALL_GENRES, order_index=0)]
    db_session.add(layout)
    await db_session.flush()
    permissions = SimpleNamespace(allowed_libraries=["movies", "music"])
    test_user.parental_max_age = 12

    async def empty(kind=None):
        data = await _render_layout_payload(db_session, layout, kind, test_user, permissions)
        return data["catalog_empty"]

    assert await empty()
    db_session.add_all([
        MediaItem(title="Age restricted", media_type=MediaType.MOVIES, min_age=16),
        MediaItem(title="Other library", media_type=MediaType.SHOWS),
    ])
    await db_session.flush()
    assert await empty()
    assert await empty("SHOWS")
    from streamarr.modules.media.models.media import MediaFile

    song = MediaItem(title="Track", media_type=MediaType.SONGS)
    db_session.add(song)
    await db_session.flush()
    assert not await empty()
    music = await _render_layout_payload(db_session, layout, "MUSIC", test_user, permissions)
    assert music["only_metadata"]
    db_session.add(MediaFile(media_item_guid=song.guid, file_path="/test/track.flac"))
    await db_session.flush()
    assert not await empty()
    assert not await empty("MUSIC")
    music = await _render_layout_payload(db_session, layout, "MUSIC", test_user, permissions)
    assert not music["only_metadata"]
    assert await empty("MOVIES")
    # Leave an intentionally blank layout editable.
    layout.sections[0].is_enabled = False
    assert not await empty("MOVIES")


async def test_music_layout_never_falls_back_to_unfiltered_trailers(
    db_session, test_superuser, monkeypatch
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from streamarr.modules.collections.routes import page_layouts

    trailers = AsyncMock(return_value=SimpleNamespace(items=[]))
    monkeypatch.setattr(page_layouts, "browse_trailers", trailers)
    section = SimpleNamespace(config={})
    assert await page_layouts._render_trailer_items(
        db_session, section, "music", test_superuser, None, None
    ) == []
    trailers.assert_not_awaited()
    await page_layouts._render_trailer_items(
        db_session, section, None, test_superuser, None, None
    )
    trailers.assert_awaited_once()


async def test_music_layout_keeps_continue_row_for_song_history(db_session, test_user):
    from types import SimpleNamespace

    from streamarr.modules.collections.models.page_layout import (
        PageLayout,
        PageSection,
        SectionType,
    )
    from streamarr.modules.collections.routes.page_layouts import _render_layout_payload
    from streamarr.modules.media.models.media import MediaItem, MediaType
    from streamarr.modules.playback.models.viewing_history import ViewingHistory

    layout = PageLayout(name="Music", slug="music")
    layout.sections = [
        PageSection(section_type=SectionType.CONTINUE_WATCHING, order_index=0)
    ]
    db_session.add(layout)
    db_session.add(
        ViewingHistory(
            user_guid=test_user.guid,
            media_item=MediaItem(title="Song", media_type=MediaType.SONGS),
            progress_seconds=45,
            progress_percentage=25,
        )
    )
    await db_session.flush()
    permissions = SimpleNamespace(allowed_libraries=["movies", "music"])
    music = await _render_layout_payload(
        db_session, layout, "MUSIC", test_user, permissions
    )
    movies = await _render_layout_payload(
        db_session, layout, "MOVIES", test_user, permissions
    )
    assert len(music["sections"]) == 1
    assert not movies["sections"]


async def test_rendered_titles_skip_the_catalog_lookup(monkeypatch, db_session, test_superuser):
    from unittest.mock import AsyncMock

    from streamarr.modules.collections.models.page_layout import (
        PageLayout,
        PageSection,
        SectionType,
    )
    from streamarr.modules.collections.routes import page_layouts

    layout = PageLayout(name="Populated", slug="populated")
    layout.sections = [PageSection(section_type=SectionType.LATEST_ITEMS, order_index=0)]
    db_session.add(layout)
    await db_session.flush()
    monkeypatch.setattr(
        page_layouts, "_render_section", AsyncMock(return_value={"rendered_items": [{"title": "First"}]})
    )
    lookup = AsyncMock()
    monkeypatch.setattr(db_session, "scalar", lookup)
    result = await page_layouts._render_layout_payload(db_session, layout, "MOVIES", test_superuser, None)
    assert not result["catalog_empty"]
    lookup.assert_not_awaited()


async def test_trending_hero_preserves_each_ranking_in_mixed_and_games_layouts(
    db_session, test_superuser
):
    from streamarr.modules.collections.models.list import ListItemType
    from streamarr.modules.collections.routes.page_layouts import _render_trending_items
    from streamarr.modules.collections.services.list import ListService
    from streamarr.modules.media.models.media import MediaItem, MediaType
    from streamarr.modules.recommendations.services.trending import TrendingService

    service = TrendingService(db_session)
    lists = ListService(db_session)
    for kind, item_type in (
        (MediaType.MOVIES, ListItemType.MOVIE),
        (MediaType.SHOWS, ListItemType.SHOW),
        (MediaType.GAMES, ListItemType.GAME),
    ):
        target = await service._get_or_create_system_list(
            update_source="trending_" + kind.value.lower(),
            name=kind.value,
            description="Chart",
        )
        media = [MediaItem(media_type=kind, title=f"{kind.value} {i}") for i in range(10)]
        db_session.add_all(media)
        await db_session.flush()
        await lists.replace_items(
            target.guid, [(m.guid, item_type.value, i) for i, m in enumerate(media)]
        )

    games = await _render_trending_items(db_session, "GAMES", test_superuser)
    assert [item["title"] for item in games] == [f"GAMES {i}" for i in range(10)]
    mixed = await _render_trending_items(db_session, None, test_superuser)
    assert [item["title"] for item in mixed] == [
        f"{kind} {rank}" for rank in range(7) for kind in ("MOVIES", "SHOWS", "GAMES")
    ][:20]
    assert await _render_trending_items(db_session, "MUSIC", test_superuser) == []
