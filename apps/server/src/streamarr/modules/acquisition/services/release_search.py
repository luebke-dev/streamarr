"""Release search service - orchestrates searching, matching, and persisting releases."""

import asyncio
import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from streamarr.modules.acquisition.services.release_matcher import ReleaseMatcher
from streamarr.modules.downloads.queries import youtube_unsearched
from streamarr.modules.indexers.services.indexer import IndexerService
from streamarr.modules.libraries.types import get_plugin_for_media_type
from streamarr.modules.libraries.types.quality import QualityKind, kind_for_media_type
from streamarr.modules.media.models.media import (
    DOWNLOAD_LINK_TYPES,
    MediaItem,
    MediaRelease,
    MediaReleaseLink,
    MediaType,
    is_download_link,
)
from streamarr.modules.media.services.media_hierarchy import (
    empty_hierarchy,
    hierarchy_labels,
    is_show_tree,
    show_parents,
)
from streamarr.shared.dates import publication_time
from streamarr.shared.extra_data import load_extra_data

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
        media_item = await self.load_media_item(media_item_guid)
        if not media_item:
            logger.warning("Media item %s not found", media_item_guid)
            return

        # Check if item already has releases with download links
        if (
            not force
            and self._has_releases_with_links(media_item)
            and not await self._needs_music_search(media_item)
        ):
            if media_item.media_type != MediaType.GAMES:
                return
            from streamarr.modules.gaming.services.game_releases import game_releases

            if await game_releases(self.db, media_item.guid):
                return

        found = await self.find_matches(media_item, force=force)
        if found is None:
            return
        matching_releases, total = found

        # Persist releases to database
        release_count = await self._persist_releases(
            media_item, matching_releases
        )

        from streamarr.modules.acquisition.services.events import record

        record(
            self.db,
            media_item.guid,
            "search",
            f"Search · {release_count}/{total}",
        )
        # Update last_searched_at
        media_item.last_searched_at = datetime.now(UTC)
        await self.db.commit()

        logger.info(
            "Successfully stored %s matching releases for media item %s (filtered from %s raw results)",
            release_count,
            media_item.title,
            total,
        )

        if release_count > 0:
            logger.info(
                "Found %s releases for %s — ready for on-demand download",
                release_count,
                media_item.title,
            )

        # Publish WebSocket event for real-time UI updates
        await self._publish_releases_updated(media_item, release_count, total)
        if matching_releases:
            from streamarr.modules.acquisition.services.availability_requests import (
                notify_matches,
            )

            await notify_matches(self.db, media_item.guid)

    async def find_matches(
        self, media_item: MediaItem, *, force: bool = False
    ) -> tuple[list[tuple[dict[str, Any], Any]], int] | None:
        """Query current indexers without storing hits, notifying users or queuing downloads."""
        # Validate media type is searchable
        if not self._is_searchable(media_item, force=force):
            return None

        # Extract external IDs
        external_ids_info = self._extract_external_ids(media_item)

        # Validate required external IDs
        if not self._validate_external_ids(media_item, external_ids_info):
            return None

        # Resolve show context for episodes
        show_context = await self._resolve_show_context(media_item, external_ids_info)

        # The provider task only uses loaded metadata. Keep all DB work on
        # this task's session, even while the two searches run concurrently.
        from streamarr.modules.downloads.services import youtube_music

        search_song = (
            media_item.media_type == MediaType.SONGS
            and await youtube_music.enabled(self.db)
        )
        indexer_service = IndexerService(self.db)
        indexers = self._search_indexers(
            media_item, indexer_service, external_ids_info, show_context
        )
        music = None
        if search_song:
            artist, album, _ = self._music_context(media_item)
            releases_data, music = await asyncio.gather(
                indexers, youtube_music.search_song(media_item, artist, album)
            )
        else:
            releases_data = await indexers

        if releases_data is None:
            return None

        # Build matching context and filter releases
        matching_releases = await self._match_releases(
            media_item, releases_data, external_ids_info, show_context
        )

        logger.info(
            "Filtered to %s matching releases (rejected %s)",
            len(matching_releases),
            len(releases_data) - len(matching_releases),
        )

        # Only the internal provider matcher may supply a YouTube transport.
        if music:
            matching_releases.append(music)
        return matching_releases, len(releases_data) + int(bool(music))

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #

    async def load_media_item(self, media_item_guid: str) -> MediaItem | None:
        # parent is eager-loaded so book search can read parent.title (author)
        # without triggering a lazy load mid-async-flow.
        result = await self.db.execute(
            select(MediaItem)
            .where(MediaItem.guid == uuid.UUID(str(media_item_guid)))
            .options(
                selectinload(MediaItem.external_ids),
                selectinload(MediaItem.releases).selectinload(MediaRelease.links),
                selectinload(MediaItem.parent).selectinload(MediaItem.parent),
            )
        )
        return result.scalar_one_or_none()

    async def _needs_music_search(self, item: MediaItem) -> bool:
        if item.media_type != MediaType.SONGS:
            return False
        from streamarr.modules.playback.queries import release_flags

        # Removing the service also removes its links from the usable set.
        return (
            await youtube_unsearched(self.db, item.guid)
            or not (await release_flags(self.db, item.guid))[1]
        )

    def _has_releases_with_links(self, media_item: MediaItem) -> bool:
        """Check if item already has releases WITH download links."""
        releases_with_links = [
            r for r in (media_item.releases or [])
            if not r.blacklisted_reason and any(
                is_download_link(link) and link.link and not link.blacklisted_reason
                for link in r.links or []
            )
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
            MediaType.ALBUMS: self._search_music_releases,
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
        return True

    async def _resolve_show_context(
        self, media_item: MediaItem, ids: dict[str, str | None]
    ) -> dict[str, Any]:
        """Resolve the bounded show hierarchy, including legacy SHOWS-only rows."""
        parent, grandparent = await show_parents(self.db, media_item, with_external_ids=True)
        if parent is None:
            return {**empty_hierarchy(), "show": None}
        show = grandparent or parent
        context = hierarchy_labels(media_item, parent, grandparent)
        context.update(show=show, parent_date=parent.release_date)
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

    @staticmethod
    def _music_context(item: MediaItem) -> tuple[str, str | None, str | None]:
        song = item.media_type == MediaType.SONGS
        album = item.parent if song else item
        artist = getattr(album, "parent", None)
        tags = load_extra_data(item)
        album_title = getattr(album, "title", None) or tags.get("album")
        name = (
            getattr(artist, "title", None) or tags.get("album_artist")
            or tags.get("artist") or item.description or ""
        )
        return name, album_title, item.title if song else None

    async def _search_music_releases(
        self,
        media_item: MediaItem,
        indexer_service: IndexerService,
        ids: dict[str, str | None],
    ) -> list[dict[str, Any]]:
        artist, album, song = self._music_context(media_item)
        if not artist or artist == "Unknown Artist":
            return []

        def usable(hit):
            return bool(
                (hit.get("link") or hit.get("links"))
                and ReleaseMatcher.match_music_release(
                    hit.get("title") or "", artist, album, song
                ).is_match
                and not ReleaseMatcher.should_reject_release(hit, is_music=True)
            )

        return await indexer_service.search_music_releases(
            artist=artist, album=album, song=song, accept=usable,
        )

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
        if media_item.media_type in (MediaType.SONGS, MediaType.ALBUMS):
            return self._match_music_releases(media_item, releases_data, year)

        options: dict[str, Any] = {}
        title = media_item.title
        if media_item.media_type == MediaType.GAMES:
            from streamarr.modules.gaming.services.game_offerings import (
                offered_platforms,
            )

            # This cache belongs to the title. Never narrow another user's results
            # to a selected ROM or to the platform a scan happened to encounter.
            options.update(is_game=True, game_platforms=await offered_platforms(self.db))
        elif media_item.media_type == MediaType.BOOKS:
            options.update(is_book=True, author=media_item.parent.title if media_item.parent else None)
        elif media_item.media_type == MediaType.MOVIES and media_item.original_title:
            options["alternate_titles"] = [media_item.original_title]
        elif is_show_tree(media_item.media_type):
            title = show_context["show_title"] or title
            options.update(season=show_context["season_number"], episode=show_context["episode_number"])
            options["title_for_match"] = self._episode_title_mapper(media_item, show_context)

        return ReleaseMatcher.filter_matching_releases(
            releases=releases_data,
            media_title=title,
            media_year=year,
            external_ids={key: value for key, value in ids.items() if value},
            media_release_date=date.isoformat() if date else None,
            **options,
        )

    @staticmethod
    def _episode_title_mapper(media_item, context):
        from streamarr.modules.libraries.services.video_import import numbered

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
        artist, album, song = self._music_context(media_item)
        return ReleaseMatcher.filter_matching_releases(
            releases=releases_data,
            media_title=media_item.title,
            media_year=media_year,
            artist=artist,
            album_title=album,
            song_title=song,
        )

    async def _stored_offers(self, item_id: uuid.UUID, per_protocol: bool):
        # The ORM collection predates the indexer requests. Serialize only the
        # write phase, then use a fresh statement to see a competing commit.
        await self.db.scalar(
            select(MediaItem.guid)
            .where(MediaItem.guid == item_id)
            .with_for_update(key_share=True)
        )
        rows = await self.db.execute(
            select(MediaRelease.title, MediaReleaseLink.link_type, MediaReleaseLink.link)
            .join(MediaRelease.links)
            .where(
                MediaRelease.media_item_guid == item_id,
                MediaReleaseLink.link_type.in_(DOWNLOAD_LINK_TYPES),
            )
        )
        titles, sources = set(), set()
        for title, protocol, url in rows:
            if url.strip():
                titles.add((title, protocol if per_protocol else None))
                sources.add((url.strip(), protocol))
        return titles, sources

    async def _persist_releases(
        self,
        media_item: MediaItem,
        matching_releases: list[tuple[dict[str, Any], Any]],
    ) -> int:
        """Deduplicate and persist releases and their links to the database."""
        release_count = 0
        # An alternative protocol can be the only one with a configured client.
        per_protocol = media_item.media_type in (MediaType.SONGS, MediaType.ALBUMS, MediaType.GAMES)
        seen, sources = await self._stored_offers(media_item.guid, per_protocol)
        library_plugin = get_plugin_for_media_type(media_item.media_type)

        for release_data, match_result in matching_releases:
            release_title = release_data.get("title")

            key = (release_title, release_data.get("link_type", "nzb") if per_protocol else None)
            if key in seen:
                continue
            if media_item.media_type == MediaType.SONGS and match_result.match_type == "recording":
                links = [(match_result.details["youtube"]["hit"]["source_id"], "youtube")]
            else:
                links = list(dict.fromkeys(self.release_links(release_data)))
            fresh = [link for link in links if link not in sources]
            if not fresh:
                continue
            seen.add(key)
            sources.update(fresh)

            # Build enriched metadata
            release_metadata = await self._enrich_metadata(
                release_title, match_result, release_data, library_plugin,
                video=kind_for_media_type(media_item.media_type) == QualityKind.VIDEO,
            )

            if (
                media_item.media_type == MediaType.SONGS
                and match_result.match_type == "recording"
            ):
                info = match_result.details["youtube"]
                release_metadata.update(
                    format="aac",
                    bitrate=info["inspection"]["metadata"]["audio_kbps"],
                    youtube=info,
                )

            if media_item.media_type == MediaType.GAMES:
                slug = match_result.details.get("release_platform") or release_data.get("_game_platform_hint")
                if slug:
                    release_metadata["game_platform"] = slug

            # Parse publish_date
            parsed_publish_date = publication_time(release_data)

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
                links=[
                    MediaReleaseLink(guid=uuid.uuid4(), link=url, link_type=kind)
                    for url, kind in fresh
                ],
            )
            self.db.add(release)
            release_count += 1

        await self.db.commit()
        return release_count

    async def _enrich_metadata(
        self,
        release_title: str | None,
        match_result: Any,
        release_data: dict[str, Any],
        library_plugin: Any,
        *,
        video: bool = True,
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
        if release_title and video:
            self._apply_category_hints(release_title, release_data, release_metadata)

        return release_metadata

    def _apply_category_hints(
        self,
        release_title: str,
        release_data: dict[str, Any],
        release_metadata: dict[str, Any],
    ) -> None:
        """Apply category-level language and resolution hints when parser finds nothing."""
        from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser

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
    def release_links(release_data: dict[str, Any]):
        """Read the same transport and URL for persistence and availability checks."""
        links_to_add: list[Any] = []

        if "links" in release_data:
            links_to_add = release_data["links"]
        elif "link" in release_data:
            links_to_add = [{
                "link": release_data["link"], "link_type": release_data.get("link_type", "nzb")
            }]

        for link_data in links_to_add:
            if isinstance(link_data, dict):
                link_url = link_data.get("link")
                link_type = link_data.get("link_type", "nzb")
            else:
                link_url = link_data
                link_type = "nzb"

            if isinstance(link_url, str) and link_url.strip() and link_type != "youtube":
                yield link_url.strip(), link_type

    async def _publish_releases_updated(
        self, media_item: MediaItem, release_count: int, total_found: int
    ) -> None:
        """Publish WebSocket event for real-time UI updates."""
        try:
            from streamarr.infrastructure.messaging.redis_event import (
                get_redis_event_service,
            )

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
