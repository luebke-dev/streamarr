"""Recommendation service.

Produces per-user personalised content rows as **System Lists** keyed by
`update_source` values like `rec:for_you:movies`, `rec:top_picks:shows`,
`rec:because:<anchor>:movies`, `rec:friends_watching:movies`. Read consumers
use the existing `/api/lists` endpoints — nothing new to query.

Pipeline per (user, media_type):
    1. Build/refresh UserProfileVector (genre / cast / language / friends).
    2. Retrieve ~200 candidates from TMDB similar/recommendations + SQL
       content-based + friend activity + trending fallback.
    3. Score and rank via weighted feature sum.
    4. Bulk-replace into the user's system list.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import redis.asyncio as redis
from redis.exceptions import RedisError
from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.integrations.tmdb.provider import TMDB as TmdbClient
from streamarr.modules.collections.models.list import (
    List,
    ListItem,
    ListItemType,
    ListType,
)
from streamarr.modules.collections.services.list import ListService
from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaItem,
    media_genre_table,
)
from streamarr.modules.media.models.person import MediaCast
from streamarr.modules.playback.models.viewing_history import ViewingHistory
from streamarr.modules.recommendations.models.recommendation import UserProfileVector
from streamarr.modules.users.models.friendship import Friendship, FriendshipStatus
from streamarr.modules.users.models.user import User
from streamarr.shared.extra_data import load_extra_data

logger = logging.getLogger(__name__)

# Ranker weights — tunable via settings.recommendations.* at runtime.
DEFAULT_WEIGHTS = {
    "genre_affinity": 0.30,
    "content_similarity": 0.18,
    "external_rank": 0.12,
    "friend_signal": 0.12,
    "popularity_decay": 0.08,
    "cast_overlap": 0.07,
    "language_match": 0.05,
    "quality_match": 0.05,
    "recency_bonus": 0.03,
}

SIMILAR_CACHE_TTL = 7 * 24 * 3600  # 7 days
ONDEMAND_REBUILD_DEBOUNCE = 5 * 60  # 5 min

# Map streamarr MediaType → (tmdb_segment, list_item_type)
MEDIA_TYPE_MAP = {
    "MOVIES": ("movie", ListItemType.MOVIE),
    "SHOWS": ("tv", ListItemType.SHOW),
}


@dataclass
class _Candidate:
    """Scored candidate."""

    guid: uuid.UUID
    score: float
    anchor_guid: uuid.UUID | None = None


def _u(value: str | uuid.UUID) -> uuid.UUID:
    return uuid.UUID(value) if isinstance(value, str) else value


def _features(item: MediaItem) -> tuple[set, set[str]]:
    return {g.id for g in item.genres or []}, {
        str(c.person_guid) for c in item.cast or []
    }


def _jaccard(left: set, right: set) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def _age_days(timestamp: datetime, now: datetime) -> int:
    # SQLite may return naive timestamps for UTC columns.
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=UTC)
    return max(0, (now - timestamp).days)


def _time_signals(item: MediaItem, now: datetime) -> tuple[float, float]:
    popularity = 0.0
    if item.release_date:
        popularity = math.exp(-_age_days(item.release_date, now) / 365.25 / 6.0)
    recency = 0.0
    if item.created_at:
        recency = max(0.0, 1.0 - _age_days(item.created_at, now) / 30.0)
    return popularity, recency


class RecommendationService:
    """Per-user recommendation builder. Writes to SYSTEM lists."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self._redis: redis.Redis | None = None
        self._list_service = ListService(db)
        self._tmdb: TmdbClient | None = None

    async def set_excluded(
        self, owner: uuid.UUID, item: MediaItem, hidden: bool
    ) -> None:
        from streamarr.infrastructure.cache.control import clear_rendered_layout_cache

        await self._list_service.set_recommendation_hidden(owner, item, hidden)
        await clear_rendered_layout_cache("recommendation_changed")

    # ------------------------------------------------------------------
    # Redis + external caching
    # ------------------------------------------------------------------
    async def _get_redis(self) -> redis.Redis:
        return self._redis if self._redis is not None else await get_redis()

    async def close(self) -> None:
        if self._tmdb is not None:
            await self._tmdb.close()
            self._tmdb = None
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None

    async def _get_tmdb(self) -> TmdbClient:
        if self._tmdb is None:
            from streamarr.modules.settings.services.store import get_tmdb_api_key

            api_key = await get_tmdb_api_key(self.db)
            self._tmdb = TmdbClient(api_key=api_key)
        return self._tmdb

    async def _similar_cached(
        self, source: str, fetch: Callable[[], Awaitable[list[str]]]
    ) -> list[str]:
        """Only provider IDs are shared. Access and availability are checked on each read."""
        key = f"recs:external_similar:{source}"
        try:
            rds = await self._get_redis()
            cached = await rds.get(key)
            if cached:
                ids = json.loads(cached)
                if isinstance(ids, list) and all(isinstance(i, str) for i in ids):
                    return ids
        except (RedisError, ValueError):
            logger.debug("Similarity cache unavailable for %s", source)

        try:
            ids = await fetch()
        except Exception as exc:
            logger.warning(
                "Similar titles unavailable for %s (%s)", source, type(exc).__name__
            )
            return []
        try:
            await (await self._get_redis()).setex(
                key, SIMILAR_CACHE_TTL, json.dumps(ids)
            )
        except RedisError:
            logger.debug("Could not cache similar titles for %s", source)
        return ids

    async def tmdb_similar_cached(
        self, tmdb_id: str, media_type_segment: str
    ) -> list[str]:
        """Fetch & cache TMDB similar + recommendations merged (max 40 ids)."""

        async def fetch() -> list[str]:
            tmdb = await self._get_tmdb()
            ids: list[str] = []
            if media_type_segment == "movie":
                sim = await tmdb.get_movie_similar(tmdb_id) or {}
                rec = await tmdb.get_movie_recommendations(tmdb_id) or {}
            else:
                sim = await tmdb.get_show_similar(tmdb_id) or {}
                rec = await tmdb.get_show_recommendations(tmdb_id) or {}
            for page in (sim, rec):
                for r in (page.get("results") or [])[:20]:
                    if r.get("id") and str(r["id"]) not in ids:
                        ids.append(str(r["id"]))
            return ids

        return await self._similar_cached(f"tmdb:{media_type_segment}:{tmdb_id}", fetch)

    async def igdb_similar_cached(self, igdb_id: str) -> list[str]:
        from streamarr.modules.metadata.jobs.game_identification import configured_igdb

        if not igdb_id.isdecimal():
            return []

        async def fetch() -> list[str]:
            provider = await configured_igdb(self.db)
            if provider is None:
                raise ValueError("IGDB is not configured")
            try:
                async with asyncio.timeout(3):
                    return await provider.get_similar_game_ids(int(igdb_id))
            finally:
                await provider.close()

        return await self._similar_cached(f"igdb:game:{igdb_id}", fetch)

    # ------------------------------------------------------------------
    # Profile building
    # ------------------------------------------------------------------
    async def build_user_profile(
        self, user_guid: str | uuid.UUID, media_type: str
    ) -> UserProfileVector:
        """Rebuild UserProfileVector for one (user, media_type) pair."""
        user_uuid = _u(user_guid)
        mt = media_type.upper()

        # Genre histogram from viewing history and favorites.
        # Episodes resolve to parent show before genre lookup (episodes have no genres).
        excluded = set(
            await self.db.scalars(self._list_service.excluded_media(user_uuid))
        )

        genre_counts: dict[int, float] = defaultdict(float)
        language_counts: dict[str, float] = defaultdict(float)
        now = datetime.now(UTC)

        def _weight_for(when: datetime | None, base: float) -> float:
            if when is None:
                return base
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            age_days = max(0.0, (now - when).total_seconds() / 86400.0)
            decay = math.exp(-age_days / 180.0)
            return base * decay

        # Count each series once, even when a whole season was watched in one day.
        history = self._title_signals(user_uuid, mt).subquery()
        favorites = self._title_signals(user_uuid, mt, favorites=True).subquery()
        for source, base in ((history, 1.0), (favorites, 1.05)):
            recent = (
                select(source.c.guid, source.c.latest)
                .where(source.c.guid.not_in(excluded))
                .order_by(source.c.latest.desc(), source.c.guid)
            )
            if source is history:
                recent = recent.limit(200)
            recent = recent.subquery()
            rows = await self.db.execute(
                select(media_genre_table.c.genre_id, recent.c.latest).join(
                    recent, recent.c.guid == media_genre_table.c.media_item_guid
                )
            )
            for genre_id, latest in rows:
                genre_counts[genre_id] += _weight_for(latest, base)

        top_media_q = (
            select(MediaCast.person_guid, func.count().label("c"))
            .join(history, history.c.guid == MediaCast.media_item_guid)
            .where(
                history.c.guid.not_in(excluded),
                or_(MediaCast.cast_order.is_(None), MediaCast.cast_order < 10),
            )
            .group_by(MediaCast.person_guid)
            .order_by(func.count().desc())
            .limit(30)
        )
        top_cast_rows = await self.db.execute(top_media_q)
        top_cast_guids = [
            {"guid": str(pg), "weight": float(c)} for pg, c in top_cast_rows.all() if pg
        ]

        # Audio language preferences from user record
        u_res = await self.db.execute(select(User).where(User.guid == user_uuid))
        u = u_res.scalar_one_or_none()
        if u and u.audio_languages:
            for i, lang in enumerate(u.audio_languages):
                language_counts[lang] = 1.0 / (i + 1)

        # Accepted-friend guids for fast retrieval join
        friend_rows = await self.db.execute(
            select(
                case(
                    (Friendship.requester_id == user_uuid, Friendship.addressee_id),
                    else_=Friendship.requester_id,
                ).label("friend_guid")
            ).where(
                Friendship.status == FriendshipStatus.accepted,
                or_(
                    Friendship.requester_id == user_uuid,
                    Friendship.addressee_id == user_uuid,
                ),
            )
        )
        friend_guids = [str(r[0]) for r in friend_rows.all()]

        # Normalise genre counts to weights summing ~1
        total = sum(genre_counts.values())
        genre_weights = (
            {str(gid): round(v / total, 4) for gid, v in genre_counts.items()}
            if total > 0
            else {}
        )

        upv_res = await self.db.execute(
            select(UserProfileVector).where(
                UserProfileVector.user_guid == user_uuid,
                UserProfileVector.media_type == mt,
            )
        )
        upv = upv_res.scalar_one_or_none()
        if upv is None:
            upv = UserProfileVector(
                user_guid=user_uuid,
                media_type=mt,
                genre_weights=genre_weights,
                top_cast_guids=top_cast_guids,
                language_weights=dict(language_counts),
                friend_guids=friend_guids,
                updated_at=datetime.now(UTC),
            )
            self.db.add(upv)
        else:
            upv.genre_weights = genre_weights
            upv.top_cast_guids = top_cast_guids
            upv.language_weights = dict(language_counts)
            upv.friend_guids = friend_guids
            upv.updated_at = datetime.now(UTC)

        await self.db.commit()
        return upv

    # ------------------------------------------------------------------
    # Retrieval
    # ------------------------------------------------------------------
    def _title_signals(self, owner: uuid.UUID, mt: str, *, favorites: bool = False):
        """One timestamp per title, including episodes under seasons or directly under shows."""
        if favorites:
            source = (
                select(
                    ListItem.item_guid.label("item"), ListItem.created_at.label("at")
                )
                .join(List, List.guid == ListItem.list_guid)
                .where(
                    List.owner_guid == owner,
                    List.deleted_at.is_(None),
                    List.list_type == ListType.FAVORITES,
                )
            )
        else:
            source = select(
                ViewingHistory.media_item_guid.label("item"),
                ViewingHistory.last_watched_at.label("at"),
            ).where(
                ViewingHistory.user_guid == owner,
                or_(
                    ViewingHistory.is_completed.is_(True),
                    ViewingHistory.progress_seconds > 0,
                    ViewingHistory.progress_percentage > 0,
                ),
            )
        signals = source.subquery()
        query = select(func.max(signals.c.at).label("latest")).select_from(signals)
        if mt == "SHOWS":
            child, parent = aliased(MediaItem), aliased(MediaItem)
            query = (
                query.join(child, child.guid == signals.c.item)
                .outerjoin(parent, parent.guid == child.parent_guid)
                .join(
                    MediaItem,
                    MediaItem.guid
                    == func.coalesce(parent.parent_guid, child.parent_guid, child.guid),
                )
            )
        else:
            query = query.join(MediaItem, MediaItem.guid == signals.c.item)
        return (
            query.add_columns(MediaItem.guid.label("guid"))
            .where(MediaItem.media_type == mt)
            .group_by(MediaItem.guid)
        )

    async def _watched_guids(self, user_uuid: uuid.UUID, mt: str) -> set[uuid.UUID]:
        history = self._title_signals(user_uuid, mt).subquery()
        return set(await self.db.scalars(select(history.c.guid)))

    async def _recent_anchors(
        self,
        user_uuid: uuid.UUID,
        mt: str,
        limit: int = 5,
        *,
        include_favorites: bool = False,
    ) -> list[MediaItem]:
        # Keep "Because you watched" literal. Only "For you" can use unwatched favorites.
        signals = self._title_signals(user_uuid, mt)
        if include_favorites:
            signals = signals.union_all(
                self._title_signals(user_uuid, mt, favorites=True)
            )
        signals = signals.subquery()
        latest = (
            select(signals.c.guid, func.max(signals.c.latest).label("at"))
            .group_by(signals.c.guid)
            .subquery()
        )
        res = await self.db.execute(
            select(MediaItem)
            .join(latest, latest.c.guid == MediaItem.guid)
            .where(MediaItem.guid.not_in(self._list_service.excluded_media(user_uuid)))
            .order_by(latest.c.at.desc(), MediaItem.guid)
            .limit(limit)
            .options(
                selectinload(MediaItem.external_ids),
                selectinload(MediaItem.genres),
                selectinload(MediaItem.cast),
            )
        )
        return list(res.scalars().unique().all())

    async def _provider_id_of(self, item: MediaItem, provider: str) -> str | None:
        # external_ids may not be eager-loaded; look up explicitly.
        res = await self.db.execute(
            select(MediaExternalId.external_id).where(
                MediaExternalId.media_item_guid == item.guid,
                MediaExternalId.provider == provider,
            )
        )
        row = res.first()
        return row[0] if row else None

    async def _owned_guids_from_ids(
        self, provider: str, ids: list[str], mt: str
    ) -> list[uuid.UUID]:
        if not ids:
            return []
        res = await self.db.execute(
            select(MediaExternalId.external_id, MediaExternalId.media_item_guid)
            .join(MediaItem, MediaItem.guid == MediaExternalId.media_item_guid)
            .where(
                MediaExternalId.provider == provider,
                MediaExternalId.external_id.in_(ids),
                MediaItem.media_type == mt,
            )
        )
        by_id = dict(res.tuples().all())
        return list(dict.fromkeys(by_id[key] for key in ids if key in by_id))

    async def retrieve_by_anchor(
        self, anchor: MediaItem, mt: str, limit: int = 100
    ) -> list[uuid.UUID]:
        provider = "igdb" if mt == "GAMES" else "tmdb"
        external_id = await self._provider_id_of(anchor, provider)
        if not external_id:
            return []
        if provider == "igdb":
            ids = await self.igdb_similar_cached(external_id)
        else:
            ids = await self.tmdb_similar_cached(external_id, MEDIA_TYPE_MAP[mt][0])
        owned = await self._owned_guids_from_ids(provider, ids[:40], mt)
        return owned[:limit]

    async def retrieve_content_based(
        self, upv: UserProfileVector, mt: str, limit: int = 200
    ) -> list[uuid.UUID]:
        """Fallback: pick items sharing genres with the user's top genres."""
        weights = upv.genre_weights or {}
        if not weights:
            return []
        top_genre_ids = [
            int(gid)
            for gid, _ in sorted(weights.items(), key=lambda kv: kv[1], reverse=True)[
                :5
            ]
        ]
        if not top_genre_ids:
            return []
        res = await self.db.execute(
            select(MediaItem.guid, func.count().label("matches"))
            .join(
                media_genre_table, media_genre_table.c.media_item_guid == MediaItem.guid
            )
            .where(
                MediaItem.media_type == mt,
                media_genre_table.c.genre_id.in_(top_genre_ids),
            )
            .group_by(MediaItem.guid)
            .order_by(func.count().desc(), MediaItem.release_date.desc().nullslast())
            .limit(limit)
        )
        return [row[0] for row in res.all()]

    async def retrieve_friend_activity(
        self,
        user_uuid: uuid.UUID,
        friend_guids: list[str],
        mt: str,
        since_days: int = 30,
        limit: int = 150,
    ) -> list[tuple[uuid.UUID, list[str]]]:
        """Items friends watched/favorited recently; dedup with friend guid list."""
        if not friend_guids:
            return []
        since = datetime.now(UTC) - timedelta(days=since_days)
        friend_uuids = [uuid.UUID(g) for g in friend_guids]

        q = (
            select(
                ViewingHistory.media_item_guid,
                func.array_agg(func.distinct(ViewingHistory.user_guid)).label(
                    "friends"
                ),
            )
            .join(MediaItem, MediaItem.guid == ViewingHistory.media_item_guid)
            .where(
                ViewingHistory.user_guid.in_(friend_uuids),
                ViewingHistory.last_watched_at >= since,
                MediaItem.media_type == mt,
            )
            .group_by(ViewingHistory.media_item_guid)
            .order_by(func.count().desc())
            .limit(limit)
        )
        rows = await self.db.execute(q)
        out: list[tuple[uuid.UUID, list[str]]] = []
        watched = await self._watched_guids(user_uuid, mt)
        for media_guid, friends in rows.all():
            if media_guid in watched:
                continue
            out.append((media_guid, [str(f) for f in (friends or [])]))
        return out

    # ------------------------------------------------------------------
    # Scoring
    # ------------------------------------------------------------------
    def _friend_signal(self, friends_watched: int, friends_favorited: int = 0) -> float:
        effective = friends_watched + friends_favorited * 1.5
        if effective <= 0:
            return 0.0
        if effective >= 3:
            return 1.0
        if effective >= 2:
            return 0.7
        return 0.4

    async def _score_candidates(
        self,
        user_uuid: uuid.UUID,
        upv: UserProfileVector,
        candidates: list[uuid.UUID],
        *,
        anchor: MediaItem | None = None,
        friend_hits: dict[uuid.UUID, int] | None = None,
    ) -> list[_Candidate]:
        """Score each candidate; returns sorted list (best first)."""
        if not candidates:
            return []

        # Load items + genres + cast (batch)
        item_res = await self.db.execute(
            select(MediaItem)
            .where(
                MediaItem.guid.in_(candidates),
                MediaItem.guid.not_in(self._list_service.excluded_media(user_uuid)),
            )
            .options(selectinload(MediaItem.genres), selectinload(MediaItem.cast))
        )
        items = {it.guid: it for it in item_res.scalars().unique().all()}

        genre_weights = upv.genre_weights or {}
        top_cast_set = {c["guid"] for c in (upv.top_cast_guids or [])}
        language_weights = upv.language_weights or {}
        w = DEFAULT_WEIGHTS
        now = datetime.now(UTC)
        collection_seen: dict[str, int] = defaultdict(int)
        scored: list[_Candidate] = []

        anchor_features = _features(anchor) if anchor is not None else None
        friend_hits = friend_hits or {}

        for idx, guid in enumerate(candidates):
            item = items.get(guid)
            if item is None:
                continue

            genres, cast = _features(item)
            genre_affinity = min(
                1.0, sum(genre_weights.get(str(gid), 0.0) for gid in genres)
            )
            content_similarity = 0.0
            if anchor_features:
                anchor_genres, anchor_cast = anchor_features
                content_similarity = (
                    _jaccard(anchor_genres, genres) + _jaccard(anchor_cast, cast)
                ) / 2.0

            external_rank = 1.0 - idx / len(candidates)
            friend_signal_val = self._friend_signal(friend_hits.get(guid, 0))
            popularity_decay, recency_bonus = _time_signals(item, now)
            cast_overlap = min(1.0, len(top_cast_set & cast) / 3.0)
            language = load_extra_data(item).get("original_language")
            language_match = (
                language_weights.get(language, 0.0)
                if isinstance(language, str)
                else 0.0
            )
            quality_match = 0.5

            score = (
                w["genre_affinity"] * genre_affinity
                + w["content_similarity"] * content_similarity
                + w["external_rank"] * external_rank
                + w["friend_signal"] * friend_signal_val
                + w["popularity_decay"] * popularity_decay
                + w["cast_overlap"] * cast_overlap
                + w["language_match"] * language_match
                + w["quality_match"] * quality_match
                + w["recency_bonus"] * recency_bonus
            )

            # Soft diversity: collection cap = 2 per row. v1 uses parent_guid as proxy.
            collection_key = str(item.parent_guid) if item.parent_guid else None
            if collection_key:
                collection_seen[collection_key] += 1
                if collection_seen[collection_key] > 2:
                    score *= 0.25  # downrank further siblings heavily

            scored.append(_Candidate(guid=guid, score=score))

        scored.sort(key=lambda c: c.score, reverse=True)
        return scored

    # ------------------------------------------------------------------
    # Row builders — materialise system lists
    # ------------------------------------------------------------------
    NAME_TRANSLATIONS = {
        "for_you": {"en-US": "For you", "de-DE": "Für dich"},
        "for_you_cold": {"en-US": "Trending for you", "de-DE": "Trending für dich"},
        "top_picks": {"en-US": "Top picks for you", "de-DE": "Top-Auswahl für dich"},
        "friends_watching": {
            "en-US": "Friends are watching",
            "de-DE": "Freunde schauen gerade",
        },
    }

    def _mt_suffix(self, mt: str) -> str:
        return {"MOVIES": "movies", "SHOWS": "shows"}.get(mt, mt.lower())

    def _list_item_type(self, mt: str) -> ListItemType:
        return MEDIA_TYPE_MAP[mt][1]

    async def rebuild_for_you_list(self, user_uuid: uuid.UUID, mt: str) -> List:
        upv = await self._get_or_build_profile(user_uuid, mt)
        source = f"rec:for_you:{self._mt_suffix(mt)}"

        watched = await self._watched_guids(user_uuid, mt)
        is_cold = not upv.genre_weights

        candidates: list[uuid.UUID] = []
        if not is_cold:
            for anchor in await self._recent_anchors(
                user_uuid, mt, limit=5, include_favorites=True
            ):
                anchor_ids = await self.retrieve_by_anchor(anchor, mt, limit=40)
                for g in anchor_ids:
                    if g not in watched and g not in candidates:
                        candidates.append(g)
            # top up from content-based
            for g in await self.retrieve_content_based(upv, mt, limit=200):
                if g not in watched and g not in candidates:
                    candidates.append(g)

        if len(candidates) < 30:
            # trending fallback
            candidates.extend(
                await self._trending_candidates(
                    mt, exclude=watched | set(candidates), limit=60
                )
            )

        scored = await self._score_candidates(user_uuid, upv, candidates[:200])
        ranked = [(c.guid, c.score) for c in scored][:30]

        name_translations = (
            self.NAME_TRANSLATIONS["for_you"]
            if not is_cold
            else self.NAME_TRANSLATIONS["for_you_cold"]
        )
        lst = await self._list_service.get_or_create_system_list(
            owner_guid=user_uuid,
            update_source=source,
            name=name_translations["en-US"],
            name_translations=name_translations,
        )
        await self._list_service.replace_items(
            lst.guid,
            [(g, self._list_item_type(mt), i) for i, (g, _s) in enumerate(ranked)],
        )
        return lst

    async def rebuild_top_picks_list(self, user_uuid: uuid.UUID, mt: str) -> List:
        source = f"rec:top_picks:{self._mt_suffix(mt)}"
        watched = await self._watched_guids(user_uuid, mt)
        trending = await self._trending_candidates(mt, exclude=watched, limit=60)
        upv = await self._get_or_build_profile(user_uuid, mt)
        scored = await self._score_candidates(user_uuid, upv, trending)
        ranked = [(c.guid, c.score) for c in scored][:30]

        lst = await self._list_service.get_or_create_system_list(
            owner_guid=user_uuid,
            update_source=source,
            name=self.NAME_TRANSLATIONS["top_picks"]["en-US"],
            name_translations=self.NAME_TRANSLATIONS["top_picks"],
        )
        await self._list_service.replace_items(
            lst.guid,
            [(g, self._list_item_type(mt), i) for i, (g, _s) in enumerate(ranked)],
        )
        return lst

    async def rebuild_because_you_watched_lists(
        self, user_uuid: uuid.UUID, mt: str, max_anchors: int = 3
    ) -> list[List]:
        upv = await self._get_or_build_profile(user_uuid, mt)
        if not upv.genre_weights:
            return []

        anchors = await self._recent_anchors(user_uuid, mt, limit=max_anchors)
        watched = await self._watched_guids(user_uuid, mt)
        produced: list[List] = []
        suffix = self._mt_suffix(mt)
        sources = {a.guid: f"rec:because:{a.guid}:{suffix}" for a in anchors}

        # A hidden row still owns its (owner, source) key. Fetch visible rows
        # and just the returning anchors, without loading the whole trash.
        previous = await self.db.scalars(
            select(List).where(
                List.owner_guid == user_uuid,
                List.update_source.like(f"rec:because:%:{suffix}"),
                or_(
                    List.deleted_at.is_(None), List.update_source.in_(sources.values())
                ),
            )
        )
        remaining = {row.update_source: row for row in previous}

        for anchor in anchors:
            source = sources[anchor.guid]
            existing = remaining.get(source)
            if existing is not None and not existing.is_rotating_recommendation:
                continue
            ids = await self.retrieve_by_anchor(anchor, mt, limit=60)
            candidates = [g for g in ids if g not in watched and g != anchor.guid]
            if not candidates:
                continue
            scored = await self._score_candidates(
                user_uuid, upv, candidates, anchor=anchor
            )
            if not scored:
                continue
            ranked = [(c.guid, c.score) for c in scored][:20]

            remaining.pop(source, None)
            if existing is not None and existing.deleted_at is not None:
                await self._list_service.restore(existing)
            title_en = f"Because you watched {anchor.title}"
            title_de = f"Weil du {anchor.title} geschaut hast"
            lst = await self._list_service.get_or_create_system_list(
                owner_guid=user_uuid,
                update_source=source,
                name=title_en,
                name_translations={"en-US": title_en, "de-DE": title_de},
                context_item_guid=anchor.guid,
            )
            await self._list_service.replace_items(
                lst.guid,
                [(g, self._list_item_type(mt), i) for i, (g, _s) in enumerate(ranked)],
            )
            produced.append(lst)

        for old in remaining.values():
            if old.is_rotating_recommendation and old.deleted_at is None:
                old.deleted_at = datetime.now(UTC)
        await self.db.commit()

        return produced

    async def rebuild_friends_watching_list(
        self, user_uuid: uuid.UUID, mt: str
    ) -> List:
        upv = await self._get_or_build_profile(user_uuid, mt)
        friend_guids = upv.friend_guids or []
        activity = await self.retrieve_friend_activity(
            user_uuid, friend_guids, mt, since_days=30, limit=150
        )
        friend_hits = {g: len(fs) for g, fs in activity}
        candidates = [g for g, _fs in activity]
        scored = await self._score_candidates(
            user_uuid, upv, candidates, friend_hits=friend_hits
        )
        ranked = [(c.guid, c.score) for c in scored][:30]

        source = f"rec:friends_watching:{self._mt_suffix(mt)}"
        lst = await self._list_service.get_or_create_system_list(
            owner_guid=user_uuid,
            update_source=source,
            name=self.NAME_TRANSLATIONS["friends_watching"]["en-US"],
            name_translations=self.NAME_TRANSLATIONS["friends_watching"],
        )
        await self._list_service.replace_items(
            lst.guid,
            [(g, self._list_item_type(mt), i) for i, (g, _s) in enumerate(ranked)],
        )
        return lst

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    async def _get_or_build_profile(
        self, user_uuid: uuid.UUID, mt: str
    ) -> UserProfileVector:
        res = await self.db.execute(
            select(UserProfileVector).where(
                UserProfileVector.user_guid == user_uuid,
                UserProfileVector.media_type == mt,
            )
        )
        upv = res.scalar_one_or_none()
        if upv is None:
            upv = await self.build_user_profile(user_uuid, mt)
        return upv

    async def _trending_candidates(
        self, mt: str, exclude: set[uuid.UUID], limit: int = 60
    ) -> list[uuid.UUID]:
        """Pull items from the corresponding SYSTEM trending list, if any."""
        suffix = {"MOVIES": "trending_movies", "SHOWS": "trending_shows"}.get(mt)
        if not suffix:
            return []
        lst_res = await self.db.execute(
            select(List).where(
                List.list_type == ListType.SYSTEM,
                List.update_source == suffix,
                List.deleted_at.is_(None),
            )
        )
        lst = lst_res.scalar_one_or_none()
        if lst is None:
            return []
        items_res = await self.db.execute(
            select(ListItem.item_guid)
            .where(ListItem.list_guid == lst.guid)
            .order_by(ListItem.order_index.asc().nulls_last())
            .limit(limit * 2)
        )
        out: list[uuid.UUID] = []
        for (g,) in items_res.all():
            if g in exclude:
                continue
            out.append(g)
            if len(out) >= limit:
                break
        return out

    async def get_similar_items(
        self, item: MediaItem, user: User, permissions=None, limit: int = 20
    ) -> list[dict]:
        """Rank the viewer's playable catalogue, with genre matches filling open slots."""
        from streamarr.modules.libraries.services.catalog_availability import (
            browse_sources,
            catalog_condition,
        )
        from streamarr.modules.media.services.media_access import catalog_limit

        mt = item.media_type.value
        if mt not in MEDIA_TYPE_MAP and mt != "GAMES":
            return []
        recommended = await self.retrieve_by_anchor(item, mt, limit=40)
        sources = await browse_sources(self.db, catalog_limit(user, permissions), mt)
        if mt == "GAMES":
            sources = sources.grouped(self.db).excluding(self.db, {item.guid})
            recommended = list(
                dict.fromkeys(
                    family.editions[0].guid
                    if (family := sources.editions.by_guid.get(guid))
                    else guid
                    for guid in recommended
                )
            )
        visible = await catalog_condition(self.db, user, permissions, sources=sources)
        genres = media_genre_table.c
        shared = (
            select(genres.media_item_guid, func.count().label("overlap"))
            .where(
                genres.genre_id.in_(
                    select(genres.genre_id).where(genres.media_item_guid == item.guid)
                )
            )
            .group_by(genres.media_item_guid)
            .subquery()
        )
        # Apply the same inventory, age and opt-out predicates to both sources
        # before LIMIT. No imports, metadata refresh or release search on read.
        query = (
            select(
                MediaItem.guid,
                MediaItem.media_type,
                MediaItem.title,
                MediaItem.original_title,
                MediaItem.poster_path,
                MediaItem.backdrop_path,
                MediaItem.release_date,
                MediaItem.content_rating,
                MediaItem.min_age,
            )
            .outerjoin(shared, shared.c.media_item_guid == MediaItem.guid)
            .where(
                MediaItem.media_type == mt,
                MediaItem.guid != item.guid,
                MediaItem.guid.not_in(self._list_service.excluded_media(user.guid)),
                visible,
                or_(MediaItem.guid.in_(recommended), shared.c.overlap.is_not(None)),
            )
        )
        if recommended:
            rank = {guid: index for index, guid in enumerate(recommended)}
            query = query.order_by(
                case(rank, value=MediaItem.guid, else_=len(recommended))
            )
        rows = await self.db.execute(
            query.order_by(shared.c.overlap.desc(), MediaItem.guid).limit(limit)
        )
        cards = [dict(row) for row in rows.mappings()]
        await sources.label_cards(self.db, cards)
        return cards
