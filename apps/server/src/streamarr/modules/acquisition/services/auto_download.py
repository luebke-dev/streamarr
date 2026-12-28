"""Auto-download service - selects and dispatches the best release for a media item."""

import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass
from itertools import batched
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, selectinload

from streamarr.modules.acquisition.models.media_watch import MediaIssue
from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.acquisition.services.quality_profile import plugin_key_for
from streamarr.modules.downloads.clients.base import NORMAL
from streamarr.modules.downloads.models.downloads import Download
from streamarr.modules.downloads.queries import (
    ACTIVE_DOWNLOAD,
    has_active_download,
    youtube_unsearched,
)
from streamarr.modules.downloads.services.dispatch import reserve_download
from streamarr.modules.downloads.services.downloader import DownloaderService
from streamarr.modules.media.models.media import (
    DOWNLOAD_LINK_TYPES,
    MediaFile,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
    usable_release,
)
from streamarr.modules.media.services.media import MediaService
from streamarr.modules.media.services.media_hierarchy import is_show_tree
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReleasePlan:
    item: MediaItem
    release: MediaRelease
    downloaders: Any
    link_types: frozenset[str]


class AutoDownloadService:
    """Handles eligibility checks, release selection, and download dispatch."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def auto_download(
        self,
        media_item_guid: str,
        user_preferences: dict[str, Any] | None = None,
        user_guid: str | None = None,
        *,
        priority: int = NORMAL,
        upgrade: bool = False,
        replace_media_file_guid: str | None = None,
        backfill: bool = False,
        platform: str | None = None,
        search_missing: bool = True,
    ) -> dict[str, Any] | None:
        """Automatically download the best available release for a media item.

        Returns a dict with download info on success, or None if no download was created.

        Args:
            media_item_guid: GUID of the media item
            user_preferences: Optional user quality preferences
            user_guid: Optional GUID of the requesting user (used for language scoring)
            upgrade: When True this is a quality upgrade — an existing file is
                allowed (and will be replaced on successful import). The new
                release must still be a profile-allowed improvement.
            replace_media_file_guid: GUID of the MediaFile this upgrade replaces.
            backfill: When True this is part of a deliberate favorites backfill
                (acquire-missing only; does not bypass the file-exists check).
        """
        logger.info("Starting auto-download for media item %s", media_item_guid)

        # Load media item with releases
        media_item = await self.load_media_item(media_item_guid)
        if not media_item:
            logger.warning("Media item %s not found", media_item_guid)
            return None

        # Check eligibility
        if not await self._is_eligible(media_item, upgrade=upgrade, platform=platform):
            # A different worker may have claimed this item since Play.
            if priority > NORMAL:
                from streamarr.modules.downloads.services.download_control import (
                    prioritize_playback,
                )
                from streamarr.modules.playback.queries import current_download

                existing = await current_download(self.db, media_item.guid)
                if existing:
                    await prioritize_playback(self.db, existing, priority=priority)
            return None

        plan = await self.plan_release(
            media_item, user_guid, user_preferences, platform, search_missing=search_missing,
            replacing=replace_media_file_guid if upgrade else None
        )
        if plan is None:
            return None
        download = await self.queue_plan(
            plan,
            user_guid,
            priority=priority,
            upgrade=upgrade,
            backfill=backfill,
            replace_media_file_guid=replace_media_file_guid,
        )
        if download is None:
            return None
        return {
            "download_guid": str(download.guid),
            "title": plan.release.title,
            "media_item_guid": media_item_guid,
        }

    async def plan_release(
        self,
        media_item: MediaItem,
        user_guid: str | None,
        user_preferences: dict[str, Any] | None = None,
        platform: str | None = None,
        *,
        excluded_titles: frozenset[str] = frozenset(),
        search_missing: bool = True,
        replacing: str | None = None,
    ) -> ReleasePlan | None:
        """Use the same profile, language and scoring rules for every acquisition."""
        downloaders, link_types = await self._download_options()
        if not link_types:
            logger.warning("No compatible downloader configured")
            return None
        candidates = await self._release_candidates(
            media_item, platform, link_types, user_guid, excluded_titles, search_missing
        )
        if candidates is None:
            return None
        media_item, releases = candidates
        if replacing:
            releases = await self._upgrade_candidates(media_item,replacing,releases)
            if not releases:
                return None
        scoring_params = await self._resolve_scoring_params(media_item, user_guid)
        best_release = await MediaService(self.db).select_best_release(
            media_item,
            releases,
            user_preferences,
            require_links=True,
            **scoring_params,
        )
        if not best_release:
            logger.warning(
                "No suitable release found for media item %s", media_item.guid
            )
            return None
        if media_item.media_type == MediaType.GAMES and platform:
            # Only reached after validation against the actual release targets.
            # Persist the selected system even if the filename omits it.
            best_release.release_metadata = {
                **(best_release.release_metadata or {}), "game_platform": platform,
            }
        return ReleasePlan(media_item, best_release, downloaders, link_types)

    async def queue_plan(
        self,
        plan: ReleasePlan,
        user_guid: str | None,
        *,
        priority: int = NORMAL,
        upgrade: bool = False,
        backfill: bool = False,
        replace_media_file_guid: str | None = None,
        issue: MediaIssue | None = None,
    ) -> Download | None:
        best_link = await self._eligible_link(
            plan.item, plan.release, upgrade, backfill, plan.link_types, issue=issue
        )
        if not best_link:
            return None
        downloader = await self._get_downloader(plan.item, best_link, plan.downloaders)
        if not downloader:
            return None
        return await self._create_download(
            plan.item,
            plan.release,
            best_link,
            downloader,
            user_guid,
            priority=priority,
            is_upgrade=upgrade,
            replace_media_file_guid=replace_media_file_guid,
            issue=issue,
        )

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #

    async def _upgrade_candidates(self,item,replacing,releases):
        """A higher-scoring non-target release must not hide a matching direct copy."""
        from streamarr.modules.acquisition.services.quality_profile import (
            QualityProfileService,
        )
        from streamarr.modules.storage.services.optimization_plan import direct_upgrade

        file = await self.db.get(MediaFile, uuid.UUID(str(replacing)))
        if file is None or file.media_item_guid != item.guid:
            return []
        policy = await QualityProfileService(self.db).optimized_policy(item,file)
        if policy is None:
            return releases
        return [r for r in releases if direct_upgrade(file,r,policy)]

    async def _download_options(self):
        """Check transports before scoring interchangeable NZBs and torrents."""
        downloaders = await DownloaderService(self.db).get_all()
        return downloaders, DownloaderService.supported_link_types(downloaders)

    async def _release_candidates(
        self,
        item: MediaItem,
        platform: str | None,
        link_types: frozenset[str],
        user_guid: str | None,
        excluded_titles: frozenset[str],
        search_missing: bool = True,
    ) -> tuple[MediaItem, list[MediaRelease]] | None:
        """Search once if no cached release matches the requested format and downloader."""
        releases = await self._usable_releases(item, platform, link_types, excluded_titles)
        if releases and not (
            search_missing
            and item.media_type == MediaType.SONGS
            and "youtube" in link_types
            and await youtube_unsearched(self.db, item.guid)
        ):
            return item, releases

        if not search_missing:
            return None
        refreshed = await self._search_missing(item, user_guid)
        if refreshed is None:
            return None
        releases = await self._usable_releases(
            refreshed, platform, link_types, excluded_titles
        )
        if not releases:
            logger.warning("No usable release for media item %s", refreshed.guid)
            return None
        return refreshed, releases

    async def _usable_releases(self, item, platform, link_types, excluded_titles):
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
        if item.media_type == MediaType.GAMES:
            from streamarr.modules.gaming.services.game_releases import game_releases

            targets = await game_releases(self.db, item.guid, link_types=link_types)
            eligible = targets.get(platform, set()) if platform else set().union(*targets.values())
            return [release for release in releases if release.guid in eligible]
        return [
            release for release in releases
            if any(
                link.link_type in link_types
                and link.blacklisted_reason is None
                and link.link.strip()
                for link in release.links
            )
        ]

    async def _search_missing(self, media_item, user_guid):
        guid = media_item.guid
        try:
            from streamarr.modules.acquisition.services.release_search import (
                ReleaseSearchService,
            )

            await ReleaseSearchService(self.db).search_and_store_releases(
                str(guid), user_guid, force=True
            )
            await self.db.commit()
        except Exception as exc:
            await self.db.rollback()
            logger.warning(
                "Release search before download failed for %s: %s",
                guid, exc,
            )
        return await self.load_media_item(str(guid), refresh=True)

    async def _eligible_link(
        self, media_item, best_release, upgrade, backfill, link_types, *, issue=None
    ):
        # Final upgrade guard: never replace an existing file unless the
        # chosen release is a genuine profile-allowed improvement.
        if upgrade:
            from streamarr.modules.acquisition.services import upgrade_interfaces as ui

            if not await ui.is_upgrade_wanted(
                self.db, media_item, best_release
            ):
                logger.info(
                    "Best release for %s is not an upgrade, skipping",
                    media_item.guid,
                )
                return None

        profile = None
        if backfill or upgrade:
            from streamarr.modules.acquisition.services.quality_profile import (
                QualityProfileService,
            )
            from streamarr.modules.acquisition.services.release_rules import ready_at

            profile = await QualityProfileService(self.db).resolve_profile(media_item)
            due = ready_at(best_release, profile)
            if due:
                # The normal deferred queue is item-based. It cannot exclude
                # the reported release or check that the issue is still open.
                if issue is not None:
                    return None
                from streamarr.modules.acquisition.services.events import record

                record(
                    self.db,
                    media_item.guid,
                    "deferred",
                    f"{best_release.title} · {due.isoformat()}",
                )
                media_item.deferred_until = due
                await self.db.commit()
                return None

        best_link = await self._get_best_link(best_release, profile, link_types)
        if not best_link:
            logger.warning(
                "Best release has no download links for media item %s",
                media_item.guid,
            )
            return None

        # Get appropriate downloader (depends on link type, not media type —
        # a movie may have nzb or magnet links and they go to different services)
        return best_link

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
            _, kinds = await self._download_options()
            releases = await self._usable_releases(item, None, kinds, frozenset())
        params = await self._resolve_scoring_params(item, user_guid)
        best = await MediaService(self.db).select_best_release(
            item, releases, decisions=decisions, require_links=True, **params
        )
        return best, decisions

    async def preferred_offers(
        self,
        items: dict[uuid.UUID, MediaItem],
        user_guid: str,
        link_types: frozenset[str],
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
                    params[category] = await self._resolve_scoring_params(item, user_guid)
                best = await service.select_best_release(item, releases, **params[category])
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

    async def _is_eligible(
        self, media_item: MediaItem, *, upgrade: bool = False, platform: str | None = None
    ) -> bool:
        """Check if media item is eligible for download.

        Normally an item with an existing file (or an in-progress download)
        is skipped. For ``upgrade=True`` an existing file is *expected* and
        the file-exists check is bypassed (the completion handler swaps the
        old file for the new one); the in-progress check still applies so we
        never double-dispatch.
        """
        if not upgrade and await self._has_file(media_item, platform):
            logger.info("Media item %s already has a file, skipping", media_item.guid)
            return False

        # Check if download already in progress
        if await has_active_download(self.db, media_item.guid):
            logger.info(
                "Download already in progress for media item %s", media_item.guid
            )
            return False

        # Global cap on concurrent upgrade downloads so enabling upgrades on
        # a large library can't storm the downloaders.
        if upgrade:
            try:
                cap = int(
                    await SettingsService(self.db).get(
                        "automation.max_concurrent_upgrade_downloads", 3
                    )
                    or 3
                )
            except Exception:
                cap = 3
            active_upgrades = await self.db.execute(
                select(func.count())
                .select_from(Download)
                .where(Download.is_upgrade.is_(True))
                .where(ACTIVE_DOWNLOAD)
            )
            if (active_upgrades.scalar() or 0) >= cap:
                logger.info(
                    "Upgrade concurrency cap (%d) reached, deferring %s",
                    cap, media_item.guid,
                )
                return False

        return True

    async def _has_file(self, item: MediaItem, platform: str | None) -> bool:
        owner = MediaFile.media_item_guid == item.guid
        if not platform or item.media_type != MediaType.GAMES:
            return bool(await self.db.scalar(select(MediaFile.guid).where(owner).limit(1)))

        from streamarr.modules.gaming.services.game_platforms import platform_from_path

        paths = await self.db.execute(select(MediaFile.file_path, MediaFile.format).where(owner))
        return any(platform_from_path(path, fmt) in (None, platform) for path, fmt in paths)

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

    async def _resolve_scoring_params(
        self, media_item: MediaItem, user_guid: str | None
    ) -> dict[str, Any]:
        """Load user language preference, codec settings, and library config for scoring."""
        resolved_user_languages: list[str] | None = None
        resolved_supported_video_codecs: list[str] = []
        resolved_supported_audio_codecs: list[str] = []
        resolved_codec_match_bonus: int = 0
        resolved_codec_mismatch_penalty: int = 0

        if user_guid:
            try:
                user_obj = await self.db.get(User, uuid.UUID(str(user_guid)))
                if user_obj:
                    resolved_user_languages = user_obj.audio_languages
                    qp = user_obj.quality_preferences or {}
                    resolved_supported_video_codecs = qp.get(
                        "supported_video_codecs", []
                    )
                    resolved_supported_audio_codecs = qp.get(
                        "supported_audio_codecs", []
                    )
                    resolved_codec_match_bonus = qp.get("codec_match_bonus", 0)
                    resolved_codec_mismatch_penalty = qp.get(
                        "codec_mismatch_penalty", 0
                    )
            except Exception as e:
                logger.warning("Could not load user language for scoring: %s", e)

        # Load library allowed_languages
        resolved_allowed_languages: list[str] = []
        settings_service = SettingsService(self.db)
        try:
            media_type_str = plugin_key_for(media_item.media_type).lower()
            raw_allowed = await settings_service.get(
                f"plugin.{media_type_str}.allowed_languages", []
            )
            if isinstance(raw_allowed, list):
                resolved_allowed_languages = raw_allowed
        except Exception as e:
            logger.warning("Could not load allowed_languages for scoring: %s", e)

        # Check if admin enabled codec-aware downloads
        try:
            prefer_compatible = await settings_service.get(
                "transcoding.prefer_compatible_codecs", False
            )
            if not prefer_compatible:
                resolved_supported_video_codecs = []
                resolved_supported_audio_codecs = []
                resolved_codec_match_bonus = 0
                resolved_codec_mismatch_penalty = 0
        except Exception as e:
            logger.warning("Could not load prefer_compatible_codecs setting: %s", e)

        return {
            "user_languages": resolved_user_languages,
            "allowed_languages": resolved_allowed_languages or None,
            "supported_video_codecs": resolved_supported_video_codecs or None,
            "supported_audio_codecs": resolved_supported_audio_codecs or None,
            "codec_match_bonus": resolved_codec_match_bonus,
            "codec_mismatch_penalty": resolved_codec_mismatch_penalty,
        }

    async def _get_best_link(self, release: MediaRelease, profile=None, link_types=DOWNLOAD_LINK_TYPES) -> MediaReleaseLink | None:
        """Choose from current non-blacklisted links, preferring the shortest configured delay.

        Links marked blacklisted by ``try_alternative_link`` (a known-dead NZB /
        magnet) must be skipped so a later auto-download for the same release
        doesn't re-dispatch the failed link and burn a retry cycle.
        """
        links_result = await self.db.execute(
            select(MediaReleaseLink).where(
                MediaReleaseLink.media_release_guid == release.guid,
                MediaReleaseLink.link_type.in_(link_types),
                MediaReleaseLink.blacklisted_reason.is_(None),
                func.trim(MediaReleaseLink.link) != "",
            )
        )
        links = links_result.scalars().all()
        if profile and (profile.usenet_delay or profile.torrent_delay):
            from streamarr.modules.acquisition.services.release_rules import delay

            return min(links, key=lambda link: delay(link, profile), default=None)
        return links[0] if links else None

    async def _get_downloader(
        self, media_item: MediaItem, link: MediaReleaseLink, downloaders=None
    ) -> Any | None:
        """Match NZB, torrent or magnet links to configured transports."""
        if downloaders is None:
            downloaders = await DownloaderService(self.db).get_all()
        if not downloaders:
            logger.warning("No downloaders configured")
            return None

        matches = DownloaderService.compatible_clients(downloaders, link.link_type)
        if not matches:
            logger.warning("No configured downloader matches link_type=%r", link.link_type)
            return None
        return matches[0]

    async def _create_download(
        self,
        media_item: MediaItem,
        best_release: MediaRelease,
        best_link: MediaReleaseLink,
        downloader: Any,
        user_guid: str | None,
        *,
        priority: int = NORMAL,
        is_upgrade: bool = False,
        replace_media_file_guid: str | None = None,
        issue: MediaIssue | None = None,
    ) -> Download | None:
        """Create the Download record, commit, and dispatch the download task."""
        replaces_guid: uuid.UUID | None = None
        if replace_media_file_guid:
            try:
                replaces_guid = uuid.UUID(str(replace_media_file_guid))
            except (ValueError, TypeError):
                replaces_guid = None
        download = Download(
            guid=uuid.uuid4(),
            downloader_id=downloader.guid,
            external_id=None,
            title=best_release.title,
            type=media_item.media_type.value,
            status="pending",
            priority=priority,
            media_release_link_guid=best_link.guid,
            user_guid=uuid.UUID(user_guid) if user_guid else None,
            is_upgrade=is_upgrade,
            replaces_media_file_guid=replaces_guid,
        )
        active = await reserve_download(self.db, download)
        if active is not None and issue is not None:
            # Commit the relationship with the claim, before contacting the broker.
            issue.download_guid = active.guid
            issue.automation_state = "downloading"
        if active is not download:
            await self.db.commit()
            return active
        from streamarr.modules.acquisition.services.events import record

        record(self.db, media_item.guid, "download", f"Download · {best_release.title}")
        await self.db.commit()

        logger.info(
            "Created download for media item %s: %s",
            media_item.title,
            best_release.title,
        )

        # Dispatch to appropriate download task
        await dispatch_download(media_item.media_type, best_link.guid, user_guid)

        return download


async def dispatch_download(media_type: str, link_guid: uuid.UUID, user_guid: str | None) -> None:
    """Route both initial and retried grabs, including legacy MUSIC and SHOWS rows."""
    from streamarr.modules.downloads.tasks import (
        add_download,
        add_music_download,
        add_show_download,
    )

    kind = media_type.upper()
    if kind in (MediaType.SONGS, MediaType.ALBUMS, "MUSIC"):
        task = add_music_download
    elif is_show_tree(kind):
        task = add_show_download
    else:
        task = add_download
    await task.kiq(str(link_guid), user_guid)
