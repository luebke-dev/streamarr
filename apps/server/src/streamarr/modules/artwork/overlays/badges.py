"""Viewer-specific poster details. Never bake playback history into shared artwork."""

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy import case, func, select, union_all
from sqlalchemy.orm import aliased, joinedload, load_only

from streamarr.modules.acquisition.parsers.release_parser import ReleaseParser
from streamarr.modules.acquisition.services.policy import policy
from streamarr.modules.acquisition.services.release_selection import ReleaseSelector
from streamarr.modules.artwork.models.overlay import OverlayMediaScope as Scope
from streamarr.modules.artwork.models.overlay import OverlayTemplate
from streamarr.modules.artwork.overlays.context import series_resolution
from streamarr.modules.artwork.overlays.scopes import overlay_scope
from streamarr.modules.artwork.schemas.overlay import LivePreviewSettings
from streamarr.modules.gaming.services.container_profiles import configured_game_start
from streamarr.modules.libraries.services.catalog_availability import download_sources
from streamarr.modules.libraries.types.book_formats import ALL_EXTENSIONS
from streamarr.modules.libraries.types.categories import category_for
from streamarr.modules.media.models.media import (
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.media.services.media_access import (
    can_discover_media,
    lock_fields,
    visible_items,
)
from streamarr.modules.media.services.media_hierarchy import episode_clause
from streamarr.modules.music.services.tracks import AUDIO_EXTENSIONS
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.playback.services.decision import parse_probe_data
from streamarr.modules.settings.services.store import SettingsService
from streamarr.modules.transcoding.formats import (
    is_hdr_video,
    nominal_height,
    resolution_label,
)


def _members(roots, user, permissions):
    # A show may have direct episodes or episodes grouped into seasons.
    parent = aliased(MediaItem)
    direct = select(MediaItem.parent_guid, MediaItem.guid).where(
        MediaItem.parent_guid.in_(roots)
    )
    nested = (
        select(parent.parent_guid, MediaItem.guid)
        .join(parent, parent.guid == MediaItem.parent_guid)
        .where(parent.parent_guid.in_(roots))
    )
    return union_all(
        select(MediaItem.guid.label("root"), MediaItem.guid.label("member")).where(
            MediaItem.guid.in_(roots)
        ),
        visible_items(direct, user, permissions),
        visible_items(
            visible_items(nested, user, permissions), user, permissions, model=parent
        ),
    ).cte("poster_members")


def _offer_quality(item, release) -> tuple[int, bool]:
    if category_for(item.media_type) not in {"MOVIES", "SHOWS"}:
        return 0, False
    metadata = release.release_metadata or {}
    hdr = isinstance(metadata, dict) and (
        metadata.get("is_hdr") is True or metadata.get("is_dolby_vision") is True
    )
    return ReleaseParser.release_height(release) or 0, hdr or ReleaseParser.has_hdr(
        release.title
    )


@dataclass(frozen=True, slots=True)
class _Source:
    height: int
    episode: bool
    file_guid: UUID | None = None
    hdr: bool = False
    format: str | None = None


def _format(ext: str | None) -> str | None:
    if (
        isinstance(ext, str)
        and "." + ext.lower().lstrip(".") in ALL_EXTENSIONS | AUDIO_EXTENSIONS
    ):
        return ext.upper().lstrip(".")
    return None


async def _add_downloads(db, user, members, sources, missing):
    if not missing:
        return
    transports, enabled = await download_sources(db)
    if not enabled:
        return
    kinds = [kind for kind in MediaType if category_for(kind) in enabled]
    query = (
        select(members.c.root, MediaItem, episode_clause())
        .join(MediaItem, MediaItem.guid == members.c.member)
        .where(
            members.c.root.in_(missing),
            MediaItem.media_type.in_(kinds),
            MediaItem.releases.any(),
            ~MediaItem.files.any(func.trim(MediaFile.file_path) != ""),
        )
    )
    fields = [MediaItem.media_type, MediaItem.monitored, MediaItem.monitored_source]
    assignments = (await policy(db)).assignments
    if assignments:
        # Assignment rules inspect the series, even for an individual episode.
        source = (
            MediaItem.parent_guid,
            MediaItem.media_type,
            MediaItem.title,
            MediaItem.original_title,
            MediaItem.extra_data,
        )
        fields.extend(source)
        query = query.options(
            joinedload(MediaItem.parent)
            .load_only(*source)
            .joinedload(MediaItem.parent)
            .load_only(*source)
        )
    pairs = (await db.execute(query.options(load_only(*fields)))).all()
    choices = await ReleaseSelector(db).preferred_offers(
        {item.guid: item for _, item, _ in pairs},
        str(user.guid),
        transports,
        assignments=assignments,
    )
    for root, item, episode in pairs:
        if release := choices.get(item.guid):
            height, hdr = _offer_quality(item, release)
            metadata = release.release_metadata or {}
            fmt = metadata.get("format") if isinstance(metadata, dict) else None
            sources[root].append(
                _Source(
                    height, episode and item.guid != root, hdr=hdr, format=_format(fmt)
                )
            )


async def _local_files(db, members, sources):
    # One best file per episode and one per ordinary title. Defer large probes
    # until we know the representative file for each poster.
    episode = episode_clause() & (members.c.member != members.c.root)
    files = (
        select(
            members.c.root,
            episode.label("episode"),
            MediaFile.guid,
            MediaFile.height,
            MediaFile.width,
            case(
                (
                    MediaItem.media_type.in_(
                        (MediaType.SONGS, MediaType.BOOKS, MediaType.AUDIOBOOK_CHAPTERS)
                    ),
                    MediaFile.file_path,
                )
            ).label("path"),
            func.row_number()
            .over(
                partition_by=(members.c.root, case((episode, members.c.member))),
                order_by=(MediaFile.height.desc().nulls_last(), MediaFile.guid),
            )
            .label("rank"),
        )
        .join(MediaItem, MediaItem.guid == members.c.member)
        .join(MediaFile, MediaFile.media_item_guid == members.c.member)
        .where(func.trim(MediaFile.file_path) != "")
        .subquery()
    )
    for row in await db.execute(select(files).where(files.c.rank == 1)):
        sources[row.root].append(
            _Source(
                nominal_height(row.height, row.width),
                row.episode,
                row.guid,
                format=_format(Path(row.path).suffix) if row.path else None,
            )
        )


def _hdr(raw):
    probe = parse_probe_data(raw)
    try:
        return is_hdr_video(probe) or str((probe or {}).get("hdr_format")).upper() in {
            "HDR10",
            "HDR10+",
            "HLG",
            "DV",
            "DOLBY VISION",
        }
    except (AttributeError, TypeError, KeyError, IndexError):
        return False


def _choose(sources):
    # A season pack is a fallback, never an extra vote alongside its episodes.
    episodes = [item for item in sources if item.episode]
    label, counts = series_resolution(item.height for item in episodes)
    candidates = (
        [s for s in episodes if resolution_label(s.height) == label]
        if label
        else sources
    )
    return max(candidates, key=lambda s: (s.height, bool(s.file_guid), s.hdr)), counts


async def _apply_sources(db, items, enabled, sources, result):
    probes = defaultdict(list)
    for guid, item in items.items():
        fields = enabled[item.scope]
        badge = result[guid]
        choices = sources[guid]
        if "availability" in fields:
            badge["local"] = item.launchable or any(s.file_guid for s in choices)
            if any(not s.file_guid for s in choices):
                badge["downloadable"] = True
        if not choices:
            continue
        selected, counts = _choose(choices)
        if "format" in fields and selected.format:
            badge["format"] = selected.format
        if "resolution" in fields:
            badge["resolution"] = resolution_label(selected.height)
            if counts:
                badge["resolution_counts"] = counts
        if "hdr" in fields:
            if selected.file_guid:
                probes[selected.file_guid].append(guid)
            else:
                badge["hdr"] = selected.hdr
    if probes:
        for key, probe in await db.execute(
            select(MediaFile.guid, MediaFile.probe_data).where(
                MediaFile.guid.in_(probes)
            )
        ):
            hdr = _hdr(probe)
            for root in probes[key]:
                result[root]["hdr"] = hdr


@dataclass(frozen=True, slots=True)
class _Poster:
    scope: Scope
    launchable: bool


async def _poster_items(db, user, permissions, guids, enabled, result):
    rows = (
        await db.execute(
            select(
                MediaItem.guid,
                MediaItem.media_type,
                MediaItem.content_rating,
                MediaItem.min_age,
                MediaItem.inherited_min_age,
                case(
                    (
                        MediaItem.media_type.in_((MediaType.GAMES, MediaType.BOOKS)),
                        MediaItem.extra_data,
                    )
                ).label("extra_data"),
            ).where(MediaItem.guid.in_(guids))
        )
    ).all()
    visible = [row for row in rows if can_discover_media(user, permissions, row)]
    books = [row.guid for row in visible if row.media_type == MediaType.BOOKS]
    book_files = defaultdict(list)
    if books:
        for guid, path in await db.execute(
            select(MediaFile.media_item_guid, MediaFile.file_path).where(
                MediaFile.media_item_guid.in_(books)
            )
        ):
            book_files[guid].append(path)
    items = {}
    for item in visible:
        scope = overlay_scope(
            item.media_type, paths=book_files[item.guid], metadata=item.extra_data
        )
        if scope is None:
            continue
        fields = enabled[scope]
        result[item.guid] = (
            {"content_rating": item.content_rating, "min_age": item.min_age}
            if "age" in fields
            else {"hide_age": True}
        )
        result[item.guid].update(lock_fields(user, permissions, item))
        if scope == Scope.GAME:
            for badge in ("play_time", "parking"):
                if badge in fields:
                    result[item.guid][f"show_{badge}"] = True
        items[item.guid] = _Poster(
            scope, scope == Scope.GAME and configured_game_start(item)
        )
    return items


async def _part_counts(db, members, items, result):
    # Native clients compare these totals with their own files. Count accessible
    # tracks and episodes once, including those without a file or known quality.
    roots = [
        guid
        for guid, item in items.items()
        if item.scope in (Scope.SHOW, Scope.MUSIC) and "local" in result[guid]
    ]
    if not roots:
        return
    query = (
        select(members.c.root, func.count(members.c.member.distinct()))
        .join(MediaItem, MediaItem.guid == members.c.member)
        .where(
            members.c.root.in_(roots),
            members.c.member != members.c.root,
            episode_clause() | (MediaItem.media_type == MediaType.SONGS),
        )
        .group_by(members.c.root)
    )
    for root, count in await db.execute(query):
        result[root]["part_count"] = count


class BadgeSelection(defaultdict[Scope, set[str]]):
    """Load preview options with the badge switches in a single query."""

    def __init__(self) -> None:
        super().__init__(set)
        self.previews: dict[Scope, LivePreviewSettings] = {}


async def enabled_badges(db, *, continue_card: bool) -> BadgeSelection:
    enabled = BadgeSelection()
    if await SettingsService(db).get("overlays.enabled", True):
        for scope, field, preview in await db.execute(
            select(
                OverlayTemplate.media_scope,
                OverlayTemplate.badge,
                OverlayTemplate.preview,
            ).where(
                OverlayTemplate.badge.is_not(None),
                OverlayTemplate.enabled.is_(True),
                OverlayTemplate.continue_card.is_(continue_card),
            )
        ):
            enabled[scope].add(field)
            if field == "live_preview":
                enabled.previews[scope] = LivePreviewSettings.model_validate(
                    preview or {}
                )
    return enabled


async def _hero_scenes(db, user, permissions, guids, parent_guid, enabled, via_link):
    """Match current playback to this detail page without querying files or releases."""
    root = await db.scalar(
        visible_items(
            select(MediaItem.media_type).where(MediaItem.guid == parent_guid),
            user,
            permissions,
        )
    )
    scope = overlay_scope(root) if root else None
    if scope not in {Scope.MOVIE, Scope.SHOW}:
        return {}
    policy = enabled.previews.get(scope)
    if not policy or policy.mode("hero", link=via_link) == "off":
        return {}
    matches = MediaItem.guid == parent_guid
    if scope == Scope.SHOW:
        season = aliased(MediaItem)
        seasons = visible_items(
            select(season.guid).where(season.parent_guid == parent_guid),
            user,
            permissions,
            model=season,
        )
        matches = (
            matches
            | (MediaItem.parent_guid == parent_guid)
            | MediaItem.parent_guid.in_(seasons)
        )
    media_type = MediaType.EPISODES if scope == Scope.SHOW else MediaType.MOVIES
    query = select(MediaItem.guid).where(
        MediaItem.guid.in_(guids), MediaItem.media_type == media_type, matches
    )
    items = await db.scalars(visible_items(query, user, permissions))
    return {guid: {"scene_preview": policy.scenes(link=via_link)} for guid in items}


async def poster_badges(
    db,
    user,
    permissions,
    guids,
    *,
    include_parts: bool = False,
    continue_card: bool = False,
    via_link: bool = False,
    preview_for: UUID | None = None,
):
    enabled = await enabled_badges(
        db, continue_card=continue_card or preview_for is not None
    )
    if preview_for is not None:
        return await _hero_scenes(
            db, user, permissions, guids, preview_for, enabled, via_link
        )
    result: dict[UUID, dict[str, object]] = {}
    items = await _poster_items(db, user, permissions, guids, enabled, result)
    if not items:
        return {}
    members = _members(list(items), user, permissions)
    need_sources = [
        guid
        for guid, item in items.items()
        if not item.launchable
        and enabled[item.scope] & {"availability", "resolution", "hdr", "format"}
    ]
    sources: dict[UUID, list[_Source]] = defaultdict(list)
    if need_sources:
        await _local_files(db, members, sources)
        missing = [
            guid
            for guid in need_sources
            if not sources[guid] or items[guid].scope == Scope.SHOW
        ]
        await _add_downloads(db, user, members, sources, missing)
    await _apply_sources(db, items, enabled, sources, result)
    if include_parts:
        await _part_counts(db, members, items, result)
    if continue_card:
        # Continue already has the exact episode/song position and live heartbeats.
        # Reading the latest history of its parent here can show a different track.
        for guid, item in items.items():
            fields = enabled[item.scope]
            preview = enabled.previews.get(item.scope)
            result[guid].update(
                show_year="year" in fields,
                show_progress="progress" in fields,
                live_preview=bool(
                    preview and preview.mode("card", link=via_link) != "off"
                ),
            )
            if preview and item.scope in (Scope.MOVIE, Scope.SHOW):
                result[guid]["scene_preview"] = preview.scenes(link=via_link)
        return result
    progress = [
        guid for guid, item in items.items() if "progress" in enabled[item.scope]
    ]
    if not progress:
        return result
    history = (
        select(
            members.c.root,
            ViewingHistory.progress_percentage,
            ViewingHistory.is_completed,
            func.row_number()
            .over(
                partition_by=members.c.root,
                order_by=(ViewingHistory.last_watched_at.desc(), ViewingHistory.guid),
            )
            .label("rank"),
        )
        .join(ViewingHistory, ViewingHistory.media_item_guid == members.c.member)
        .where(members.c.root.in_(progress), ViewingHistory.is_current.is_(True))
        .where(ViewingHistory.user_guid == user.guid)
        .subquery()
    )
    for row in await db.execute(select(history).where(history.c.rank == 1)):
        if not row.is_completed and 0 < row.progress_percentage < 100:
            result[row.root]["progress"] = row.progress_percentage
    return result
