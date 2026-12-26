"""Run the weekly release refresh, retrying only unfinished listeners."""

import logging
from datetime import UTC, datetime, time

from sqlalchemy import select

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.tick_lock import tick_lock
from streamarr.modules.collections.models.list import RELEASE_RADAR, List
from streamarr.modules.libraries.services.library import LibraryService
from streamarr.modules.media.models.media import MediaType
from streamarr.modules.metadata.services.metadata import MetadataService
from streamarr.modules.music.services.release_radar import (
    WeeklyReleases,
    refresh_listener,
    release_friday,
)
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)


async def refresh_radars() -> None:
    async with tick_lock("music:release-radar", ttl=300, renew=True) as acquired:
        if not acquired:
            return

        now = datetime.now(UTC)
        friday = release_friday(now.date())
        async with sessionmanager.session() as db:
            if (
                MediaType.SONGS.value
                in await LibraryService(db).get_disabled_media_types()
            ):
                return
            finished = (
                select(List.guid)
                .where(
                    List.owner_guid == User.guid,
                    List.update_source == RELEASE_RADAR,
                    List.last_auto_update
                    >= datetime.combine(friday, time.min, tzinfo=UTC),
                )
                .exists()
            )
            pending = list(
                await db.scalars(
                    select(User.guid).where(User.is_active.is_(True), ~finished)
                )
            )
        if not pending:
            return

        # The provider enforces a shared rate limit. Avoid fan-out to many users.
        updated = failures = 0
        async with (
            sessionmanager.session() as config_db,
            MetadataService(config_db).recording_providers() as sources,
        ):
            if not sources:
                return
            await config_db.commit()
            week = WeeklyReleases(sources, friday)
            for guid in pending:
                try:
                    async with sessionmanager.session() as db:
                        user = await db.get(User, guid)
                        if (
                            user
                            and await refresh_listener(db, user, week, now) is not None
                        ):
                            updated += 1
                except Exception as exc:
                    failures += 1
                    logger.warning("Release Radar deferred (%s)", type(exc).__name__)
        logger.info(
            "Release Radar updated %d playlists, deferred %d", updated, failures
        )
        if failures:
            raise RuntimeError(f"Unable to refresh {failures} Release Radar playlists")
