"""Release search service - orchestrates searching, matching, and persisting releases."""

import logging
import re
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from streamarr.libraries import get_plugin_instance
from streamarr.models.media import (
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
)
from streamarr.services.indexer import IndexerService
from streamarr.services.media_hierarchy import hierarchy_labels, is_show_tree
from streamarr.services.release_matcher import ReleaseMatcher
from streamarr.utils.extra_data import load_extra_data

logger = logging.getLogger(__name__)


class ReleaseSearchService:
    """Orchestrates release search, matching, deduplication, and persistence."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def search_and_store_releases(
        self,
        media_item_guid: str,
        user_guid: str | None = None,
        *,
        force: bool = False,
    ) -> None:
        """Search for releases for a media item and store matching ones.

        Args:
            media_item_guid: GUID of the media item to search releases for
            user_guid: Optional GUID of the user who triggered the search
            force: When True (deliberate favorites backfill / upgrade scan)
                re-search even if releases-with-links already exist and do
                not reject a root show — caller targets leaves itself.
        """
        logger.info("Starting release search for media item %s", media_item_guid)

        # Load media item with relationships
        media_item = await self._load_media_item(media_item_guid)
        if not media_item:
            logger.warning("Media item %s not found", media_item_guid)
            return

        # Check if item already has releases with download links
        if not force and self._has_releases_with_links(media_item):
            return

        # Validate media type is searchable
        if not self._is_searchable(media_item, force=force):
            return

        # Extract external IDs
        external_ids_info = self._extract_external_ids(media_item)

        # Validate required external IDs
        if not self._validate_external_ids(media_item, external_ids_info):
            return

        # Resolve show context for episodes
        show_context = await self._resolve_show_context(media_item, external_ids_info)

        # Search indexers for releases
        indexer_service = IndexerService(self.db)
        releases_data = await self._search_indexers(
            media_item, indexer_service, external_ids_info, show_context
        )

        if releases_data is None:
            return

        # Build matching context and filter releases
        matching_releases = await self._match_releases(
            media_item, releases_data, external_ids_info, show_context
        )

        logger.info(
            "Filtered to %s matching releases (rejected %s)",
            len(matching_releases),
            len(releases_data) - len(matching_releases),
        )

        # Persist releases to database
        release_count = await self._persist_releases(
            media_item, matching_releases
        )

        from streamarr.services.acquisition import record

        record(
            self.db,
            media_item.guid,
            "search",
            f"Search · {release_count}/{len(releases_data)}",
        )
        # Update last_searched_at
        media_item.last_searched_at = datetime.now(UTC)
        await self.db.commit()

        logger.info(
            "Successfully stored %s matching releases for media item %s (filtered from %s raw results)",
            release_count,
            media_item.title,
            len(releases_data),
        )

        if release_count > 0:
            logger.info(
                "Found %s releases for %s — ready for on-demand download",
                release_count,
                media_item.title,
            )

        # Publish WebSocket event for real-time UI updates
        await self._publish_releases_updated(media_item, release_count, len(releases_data))

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #

    async def _load_media_item(self, media_item_guid: str) -> MediaItem | None:
        # parent is eager-loaded so book search can read parent.title (author)
        # without triggering a lazy load mid-async-flow.
        result = await self.db.execute(
            select(MediaItem)
            .where(MediaItem.guid == uuid.UUID(str(media_item_guid)))
            .options(
                selectinload(MediaItem.external_ids),
                selectinload(MediaItem.releases).selectinload(MediaRelease.links),
                selectinload(MediaItem.parent),
            )
        )
        return result.scalar_one_or_none()

    def _has_releases_with_links(self, media_item: MediaItem) -> bool:
        """Check if item already has releases WITH download links."""
        releases_with_links = [
            r for r in (media_item.releases or []) if r.links
        ]
        if releases_with_links:
            logger.info(
                "Media item %s already has %s releases with links, skipping search",
                media_item.guid,
                len(releases_with_links),
            )
            return True

        if media_item.releases:
            logger.info(
                "Media item %s has %s releases but none have links, re-searching",
                media_item.guid,
                len(media_item.releases),
            )
        return False

    def _item_search(self, media_type: MediaType):
        """Non-series searches share the same indexer arguments."""
        return {
            MediaType.MOVIES: self._search_movie_releases,
            MediaType.SONGS: self._search_music_releases,
            MediaType.BOOKS: self._search_book_releases,
            MediaType.GAMES: self._search_game_releases,
        }.get(media_type)

    def _is_searchable(
        self, media_item: MediaItem, *, force: bool = False
    ) -> bool:
        """Check if this media type supports release search."""
        if not is_show_tree(media_item.media_type) and self._item_search(media_item.media_type) is None:
            logger.info(
                "Media item %s is type %s, skipping release search",
                media_item.guid,
                media_item.media_type,
            )
            return False

        # For series, only search for items with a parent (episodes/seasons).
        # A forced backfill/upgrade may target a root show (season-pack);
        # let it through — the downstream pipeline no-ops gracefully if it
        # can't resolve a season/episode.
        if (
            not force
            and media_item.media_type == MediaType.SHOWS
            and not media_item.parent_guid
        ):
            logger.info(
                "Media item %s is a root show, skipping release search",
                media_item.guid,
            )
            return False

        return True

    def _extract_external_ids(self, media_item: MediaItem) -> dict[str, str | None]:
        """Extract external IDs from a media item."""
        ids: dict[str, str | None] = {
            "tmdb": None,
            "imdb": None,
            "tvdb": None,
            "spotify": None,
            "openlibrary": None,
            "isbn": None,
            "igdb": None,
        }
        for ext_id in media_item.external_ids:
            if ext_id.provider in ids:
                ids[ext_id.provider] = ext_id.external_id
        return ids

    def _validate_external_ids(
        self, media_item: MediaItem, ids: dict[str, str | None]
    ) -> bool:
        """Validate that required external IDs are present."""
        if not ids.get("tmdb") and (
            media_item.media_type == MediaType.MOVIES
            or (media_item.media_type == MediaType.SHOWS and not media_item.parent_guid)
        ):
            logger.warning(
                "No TMDB ID found for media item %s, cannot search releases",
                media_item.title,
            )
            return False
        if media_item.media_type == MediaType.SONGS and not ids["spotify"]:
            logger.warning(
                "No Spotify ID found for song %s, cannot search releases",
                media_item.title,
            )
            return False
        return True

    async def _resolve_show_context(
        self, media_item: MediaItem, ids: dict[str, str | None]
    ) -> dict[str, Any]:
        """Resolve the bounded show hierarchy, including legacy SHOWS-only rows."""
        context: dict[str, Any] = {
            "show": None, "show_title": None, "season_number": None, "episode_number": None,
        }
        if not is_show_tree(media_item.media_type) or not media_item.parent_guid:
            return context

        # The normal search path has already loaded the parent into the identity map.
        parent = await self.db.get(MediaItem, media_item.parent_guid)
        if parent is None or parent.guid == media_item.guid:
            return context
        root_id = parent.parent_guid or parent.guid
        if root_id == media_item.guid or parent.parent_guid == parent.guid:
            return context
        result = await self.db.execute(
            select(MediaItem)
            .where(MediaItem.guid == root_id, MediaItem.media_type == MediaType.SHOWS)
            .options(joinedload(MediaItem.external_ids))
        )
        show = result.unique().scalar_one_or_none()
        if show is None or show.parent_guid:
            return context

        labels = hierarchy_labels(media_item, parent, show if parent.parent_guid else None)
        context.update(labels, show=show, parent_date=parent.release_date)
        if labels["episode_number"] is not None and labels["season_number"] is None:
            match = re.search(r"(?i)\b(?:season\s+|staffel\s+|s)(\d+)\b", parent.title or "")
            if match:
                context["season_number"] = int(match[1])
        for external in show.external_ids:
            if external.provider in ("tvdb", "imdb"):
                ids[external.provider] = external.external_id
        return context

    async def _search_indexers(
        self,
        media_item: MediaItem,
        indexer_service: IndexerService,
        ids: dict[str, str | None],
        show_context: dict[str, Any],
    ) -> list[dict[str, Any]] | None:
        """Query indexers based on media type. Returns None if search cannot proceed."""
        if is_show_tree(media_item.media_type):
            return await self._search_show_releases(
                media_item, indexer_service, ids, show_context
            )
        search = self._item_search(media_item.media_type)
        if search is None:
            return None
        return await search(media_item, indexer_service, ids)

    async def _search_movie_releases(
        self,
        media_item: MediaItem,
        indexer_service: IndexerService,
        ids: dict[str, str | None],
    ) -> list[dict[str, Any]]:
        releases_data: list[dict[str, Any]] = []
        if ids["imdb"]:
            logger.info("Searching for movie releases by IMDB ID: %s", ids["imdb"])
            releases_data = await indexer_service.search_movies(imdb_id=ids["imdb"])

        if not releases_data:
            year = None
            if media_item.release_date:
                year = media_item.release_date.year
            search_query = f"{media_item.title} {year}" if year else media_item.title
            logger.info("Searching for movie releases by title: %s", search_query)
            releases_data = await indexer_service.search_movies(query=search_query)

        return releases_data

    async def _search_show_releases(
        self,
        media_item: MediaItem,
        indexer_service: IndexerService,
        ids: dict[str, str | None],
        show_context: dict[str, Any],
    ) -> list[dict[str, Any]] | None:
        season_number = show_context["season_number"]
        episode_number = show_context["episode_number"]
        show_title = show_context["show_title"]
        show = show_context["show"]

        if season_number is None or episode_number is None:
            logger.warning(
                "Episode %s missing season/episode numbers (season=%s, episode=%s), cannot search",
                media_item.guid,
                season_number,
                episode_number,
            )
            return None

        if not show_title:
            show_title = show.title if show else media_item.title

        options = load_extra_data(show).get("monitoring", {})
        if isinstance(options, dict):
            for source, target in options.get("mapping", {}).items():
                if target == [season_number, episode_number]:
                    season_number, episode_number = map(int, source.split("x"))
                    break
            else:
                token = None
                if options.get("series_type") == "daily" and media_item.release_date:
                    token = media_item.release_date.strftime("%Y.%m.%d")
                elif options.get("series_type") == "anime":
                    token = str(
                        load_extra_data(media_item).get(
                            "absolute_number", options.get("offset", 0) + episode_number
                        )
                    )
                if token:
                    return await indexer_service.search_shows(
                        query=f"{show_title} {token}"
                    )
        search_query = f"{show_title} S{season_number:02d}E{episode_number:02d}"
        logger.info(
            "Searching for episode releases: %s (tvdb=%s, imdb=%s)",
            search_query,
            ids["tvdb"],
            ids["imdb"],
        )
        return await indexer_service.search_shows(
            query=search_query,
            tvdb_id=ids["tvdb"],
            imdb_id=ids["imdb"],
            season=str(season_number),
            episode=str(episode_number),
        )

    async def _search_music_releases(
        self,
        media_item: MediaItem,
        indexer_service: IndexerService,
        ids: dict[str, str | None],
    ) -> list[dict[str, Any]]:
        artist_name = media_item.description or ""
        song_title = media_item.title
        album_title = media_item.parent.title if media_item.parent else None

        search_query = f"{artist_name} {album_title or song_title}".strip()
        logger.info(
            "Searching for music releases: artist=%s, album=%s, query=%s",
            artist_name,
            album_title,
            search_query,
        )
        releases_data = await indexer_service.search_music_releases(
            query=search_query,
            artist=artist_name or None,
            album=album_title,
        )

        if ids["spotify"]:
            try:
                spotify_releases = await indexer_service.search_music(
                    spotify_id=ids["spotify"],
                    query=search_query if not ids["spotify"] else None,
                )
                releases_data.extend(spotify_releases)
            except Exception as e:
                logger.debug("Spotify music search failed: %s", e)

        return releases_data

    async def _search_book_releases(
        self,
        media_item: MediaItem,
        indexer_service: IndexerService,
        ids: dict[str, str | None],
    ) -> list[dict[str, Any]]:
        """Search for book/audiobook releases via indexers.

        Authors live as the *parent* media item (media_type=AUTHORS), not on
        the book itself. Earlier code reused ``description`` as a stand-in,
        which produced absurd queries like ``"<200-word synopsis> <title>"``
        and never returned results. Pull the author from the parent instead
        and fall back to a title-only search if the parent isn't available.
        """
        title = media_item.title or ""
        author = media_item.parent.title if media_item.parent else ""

        search_query = f"{author} {title}".strip() if author else title
        logger.info(
            "Searching for book releases: author=%s, title=%s, query=%s",
            author, title, search_query,
        )
        return await indexer_service.search_books(
            query=search_query,
            author=author or None,
            title=title,
        )

    async def _search_game_releases(
        self,
        media_item: MediaItem,
        indexer_service: IndexerService,
        ids: dict[str, str | None],
    ) -> list[dict[str, Any]]:
        """Search for game releases via indexers."""
        search_query = media_item.title

        logger.info(
            "Searching for game releases: %s (igdb=%s)",
            search_query, ids.get("igdb"),
        )
        return await indexer_service.search_games(
            query=search_query,
        )

    async def _game_platform_slugs(self, media_item: MediaItem) -> set[str]:
        """Canonical platform slugs of a game (from its IGDB platforms).

        Empty set means "unknown" — the matcher then falls back to title-only
        matching rather than rejecting everything.
        """
        from streamarr.models.platform import Platform
        from streamarr.services.game_platforms import normalize_platforms

        try:
            result = await self.db.execute(
                select(Platform.name)
                .select_from(MediaItem)
                .join(MediaItem.platforms)
                .where(MediaItem.guid == media_item.guid)
            )
            names = list(result.scalars().all())
        except Exception as exc:  # noqa: BLE001 — never break search on this
            logger.warning(
                "Could not load platforms for game %s: %s", media_item.guid, exc
            )
            return set()
        return normalize_platforms(names)

    async def _match_releases(
        self,
        media_item: MediaItem,
        releases_data: list[dict[str, Any]],
        ids: dict[str, str | None],
        show_context: dict[str, Any],
    ) -> list[tuple[dict[str, Any], Any]]:
        """Apply release matching filter based on media type."""
        logger.info("Found %s raw releases, filtering for matches...", len(releases_data))

        show = show_context.get("show")
        date = media_item.release_date or show_context.get("parent_date") or getattr(show, "release_date", None)
        year = date.year if date else None
        if media_item.media_type == MediaType.SONGS:
            return self._match_music_releases(media_item, releases_data, year)

        options: dict[str, Any] = {}
        title = media_item.title
        if media_item.media_type == MediaType.GAMES:
            options.update(is_game=True, game_platforms=await self._game_platform_slugs(media_item))
        elif media_item.media_type == MediaType.BOOKS:
            options.update(is_book=True, author=media_item.parent.title if media_item.parent else None)
        elif is_show_tree(media_item.media_type):
            title = show_context["show_title"] or title
            options.update(season=show_context["season_number"], episode=show_context["episode_number"])
            options["title_for_match"] = self._episode_title_mapper(media_item, show_context)

        return ReleaseMatcher.filter_matching_releases(
            releases=releases_data,
            media_title=title,
            media_year=year,
            external_ids={key: ids[key] for key in ("imdb", "tvdb") if ids.get(key)},
            media_release_date=date.isoformat() if date else None,
            **options,
        )

    @staticmethod
    def _episode_title_mapper(media_item, context):
        from streamarr.services.video_import import numbered

        options = load_extra_data(context.get("show")).get("monitoring")
        season, episode = context["season_number"], context["episode_number"]
        if not isinstance(options, dict) or not options or season is None or episode is None:
            return None

        def normalize(title):
            if episode not in numbered(title, season, [media_item], options):
                return title
            return re.sub(
                r"(?i)S[0-9]+E[0-9]+|(?:19|20)\d\d[. _-]\d\d[. _-]\d\d|(?<= - )\d{1,4}(?=[ ._\[]|$)",
                f"S{season:02d}E{episode:02d}",
                title,
                count=1,
            )

        return normalize

    def _match_music_releases(
        self,
        media_item: MediaItem,
        releases_data: list[dict[str, Any]],
        media_year: int | None,
    ) -> list[tuple[dict[str, Any], Any]]:
        """Match music releases: Newznab via matcher, Spotify as exact."""
        artist_name = media_item.description or ""
        song_title = media_item.title
        album_title = None  # Already resolved at search time, not needed for match

        newznab_releases = [r for r in releases_data if r.get("source") != "spotify"]
        spotify_releases = [r for r in releases_data if r.get("source") == "spotify"]

        matching_releases = ReleaseMatcher.filter_matching_releases(
            releases=newznab_releases,
            media_title=media_item.title,
            media_year=media_year,
            artist=artist_name or None,
            album_title=album_title,
            song_title=song_title,
            min_score=0.0,
        )

        matching_releases.extend([
            (r, SimpleNamespace(match_type="spotify_exact", score=1.0))
            for r in spotify_releases
        ])

        return matching_releases

    async def _persist_releases(
        self,
        media_item: MediaItem,
        matching_releases: list[tuple[dict[str, Any], Any]],
    ) -> int:
        """Deduplicate and persist releases and their links to the database."""
        release_count = 0
        seen_titles = {r.title for r in (media_item.releases or []) if r.title}

        library_plugin = self._library_plugin_for(media_item.media_type)

        for release_data, match_result in matching_releases:
            release_title = release_data.get("title")

            # Skip duplicates
            if release_title in seen_titles:
                continue
            seen_titles.add(release_title)

            # Build enriched metadata
            release_metadata = await self._enrich_metadata(
                release_title, match_result, release_data, library_plugin
            )

            # Parse publish_date
            parsed_publish_date = self._parse_publish_date(release_data.get("publish_date"))

            # Indexer clients annotate every result with "indexer_id" (already
            # str(indexer.guid)); there is no "indexer_guid" key. Coerce it to a
            # UUID for the FK column so per-indexer attribution isn't lost.
            indexer_id = release_data.get("indexer_id")
            indexer_guid: uuid.UUID | None = None
            if indexer_id:
                try:
                    indexer_guid = uuid.UUID(str(indexer_id))
                except (ValueError, TypeError):
                    indexer_guid = None

            # Create release
            release = MediaRelease(
                guid=uuid.uuid4(),
                media_item_guid=media_item.guid,
                indexer_guid=indexer_guid,
                title=release_title,
                size=release_data.get("size"),
                quality=release_data.get("quality"),
                score=0,
                publish_date=parsed_publish_date,
                release_metadata=release_metadata,
            )
            self.db.add(release)
            await self.db.flush()

            # Create release links
            self._create_release_links(release, release_data)

            release_count += 1

        await self.db.commit()
        return release_count

    @staticmethod
    def _library_plugin_for(media_type: MediaType):
        """The library plugin whose parser knows this media type's releases.

        Episodes and seasons use the shows plugin. Without a plugin no release
        metadata is extracted at all: the resolution fell back to "480p" and the
        quality profile rejected every episode release before any scoring ran.
        """
        if media_type == MediaType.MOVIES:
            return get_plugin_instance("MOVIES")
        if is_show_tree(media_type):
            return get_plugin_instance("SHOWS")
        if media_type == MediaType.GAMES:
            return get_plugin_instance("GAMES")
        return None

    async def _enrich_metadata(
        self,
        release_title: str | None,
        match_result: Any,
        release_data: dict[str, Any],
        library_plugin: Any,
    ) -> dict[str, Any]:
        """Build enriched metadata from library plugin, match info, and category hints."""
        release_metadata: dict[str, Any] = {}

        # Extract release metadata via library plugin
        if library_plugin and release_title:
            try:
                release_metadata = (
                    await library_plugin.extract_release_metadata(release_title)
                ) or {}
                logger.debug(
                    "Extracted metadata for %s: %s",
                    release_title,
                    release_metadata,
                )
            except Exception as e:
                logger.warning("Failed to extract metadata for %s: %s", release_title, e)

        # Add match info
        release_metadata["match_type"] = match_result.match_type
        release_metadata["match_score"] = match_result.score

        # Apply category-level language/resolution hints as fallbacks
        if release_title:
            self._apply_category_hints(release_title, release_data, release_metadata)

        return release_metadata

    def _apply_category_hints(
        self,
        release_title: str,
        release_data: dict[str, Any],
        release_metadata: dict[str, Any],
    ) -> None:
        """Apply category-level language and resolution hints when parser finds nothing."""
        from streamarr.parsers.release_parser import ReleaseParser

        lang_hints: list[str] = release_data.get("_category_lang_hints", [])
        if lang_hints and not ReleaseParser.LANGUAGE_PATTERN.search(release_title):
            release_metadata["languages"] = lang_hints
            release_metadata["languages_from_category"] = True
            logger.debug(
                "Applied category language hint %s to '%s'",
                lang_hints,
                release_title,
            )

        res_hints: list[str] = release_data.get("_category_res_hints", [])
        if res_hints and not release_metadata.get("resolution"):
            if len(res_hints) == 1:
                release_metadata["resolution"] = res_hints[0]
                release_metadata["quality"] = res_hints[0]
                release_metadata["resolution_from_category"] = True
                logger.debug(
                    "Applied category resolution hint %s to '%s'",
                    res_hints[0],
                    release_title,
                )

        # Final fallback: no resolution from parser or category -> assume SD
        if not release_metadata.get("resolution"):
            release_metadata["resolution"] = "480p"
            release_metadata["quality"] = "480p"
            release_metadata["resolution_assumed_sd"] = True

    @staticmethod
    def _parse_publish_date(raw_pub_date: Any) -> datetime | None:
        """Parse a publish_date value into a datetime."""
        if not raw_pub_date:
            return None
        if isinstance(raw_pub_date, str):
            try:
                from email.utils import parsedate_to_datetime

                return parsedate_to_datetime(raw_pub_date)
            except (ValueError, TypeError):
                try:
                    return datetime.fromisoformat(
                        raw_pub_date.replace("Z", "+00:00")
                    )
                except (ValueError, TypeError):
                    return None
        return raw_pub_date

    def _create_release_links(
        self, release: MediaRelease, release_data: dict[str, Any]
    ) -> None:
        """Create MediaReleaseLink objects for a release."""
        links_to_add: list[Any] = []

        if "links" in release_data:
            links_to_add = release_data["links"]
        elif "link" in release_data:
            default_link_type = "nzb"
            if release_data.get("source") == "spotify":
                default_link_type = "spotify"
            links_to_add = [{"link": release_data["link"], "link_type": default_link_type}]

        for link_data in links_to_add:
            if isinstance(link_data, dict):
                link_url = link_data.get("link")
                link_type = link_data.get("link_type", "nzb")
            else:
                link_url = link_data
                link_type = "nzb"

            if link_url:
                link = MediaReleaseLink(
                    guid=uuid.uuid4(),
                    media_release_guid=release.guid,
                    link=link_url,
                    link_type=link_type,
                )
                self.db.add(link)

    async def _publish_releases_updated(
        self, media_item: MediaItem, release_count: int, total_found: int
    ) -> None:
        """Publish WebSocket event for real-time UI updates."""
        try:
            from streamarr.services.redis_event import get_redis_event_service

            redis_service = get_redis_event_service()
            await redis_service.publish_media_item_updated(
                media_item_id=media_item.guid,
                update_type="releases_updated",
                data={
                    "releases_count": release_count,
                    "total_found": total_found,
                    "message": f"Found {release_count} new releases",
                },
            )
            logger.debug("Published releases_updated event for %s", media_item.guid)
        except Exception as e:
            logger.warning("Failed to publish WebSocket event: %s", e)
