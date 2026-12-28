"""Tests for TrendingService – discovery helpers and list management."""

import uuid
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import select

from streamarr.modules.collections.models.list import (
    List,
    ListItem,
    ListType,
)
from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaItem,
    MediaRelease,
    MediaType,
)
from streamarr.modules.recommendations.services.trending import TrendingService
from tests.sql_queries import record_sql

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def service(db_session):
    return TrendingService(db_session)


class TestDiscovery:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("kind", "method"),
        [
            (MediaType.MOVIES, "get_trending_movies"),
            (MediaType.SHOWS, "get_trending_shows"),
        ],
    )
    async def test_snapshot_is_ranked_and_unique(self, service, kind, method):
        tmdb = AsyncMock()
        fetch = getattr(tmdb, method)
        fetch.return_value = {"results": [{"id": 200}, {}, {"id": 100}, {"id": 200}]}
        with patch.object(service, "_get_tmdb", return_value=tmdb):
            ranked = await service.fetch_tmdb_ids(kind)

        assert ranked == [200, 100]
        assert await service.missing_tmdb_ids(kind, ranked) == ranked
        fetch.assert_awaited_once()
        tmdb.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_igdb_snapshot_uses_one_import_path_and_survives_an_outage(
        self, service: TrendingService, db_session
    ):
        igdb = AsyncMock()
        rows = [
            {
                "id": n,
                "name": f"Adventure {n}",
                "cover": {"image_id": f"abc{n}"},
                "screenshots": [{"image_id": "test"}],
                "storyline": "An adventure",
                "platforms": [{"name": "Super Nintendo"}],
                "genres": [{"name": "Adventure"}],
                "first_release_date": 946684800,
            }
            for n in (600, 500)
        ]
        igdb.get_trending_games.side_effect = [rows, rows[::-1], []]
        result = await service.update_trending_games_list(igdb)
        assert result["imported_count"] == 2

        async def titles():
            games = (
                await db_session.scalars(
                    select(MediaItem)
                    .join(ListItem, ListItem.item_guid == MediaItem.guid)
                    .where(MediaItem.media_type == MediaType.GAMES)
                    .order_by(ListItem.order_index)
                )
            ).all()
            assert all(
                game.description == "An adventure"
                and game.backdrop_path.endswith("test.jpg")
                for game in games
            )
            assert all(
                game.availability_status == "unknown" and game.release_date.year == 2000
                for game in games
            )
            return [game.title for game in games]

        assert await titles() == ["Adventure 600", "Adventure 500"]
        second = await service.update_trending_games_list(igdb)
        assert (
            second["imported_count"]
            == second["items_added"]
            == second["items_removed"]
            == 0
        )
        assert await titles() == ["Adventure 500", "Adventure 600"]
        await service.update_trending_games_list(igdb)
        assert await titles() == ["Adventure 500", "Adventure 600"]
        igdb.get_normalized_details.assert_not_awaited()


# ---------------------------------------------------------------------------
# List management
# ---------------------------------------------------------------------------


class TestListManagement:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("kind", "source", "name"),
        [
            (MediaType.MOVIES, "trending_movies", "Trending Movies"),
            (MediaType.SHOWS, "trending_shows", "Trending TV Shows"),
        ],
    )
    async def test_system_list_created_without_user(
        self, service, db_session, kind, source, name
    ):
        await service.update_tmdb_list(kind, [])
        await service.update_tmdb_list(kind, [])
        chart = (
            await db_session.scalars(select(List).where(List.update_source == source))
        ).one()
        assert chart.name == name
        assert chart.list_type == ListType.SYSTEM
        assert chart.owner_guid is None

    @pytest.mark.asyncio
    async def test_update_trending_games_list_creates_list(
        self, service: TrendingService, db_session
    ):
        mock_igdb = AsyncMock()
        mock_igdb.get_trending_games = AsyncMock(return_value=[])
        service._igdb = mock_igdb

        await service.update_trending_games_list()

        result = await db_session.execute(
            select(List).where(List.update_source == "trending_games")
        )
        lst = result.scalar_one_or_none()
        assert lst is not None
        assert lst.name == "Trending Games"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("size", [3, 20])
    async def test_ranked_movies_do_not_query_per_title(
        self, service, db_session, size
    ):
        from streamarr.modules.acquisition.tasks import search_media_item_releases

        movies = []
        for i in range(size):
            movie = MediaItem(
                guid=uuid.uuid4(), title=f"Movie {i}", media_type=MediaType.MOVIES
            )
            db_session.add_all(
                [
                    movie,
                    MediaExternalId(
                        media_item=movie, provider="tmdb", external_id=str(i + 1)
                    ),
                ]
            )
            if i:
                db_session.add(
                    MediaRelease(media_item_guid=movie.guid, title=f"Release {i}")
                )
            movies.append(movie)
        db_session.add(
            MediaExternalId(
                media_item=MediaItem(title="Show 1", media_type=MediaType.SHOWS),
                provider="tmdb",
                external_id="1",
            )
        )
        await db_session.commit()
        ranked = list(range(size, 0, -1))
        with record_sql(db_session, selects_only=True) as reads:
            with patch.object(
                search_media_item_releases, "kiq", AsyncMock()
            ) as enqueue:
                assert await service.missing_tmdb_ids(MediaType.MOVIES, ranked) == []
                await service.update_tmdb_list(MediaType.MOVIES, ranked)
                enqueue.assert_awaited_once_with(str(movies[0].guid))
        assert len(reads) <= 6, reads
        chart = (await db_session.scalars(select(List))).one()
        assert chart.item_count == size
        items = (
            select(ListItem.item_guid)
            .where(ListItem.list_guid == chart.guid)
            .order_by(ListItem.order_index)
        )
        expected = [item.guid for item in reversed(movies)]
        assert list(await db_session.scalars(items)) == expected
        await service.update_tmdb_list(MediaType.MOVIES, [])
        assert list(await db_session.scalars(items)) == expected
        await service.update_tmdb_list(MediaType.MOVIES, [2, size])
        await db_session.refresh(chart)
        assert chart.item_count == 2
        assert list(await db_session.scalars(items)) == [
            movies[1].guid,
            movies[-1].guid,
        ]
