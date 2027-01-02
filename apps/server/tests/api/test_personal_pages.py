"""Account page definitions are separate from shared layouts and rendered catalog data."""

from uuid import uuid4

import pytest

from streamarr.modules.collections.models.page_layout import (
    PageLayout,
    PageSection,
    SectionType,
)
from streamarr.modules.collections.services.personal_page import page_for_viewer
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType

pytestmark = pytest.mark.asyncio


def section(kind="latest_items", **settings):
    return {"guid": str(uuid4()), "section_type": kind, "is_enabled": True, **settings}


async def put(client, headers, name, rows):
    return await client.put(
        "/api/users/me/display-preferences/" + name,
        headers=headers,
        json={
            "preference_id": name,
            "custom": {} if rows is None else {"sections": rows},
        },
    )


async def test_personal_pages_do_not_mutate_shared_rows_or_other_pages(
    client, db_session, user_headers, admin_headers
):
    home = PageLayout(
        slug="home",
        name="Home",
        sections=[
            PageSection(
                section_type=SectionType.LATEST_ITEMS, title="Standard", order_index=0
            )
        ],
    )
    db_session.add(home)
    for name in ("Other", "Target"):
        movie = MediaItem(guid=uuid4(), title=name, media_type=MediaType.MOVIES)
        movie.files.append(MediaFile(file_path=f"/test/{movie.guid}"))
        db_session.add(movie)
    await db_session.commit()

    async def get(path="media-type/movies", headers=user_headers):
        response = await client.get("/api/page-layouts/" + path, headers=headers)
        assert response.status_code == 200
        return response.json()["sections"]

    # All three pages inherit one shared layout. The custom rows also affect a warm render.
    assert (await get("media-type/movies/rendered"))[0]["title"] == "Standard"
    assert (
        await put(client, user_headers, "home", [section(title="Personal home")])
    ).status_code == 200
    assert (await get("slug/home"))[0]["title"] == "Personal home"
    assert (await get())[0]["title"] == "Standard"
    first = section(
        "dynamic_search", title="Mine", config={"filters": {"query": "Target"}}
    )
    hidden = section("favorites", title="Hidden", is_enabled=False)
    last = section(title="Remaining")
    result = await put(client, user_headers, "library-movies", [first, hidden, last])
    assert result.status_code == 200, result.text
    rows = await get()
    assert [row["order_index"] for row in rows] == [0, 1, 2]
    assert [row["guid"] for row in rows] == [
        first["guid"],
        hidden["guid"],
        last["guid"],
    ]
    assert rows[1]["is_enabled"] is False
    assert all("rendered_items" not in row for row in rows)
    rendered = await get("media-type/movies/rendered")
    assert [row["title"] for row in rendered] == ["Mine", "Remaining"]
    assert [[item["title"] for item in row["rendered_items"]] for row in rendered] == [
        ["Target"],
        ["Other"],
    ]
    assert (await get("media-type/shows"))[0]["title"] == "Standard"
    assert (await get(headers=admin_headers))[0]["title"] == "Standard"
    assert (await get("media-type/movies?defaults=true"))[0]["title"] == "Standard"
    assert (await get())[0]["title"] == "Mine"

    # A title or filter change with identical row IDs must not hit the old render cache.
    first["title"] = "New"
    first["config"]["filters"]["query"] = "Other"
    assert (
        await put(client, user_headers, "library-movies", [first, hidden, last])
    ).status_code == 200
    changed = await get("media-type/movies/rendered")
    assert changed[0]["title"] == "New"
    assert changed[0]["rendered_items"][0]["title"] == "Other"
    assert (await put(client, user_headers, "library-movies", None)).status_code == 200
    assert (await get())[0]["title"] == "Standard"
    assert (await get("slug/home"))[0]["title"] == "Personal home"


async def test_fallback_special_sections_respect_personal_removal(
    client, db_session, user_headers
):
    db_session.add(
        PageLayout(
            slug="home",
            name="Home",
            sections=[
                PageSection(section_type=SectionType.FAVORITES, order_index=0),
                PageSection(section_type=SectionType.TRAILERS, order_index=1),
            ],
        )
    )
    await db_session.commit()

    async def kinds(page):
        result = await client.get(
            "/api/page-layouts/media-type/" + page, headers=user_headers
        )
        assert result.status_code == 200
        return [s["section_type"] for s in result.json()["sections"]]

    assert await kinds("music") == ["favorites"]
    assert (await kinds("games")).count("game_launchers") == 1
    assert (
        await put(client, user_headers, "library-games", [section()])
    ).status_code == 200
    assert await kinds("games") == ["latest_items"]
    assert (await put(client, user_headers, "library-games", None)).status_code == 200
    assert (await kinds("games")).count("game_launchers") == 1


@pytest.mark.parametrize(
    ("key", "rows"),
    [
        ("home", []),
        ("home", [section(is_enabled=False)]),
        ("home", [section()] * 2),
        ("home", [section() for _ in range(33)]),
        ("home", [section("unknown")]),
        ("home", [section(rendered_items=[{"title": "fake"}])]),
        ("home", [section(config={"filters": []})]),
        ("home", [section(config={"filters": {"sort_by": "invalid"}})]),
        ("home", [section(config={"filters": {"year_from": "unknown"}})]),
        ("home", [section(config={"max_items": 100000})]),
        ("home", [section("all_genres", config={"max_items_per_genre": 51})]),
        ("home", [section("list", config={"max_rows": 21})]),
        ("home", [section(config={"list_guid": "not-a-list"})]),
        ("home", [section("game_launchers")]),
        ("library-games", [section("game_launchers"), section("game_launchers")]),
        ("library-music", [section("trailers")]),
        ("library-movies", [section(config={"media_type": "SHOWS"})]),
        ("library-shows", [section(config={"filters": {"media_type": "MOVIES"}})]),
    ],
)
async def test_reject_invalid_sections(client, user_headers, key, rows):
    response = await put(client, user_headers, key, rows)
    assert response.status_code == 422, response.text


async def test_default_section_settings_round_trip_without_search_terms(
    db_session, client, user_headers
):
    db_session.add(PageLayout(slug="home", name="Home", sections=[]))
    movie = MediaItem(guid=uuid4(), title="Available", media_type=MediaType.MOVIES)
    movie.files.append(MediaFile(file_path=f"/test/{movie.guid}"))
    db_session.add(movie)
    db_session.add(
        MediaItem(guid=uuid4(), title="Unavailable", media_type=MediaType.MOVIES)
    )
    await db_session.commit()
    rows = [
        section(
            "dynamic_search",
            config={"filters": {"sort_order": "desc"}, "max_items": 20},
        ),
        section("favorites", config={}),
        section("latest_items", config={"max_items": 20}),
        section("all_genres", config={"filters": {}}),
    ]
    assert (await put(client, user_headers, "home", rows)).is_success
    saved = await client.get("/api/page-layouts/slug/home", headers=user_headers)
    assert [s["guid"] for s in saved.json()["sections"]] == [
        row["guid"] for row in rows
    ]
    response = await client.get(
        "/api/page-layouts/slug/home/rendered", headers=user_headers
    )
    assert response.status_code == 200
    sections = response.json()["sections"]
    # Empty rows and duplicates are omitted when rendering, not when editing.
    assert [s["guid"] for s in sections] == [rows[0]["guid"]]
    assert [item["title"] for item in sections[0]["rendered_items"]] == ["Available"]


async def test_section_limits_match_rendering_and_preserve_existing_layouts(
    client, user_headers, test_user, db_session
):
    rows = [
        section("all_genres", config={"max_items_per_genre": 50}),
        section("list", config={"max_items": 100, "max_rows": 20}),
    ]
    assert (await put(client, user_headers, "home", rows)).is_success
    layout = PageLayout(slug="home", name="Home", sections=[])
    db_session.add(layout)
    await db_session.flush()
    rows[0]["config"]["max_items_per_genre"] = 80
    test_user.display_preferences = {"web:home": {"custom": {"sections": rows}}}
    rendered = page_for_viewer(layout, None, test_user)
    assert [s.config for s in rendered.sections] == [
        {"max_items_per_genre": 50},
        {"max_items": 100, "max_rows": 20},
    ]
    assert rows[0]["config"]["max_items_per_genre"] == 80


async def test_invalid_stored_definition_falls_back_to_shared_page(
    test_user, db_session
):
    layout = PageLayout(
        slug="home",
        name="Home",
        sections=[PageSection(section_type=SectionType.FAVORITES, order_index=0)],
    )
    db_session.add(layout)
    await db_session.flush()
    test_user.display_preferences = {
        "web:home": {"custom": {"sections": [section("obsolete")]}}
    }
    assert (
        page_for_viewer(layout, None, test_user).sections[0].section_type
        == SectionType.FAVORITES
    )
