"""Library rows use the requesting library even when the layout comes from Home."""

from datetime import UTC, datetime

from streamarr.modules.collections.models.list import ListItemType
from streamarr.modules.collections.models.page_layout import (
    PageLayout,
    PageSection,
    SectionType,
)
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.libraries.models.library import Library
from streamarr.modules.media.models.media import MediaFile, MediaItem, MediaType


async def test_for_you_scopes_sources_before_row_limit_and_filters_cards_before_paging(
    client, db_session, test_user, user_headers
):
    movie = MediaItem(title="Movie", media_type=MediaType.MOVIES)
    album = MediaItem(title="Album", media_type=MediaType.ALBUMS)
    book = MediaItem(title="Book", media_type=MediaType.BOOKS)
    song = MediaItem(title="Track", media_type=MediaType.SONGS, parent=album)
    for item in (movie, book, song):
        item.files.append(MediaFile(file_path=f"/test/{item.title}"))
    now = datetime.now(UTC)
    library = Library(
        type="MUSIC",
        plugin_id="music",
        name="Music",
        path="/music",
        created_at=now,
        updated_at=now,
    )
    section = PageSection(
        section_type=SectionType.LIST,
        config={
            "list_update_source_prefix": "rec:for_you:",
            "max_rows": 1,
            "max_items": 1,
        },
    )
    home = PageLayout(name="Home", slug="home", sections=[section])
    db_session.add_all([movie, album, book, song, library, home])
    await db_session.commit()
    lists = ListService(db_session)

    async def create_list(name, entries):
        source = await lists.get_or_create_system_list(
            test_user.guid, update_source=f"rec:for_you:{name}", name=name
        )
        await lists.replace_items(
            source.guid,
            [(item.guid, kind, i) for i, (item, kind) in enumerate(entries)],
        )
        return source.guid

    await create_list("movies", [(movie, ListItemType.MOVIE)])
    await create_list("books", [(book, ListItemType.BOOK)])
    # A legacy mixed list must not spend the one visible slot on an unrelated item.
    music = await create_list(
        "music",
        [
            (movie, ListItemType.MUSIC),
            (album, ListItemType.MUSIC),
            (song, ListItemType.MUSIC),
        ],
    )

    async def rows(route):
        response = await client.get(
            f"/api/page-layouts/{route}/rendered", headers=user_headers
        )
        assert response.status_code == 200
        return [
            item["title"]
            for section in response.json()["sections"]
            for group in section["rendered_prefix_lists"]
            for item in group["items"]
        ]

    assert await rows("media-type/books") == ["Book"]
    assert await rows("media-type/music") == ["Album"]
    assert await rows(f"library/{library.guid}") == ["Album"]
    assert await rows("media-type/movies") == ["Movie"]
    assert await rows("media-type/games") == []
    section.config = {"list_update_source_prefix": "rec:for_you:", "max_rows": 5}
    await db_session.commit()
    assert set(await rows("slug/home")) == {"Book", "Album", "Track", "Movie"}

    response = await client.get(
        f"/api/lists/{music}/items?library_type=music&per_page=1&page=2",
        headers=user_headers,
    )
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 2
    assert [item["item_data"]["title"] for item in data["items"]] == ["Track"]


async def test_music_layout_uses_music_subtypes_in_latest_and_favorite_rows(
    client, db_session, user_headers
):
    artist = MediaItem(title="Artist", media_type=MediaType.ARTISTS)
    movie = MediaItem(title="Movie", media_type=MediaType.MOVIES)
    artist.files.append(MediaFile(file_path="/test/artist"))
    movie.files.append(MediaFile(file_path="/test/movie"))
    home = PageLayout(
        name="Home",
        slug="home",
        sections=[
            PageSection(section_type=SectionType.LATEST_ITEMS, order_index=0),
            PageSection(
                section_type=SectionType.FAVORITES,
                order_index=1,
                config={"max_items": 1},
            ),
        ],
    )
    db_session.add_all([artist, movie, home])
    await db_session.commit()
    for kind, item in (("music", artist), ("movies", movie)):
        result = await client.post(
            f"/api/favorites/{kind}/{item.guid}", headers=user_headers
        )
        assert result.status_code == 200

    for url in (
        "/api/suggestions/latest?media_type=MUSIC",
        "/api/favorites?type_prefix=music",
    ):
        result = await client.get(url, headers=user_headers)
        assert result.status_code == 200
        assert [x["title"] for x in result.json()["items"]] == ["Artist"]

    result = await client.get(
        "/api/page-layouts/media-type/music/rendered", headers=user_headers
    )
    assert result.status_code == 200
    sections = result.json()["sections"]
    assert [s["section_type"] for s in sections] == ["latest_items"]
    assert [item["title"] for item in sections[0]["rendered_items"]] == ["Artist"]
