"""Measure the authenticated player navigation path with real SQL and ASGI."""

import logging
from statistics import median
from time import perf_counter

from sqlalchemy import event

from streamarr.modules.media.models.media import MediaType

from .test_media_api import _create_media_item


async def test_navigation_cost(client, db_session, user_headers):
    show = await _create_media_item(
        db_session, title="Show", media_type=MediaType.SHOWS
    )
    season = await _create_media_item(
        db_session,
        title="Season",
        media_type=MediaType.SHOWS,
        parent_guid=show.guid,
        sequence_number=1,
    )
    episodes = [
        await _create_media_item(
            db_session,
            title=f"Episode {i}",
            media_type=MediaType.SHOWS,
            parent_guid=season.guid,
            sequence_number=i,
        )
        for i in range(1, 4)
    ]
    path = f"/api/media/{episodes[1].guid}/"
    engine = db_session.get_bind()
    calls = []

    def record(*_args):
        calls.append(1)

    async def measure(routes):
        times = []
        for _ in range(6):
            calls.clear()
            start = perf_counter()
            result = {}
            for route in routes:
                response = await client.get(path + route, headers=user_headers)
                assert response.status_code == 200
                result.update(response.json())
            times.append((perf_counter() - start) * 1000)
        logging.info(
            "%s: %d SQL, median %.2f ms", routes, len(calls), median(times[1:])
        )
        return result, len(calls)

    event.listen(engine, "before_cursor_execute", record)
    try:
        separate, original = await measure(["previous-episode", "next-episode"])
        combined, count = await measure(["episode-navigation"])
        assert combined == separate
        assert count < original
        assert separate["previous_episode"]["guid"] == str(episodes[0].guid)
        assert separate["next_episode"]["guid"] == str(episodes[2].guid)
    finally:
        event.remove(engine, "before_cursor_execute", record)


async def test_navigation_enforces_age_limits(
    client, db_session, test_user, user_headers
):
    test_user.parental_max_age = 12
    season = await _create_media_item(db_session, media_type=MediaType.SHOWS, min_age=0)
    episodes = [
        await _create_media_item(
            db_session,
            media_type=MediaType.SHOWS,
            parent_guid=season.guid,
            sequence_number=i,
            min_age=age,
        )
        for i, age in enumerate([18, 6, 16], start=1)
    ]
    path = f"/api/media/{episodes[1].guid}/episode-navigation"
    assert (await client.get(path)).status_code == 401
    result = await client.get(path, headers=user_headers)
    assert result.json() == {"previous_episode": None, "next_episode": None}
    denied = await client.get(
        f"/api/media/{episodes[0].guid}/episode-navigation", headers=user_headers
    )
    assert denied.status_code == 404
