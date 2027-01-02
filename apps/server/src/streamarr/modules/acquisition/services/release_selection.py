"""Read-only release selection shared by posters, notifications and download planning."""

import logging
import uuid
from collections import defaultdict
from itertools import batched
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, selectinload

from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.acquisition.services.policy import Assignment
from streamarr.modules.acquisition.services.quality_profile import (
    QualityProfileService,
    profile_type_for,
)
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.libraries.types.categories import plugin_key_for
from streamarr.modules.media.models.media import (
    MediaItem,
    MediaRelease,
    MediaType,
    usable_release,
)
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)


class ReleaseSelector:
    """Rank existing offers without enqueuing searches, imports or downloads."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def download_options(self):
        """Check transports before scoring interchangeable NZBs and torrents."""
        downloaders = await DownloaderService(self.db).get_all()
        return downloaders, DownloaderService.supported_link_types(downloaders)

    async def usable_releases(self, item, platform, link_types, excluded_titles):
        # Duplicate rows can predate serialized searches. An alias of a failed
        # source cannot outrank a genuine alternative, even under another title.
        failed = {
            (link.link_type, link.link.strip())
            for release in item.releases or []
            for link in release.links
            if release.blacklisted_reason is not None
            or link.blacklisted_reason is not None
        }
        releases = self._filter_blacklisted(item.releases or [])
        if item.media_type == MediaType.SONGS:
            from streamarr.modules.downloads.album_scope import (
                is_album_offer,
                missed_album_releases,
            )

            if any(map(is_album_offer, releases)):
                missing = set(await self.db.scalars(missed_album_releases(item.guid)))
                releases = [r for r in releases if r.guid not in missing]
        if excluded_titles:
            releases = [
                release
                for release in releases
                if ReleaseParser.normalize_title(release.title) not in excluded_titles
            ]
        releases = [
            release
            for release in releases
            if any(
                link.link_type in link_types
                and link.link.strip()
                and (link.link_type, link.link.strip()) not in failed
                for link in release.links
            )
        ]
        if item.media_type == MediaType.GAMES:
            from streamarr.modules.gaming.services.game_releases import game_releases

            targets = await game_releases(self.db, item.guid, link_types=link_types)
            eligible = (
                targets.get(platform, set())
                if platform
                else set().union(*targets.values())
            )
            return [release for release in releases if release.guid in eligible]
        return releases

    async def explain_selection(self, guid: uuid.UUID):
        """Rank available releases without starting a download."""
        item = await self.load_media_item(str(guid))
        if item is None:
            return None, None, {}
        best, decisions = await self.rank_loaded(item)
        return item, best, decisions

    async def rank_loaded(self, item: MediaItem, *, user_guid: str | None = None):
        """Explain a candidate with releases and links already loaded."""
        decisions: dict[str, dict] = {}
        if not item.releases:
            return None, decisions
        releases = item.releases
        if item.media_type == MediaType.GAMES:
            _, kinds = await self.download_options()
            releases = await self.usable_releases(item, None, kinds, frozenset())
        params = await self.scoring_params(item, user_guid)
        best = await MediaService(self.db).select_best_release(
            item, releases, decisions=decisions, require_links=True, **params
        )
        return best, decisions

    async def preferred_offers(
        self,
        items: dict[uuid.UUID, MediaItem],
        user_guid: str,
        link_types: frozenset[str],
        *,
        assignments: list[Assignment],
    ) -> dict[uuid.UUID, MediaRelease]:
        """Preview Play from the catalog, without fetching URLs or starting a search."""
        if not items or not link_types:
            return {}
        games = {
            key for key, item in items.items() if item.media_type == MediaType.GAMES
        }
        game_offers = {}
        if games:
            from streamarr.modules.gaming.services.game_releases import (
                game_release_targets,
            )

            targets = await game_release_targets(self.db, link_types, game_ids=games)
            game_offers = {
                key: set().union(*targets.get(key, {}).values()) for key in games
            }

        service = MediaService(self.db)
        profiles = await QualityProfileService.for_batch(
            self.db,
            {profile_type_for(item.media_type) for item in items.values()},
            assignments,
        )
        choices = {}
        params = {}
        # A single page of series can cover thousands of episodes. Retain
        # only their winners and bound both bind parameters and result size.
        for keys in batched(items, 256, strict=False):
            grouped = await self._offer_candidates(keys, link_types, game_offers)
            for key, releases in grouped.items():
                item = items[key]
                category = plugin_key_for(item.media_type)
                if category not in params:
                    params[category] = await self.scoring_params(item, user_guid)
                best = await service.select_best_release(
                    item, releases, profile_service=profiles, **params[category]
                )
                if best is not None:
                    choices[key] = best
        return choices

    async def _offer_candidates(self, keys, link_types, game_offers):
        # Check links in SQL instead of loading the link collection of every release.
        candidates = await self.db.scalars(
            select(MediaRelease)
            .options(
                load_only(
                    MediaRelease.media_item_guid,
                    MediaRelease.title,
                    MediaRelease.quality,
                    MediaRelease.release_metadata,
                    MediaRelease.publish_date,
                )
            )
            .where(
                MediaRelease.media_item_guid.in_(keys),
                usable_release(link_types),
            )
        )
        grouped: dict[uuid.UUID, list[MediaRelease]] = defaultdict(list)
        for release in candidates:
            key = release.media_item_guid
            if key not in game_offers or release.guid in game_offers[key]:
                grouped[key].append(release)

        return grouped

    async def load_media_item(
        self, media_item_guid: str, *, refresh: bool = False
    ) -> MediaItem | None:
        query = (
            select(MediaItem)
            .where(MediaItem.guid == uuid.UUID(str(media_item_guid)))
            .options(
                selectinload(MediaItem.releases).selectinload(MediaRelease.links),
            )
        )
        if refresh:
            # The session may already hold this item with an empty `releases`
            # collection. Without populate_existing, re-selecting returns that
            # stale instance and a fresh search looks like it found nothing.
            query = query.execution_options(populate_existing=True)
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    def _filter_blacklisted(self, releases: list[MediaRelease]) -> list[MediaRelease]:
        """Filter out blacklisted releases."""
        total_before = len(releases)
        filtered = [r for r in releases if r.blacklisted_reason is None]

        if len(filtered) < total_before:
            logger.info(
                "Filtered out %s blacklisted releases, %s remaining",
                total_before - len(filtered),
                len(filtered),
            )

        return filtered

    async def scoring_params(
        self, media_item: MediaItem, user_guid: str | None
    ) -> dict[str, Any]:
        """Load user language preference, codec settings, and library config for scoring."""
        user = None
        if user_guid:
            try:
                guid = uuid.UUID(str(user_guid))
            except ValueError:
                logger.warning(
                    "Ignoring invalid user reference during release selection"
                )
            else:
                user = await self.db.get(
                    User,
                    guid,
                    options=[load_only(User.audio_languages, User.quality_preferences)],
                )

        category = plugin_key_for(media_item.media_type).lower()
        languages = f"plugin.{category}.allowed_languages"
        prefer_codecs = "transcoding.prefer_compatible_codecs"
        # Do not silently drop library restrictions if the settings store fails.
        settings = await SettingsService(self.db).get_many([languages, prefer_codecs])
        allowed = settings[languages]
        prefs = user.quality_preferences if user and settings[prefer_codecs] else None
        codecs = prefs if isinstance(prefs, dict) else {}
        return {
            "user_languages": user.audio_languages if user else None,
            "allowed_languages": allowed
            if isinstance(allowed, list) and allowed
            else None,
            "supported_video_codecs": codecs.get("supported_video_codecs") or None,
            "supported_audio_codecs": codecs.get("supported_audio_codecs") or None,
            "codec_match_bonus": codecs.get("codec_match_bonus", 0),
            "codec_mismatch_penalty": codecs.get("codec_mismatch_penalty", 0),
        }
