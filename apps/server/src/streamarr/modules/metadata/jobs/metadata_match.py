"""Resolve library items the scanner could not tie to a TMDB id.

The scanner only records provider ids it can read straight off disk: an NFO
file, or a Sonarr/Radarr-style ``[tvdbid-...]`` folder name. Everything else
lands in the database as a bare filename-derived title, and
``refresh_media_item_metadata`` bails out on it ("No external ID for media
item"), so the item keeps its filename as its title and never gets a poster.

This closes that gap the way Sonarr and Radarr do it:

1. An id embedded in the path wins outright. TMDB's ``find`` endpoint maps a
   tvdb/imdb id onto its TMDB entry exactly, so there is nothing to guess.
2. Only when no such id exists do we fall back to a title+year search, and
   then accept a hit solely if the normalised title matches and the year
   lines up. Anything ambiguous is reported rather than written — a wrong id
   is worse than no id at all, because every later metadata refresh would
   faithfully keep overwriting the item with someone else's film.

The default is a dry run: it reports what it *would* attach and changes
nothing.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import joinedload, load_only

from streamarr.core.database import sessionmanager
from streamarr.integrations.tmdb.provider import TMDB
from streamarr.modules.media.models.media import (
    MediaExternalId,
    MediaFile,
    MediaItem,
    MediaType,
)
from streamarr.modules.metadata.providers.local import provider_ids_from_name
from streamarr.modules.settings.services.store import get_tmdb_api_key

logger = logging.getLogger(__name__)

Enqueue = Callable[..., Awaitable[object]]

# Radarr tolerates a year that is one off, because a film's release year
# differs between regions often enough to matter. Same reasoning here.
_YEAR_SLACK = 1

# A trailing "(2015)" is part of the title only because the scanner derived
# the title from a folder name that carried the year.
_TRAILING_YEAR_RE = re.compile(r"\s*\((?P<year>(19|20)\d{2})\)\s*$")

# English only, and only at the start. German articles are left alone because
# "Die Hard" is not a German title and stripping "Die" from it would be wrong
# in a way that is hard to see later.
_LEADING_ARTICLE_RE = re.compile(r"^(?:the|a|an)\s+")

# TMDB external_source values, in the order we trust them.
_FIND_SOURCES = (("tvdb", "tvdb_id"), ("imdb", "imdb_id"))

# Each alternative-title lookup is its own request, so only the handful of
# candidates whose year already fits are worth asking about.
_ALTERNATIVE_TITLE_LOOKUPS = 5


def _normalise(title: str) -> str:
    """Reduce a title to what two spellings of it have in common.

    Case, punctuation, diacritics and spacing all vary between a release
    name and a TMDB entry ("Top Gun Maverick" vs "Top Gun: Maverick"), and
    none of that variation carries meaning for matching.
    """
    decomposed = unicodedata.normalize("NFKD", title)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    # "21 & Over" and "21 and Over" are the same film, and dropping the
    # ampersand as punctuation would leave "21over" against "21andover".
    # Radarr folds it the same way.
    folded = stripped.casefold().replace("&", " and ")
    # A leading article is decoration that catalogues disagree about: TMDB
    # files the film the folder calls "Bicycle Thieves" as "The Bicycle
    # Thieves". Dropping it on both sides keeps the comparison symmetric.
    folded = _LEADING_ARTICLE_RE.sub("", folded.strip())
    return re.sub(r"[^a-z0-9]+", "", folded)


def _title_and_year(item: MediaItem) -> tuple[str, int | None]:
    """Split the stored title into a searchable title and a year."""
    title = item.title or ""
    year = item.release_date.year if item.release_date else None
    match = _TRAILING_YEAR_RE.search(title)
    if match:
        title = title[: match.start()].strip()
        year = year or int(match.group("year"))
    return title, year


def _candidate_years(entry: dict[str, Any]) -> set[int]:
    years = set()
    for key in ("release_date", "first_air_date"):
        raw = (entry.get(key) or "")[:4]
        if raw.isdigit():
            years.add(int(raw))
    return years


def _candidate_titles(entry: dict[str, Any]) -> set[str]:
    """Every spelling TMDB offers for one entry.

    The client requests ``language=de-DE``, so ``title``/``name`` come back
    localised while ``original_title``/``original_name`` stay in the source
    language. A German library legitimately matches either one.
    """
    # A title in a non-Latin script normalises to nothing; keeping the empty
    # string would make it look like a spelling we can compare against.
    return {
        normalised
        for key in ("title", "original_title", "name", "original_name")
        if entry.get(key)
        for normalised in [_normalise(str(entry.get(key)))]
        if normalised
    }


async def _accept_via_alternative_titles(
    tmdb: TMDB, candidates: list[dict[str, Any]], wanted: str, media_type: MediaType
) -> list[dict[str, Any]]:
    """Second look at candidates whose year fits but whose titles did not.

    Search hands back one localised and one original title per entry, and a
    library regularly uses neither — an English release name against a German
    catalogue, or a Japanese original that carries no Latin spelling at all.
    TMDB keeps the rest in its alternative titles, which is the same list
    Sonarr and Radarr consult before giving up.
    """
    segment = "movie" if media_type == MediaType.MOVIES else "tv"
    key = "titles" if media_type == MediaType.MOVIES else "results"
    accepted = []
    for entry in candidates[:_ALTERNATIVE_TITLE_LOOKUPS]:
        payload = await tmdb.alternative_titles(entry.get("id"), segment)
        names = {
            _normalise(str(row.get("title")))
            for row in (payload or {}).get(key) or []
            if row.get("title")
        }
        if wanted in names:
            accepted.append(entry)
    return accepted


@dataclass(slots=True)
class MatchOutcome:
    media_item_guid: str
    title: str
    year: int | None
    media_type: str
    # matched | ambiguous | not_found | taken | no_title | no_id_on_disk
    status: str
    tmdb_id: str | None = None
    source: str | None = None  # "find:tvdb" | "search"
    matched_title: str | None = None
    matched_year: int | None = None
    detail: str | None = None


@dataclass(slots=True)
class MatchReport:
    dry_run: bool = True
    considered: int = 0
    matched: int = 0
    ambiguous: int = 0
    not_found: int = 0
    skipped: int = 0
    outcomes: list[MatchOutcome] = field(default_factory=list)

    def summarize(self) -> None:
        counts = Counter(outcome.status for outcome in self.outcomes)
        self.considered = len(self.outcomes)
        self.matched = counts["matched"]
        self.ambiguous = counts["ambiguous"]
        self.not_found = counts["not_found"]
        self.skipped = self.considered - self.matched - self.ambiguous - self.not_found

    def as_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "considered": self.considered,
            "matched": self.matched,
            "ambiguous": self.ambiguous,
            "not_found": self.not_found,
            "skipped": self.skipped,
            "outcomes": [asdict(o) for o in self.outcomes],
        }


def _candidates(media_types, limit):
    """Prefer a direct file, then the path of a show episode, in one query."""
    direct = (
        select(MediaFile.file_path)
        .where(MediaFile.media_item_guid == MediaItem.guid, MediaFile.file_path != "")
        .order_by(MediaFile.guid)
        .limit(1)
        .scalar_subquery()
    )
    season = MediaItem.__table__.alias("season")
    episode = MediaItem.__table__.alias("episode")
    nested = (
        select(MediaFile.file_path)
        .select_from(season)
        .join(episode, episode.c.parent_guid == season.c.guid)
        .join(MediaFile, MediaFile.media_item_guid == episode.c.guid)
        .where(season.c.parent_guid == MediaItem.guid, MediaFile.file_path != "")
        .order_by(MediaFile.guid)
        .limit(1)
        .scalar_subquery()
    )
    return (
        select(MediaItem, func.coalesce(direct, nested))
        .options(
            load_only(MediaItem.guid, MediaItem.title, MediaItem.media_type, MediaItem.release_date),
            joinedload(MediaItem.external_ids).load_only(
                MediaExternalId.provider, MediaExternalId.external_id
            ),
        )
        .where(
            MediaItem.media_type.in_(media_types),
            MediaItem.parent_guid.is_(None),
            ~exists().where(
                MediaExternalId.media_item_guid == MediaItem.guid,
                MediaExternalId.provider == "tmdb",
            ),
        )
        .order_by(MediaItem.created_at, MediaItem.guid)
        .limit(limit)
    )


def _valid_id(value: object) -> bool:
    raw = str(value)
    return raw.isascii() and raw.isdecimal() and not raw.startswith("0")


def _find_result_for(payload: dict[str, Any], media_type: MediaType) -> dict | None:
    key = "movie_results" if media_type == MediaType.MOVIES else "tv_results"
    results = (payload or {}).get(key) or []
    return results[0] if len(results) == 1 else None


async def _match_via_path_id(
    tmdb: TMDB, item: MediaItem, path: str | None, media_type: MediaType
) -> MatchOutcome | None:
    """Resolve explicit IDs from the path or stored local metadata, including NFO files."""
    ids = provider_ids_from_name(path) if path else {}
    title, year = _title_and_year(item)
    for row in getattr(item, "external_ids", ()) or ():
        if row.provider not in {"imdb", "tvdb"}:
            continue
        if ids.setdefault(row.provider, row.external_id) != row.external_id:
            return MatchOutcome(
                media_item_guid=str(item.guid), title=title, year=year,
                media_type=media_type.value, status="ambiguous",
                detail=f"Widersprüchliche {row.provider}-IDs in den lokalen Metadaten.",
            )

    if _valid_id(tmdb_id := ids.get("tmdb")):
        return MatchOutcome(
            media_item_guid=str(item.guid), title=title, year=year,
            media_type=media_type.value, status="matched",
            tmdb_id=str(tmdb_id), source="path:tmdb",
        )

    for provider, external_source in _FIND_SOURCES:
        external_id = ids.get(provider)
        if not external_id:
            continue
        payload = await tmdb.find_by_external_id(external_id, external_source)
        entry = _find_result_for(payload, media_type)
        if entry is None or not _valid_id(entry.get("id")):
            continue
        return MatchOutcome(
            media_item_guid=str(item.guid), title=title, year=year,
            media_type=media_type.value, status="matched",
            tmdb_id=str(entry.get("id")), source=f"find:{provider}",
            matched_title=entry.get("title") or entry.get("name"),
            matched_year=next(iter(sorted(_candidate_years(entry))), None),
        )
    return None


async def _match_via_search(
    tmdb: TMDB, item: MediaItem, media_type: MediaType
) -> MatchOutcome:
    """Title+year search, accepted only on an unambiguous exact-title hit."""
    title, year = _title_and_year(item)
    base = MatchOutcome(
        media_item_guid=str(item.guid), title=title, year=year,
        media_type=media_type.value, status="not_found", source="search",
    )
    wanted = _normalise(title)
    if not wanted:
        base.status = "no_title"
        return base
    if year is None:
        base.status = "ambiguous"
        base.detail = "kein Jahr bekannt — Titelsuche allein ist nicht eindeutig genug"
        return base

    if media_type == MediaType.MOVIES:
        payload = await tmdb.search_movies(query=title, year=year)
    else:
        payload = await tmdb.search_shows(query=title, year=year)

    results = (payload or {}).get("results") or []
    # The year is the cheap discriminator, so narrow on it first and only
    # then argue about spelling.
    right_year = [
        entry
        for entry in results
        if _valid_id(entry.get("id")) and any(abs(y - year) <= _YEAR_SLACK for y in _candidate_years(entry))
    ]
    accepted = [entry for entry in right_year if wanted in _candidate_titles(entry)]
    if not accepted and right_year:
        accepted = await _accept_via_alternative_titles(
            tmdb, right_year, wanted, media_type
        )
        if accepted:
            base.source = "search+alt"

    if not accepted:
        base.detail = f"{len(results)} Treffer, keiner mit passendem Titel und Jahr"
        return base
    if len({entry.get("id") for entry in accepted}) > 1:
        base.status = "ambiguous"
        base.detail = (
            f"{len(accepted)} gleichwertige Treffer: "
            + ", ".join(str(entry.get("id")) for entry in accepted[:5])
        )
        return base

    entry = accepted[0]
    base.status = "matched"
    base.tmdb_id = str(entry.get("id"))
    base.matched_title = entry.get("title") or entry.get("name")
    base.matched_year = next(iter(sorted(_candidate_years(entry))), None)
    return base


async def _resolve(tmdb, item, path, allow_search) -> MatchOutcome:
    exact = await _match_via_path_id(tmdb, item, path, item.media_type)
    if exact is not None:
        return exact
    if allow_search:
        return await _match_via_search(tmdb, item, item.media_type)
    title, year = _title_and_year(item)
    return MatchOutcome(
        media_item_guid=str(item.guid), title=title, year=year,
        media_type=item.media_type.value, status="no_id_on_disk",
        detail="Keine gültige lokale Anbieter-ID, Titelsuche deaktiviert",
    )


async def _reserve_ids(db, outcomes, dry_run):
    """Recheck assignments after network calls and reserve each ID once per batch."""
    candidates = [o for o in outcomes if o.status == "matched"]
    if not candidates:
        return
    rows = await db.execute(
        select(
            MediaExternalId.media_item_guid,
            MediaExternalId.media_type,
            MediaExternalId.external_id,
        ).where(
            MediaExternalId.provider == "tmdb",
            or_(
                MediaExternalId.external_id.in_([o.tmdb_id for o in candidates]),
                MediaExternalId.media_item_guid.in_([UUID(o.media_item_guid) for o in candidates]),
            ),
        )
    )
    assigned, taken = set(), set()
    for guid, media_type, external_id in rows:
        assigned.add(str(guid))
        taken.add((media_type, external_id))

    pending = {}
    for outcome in candidates:
        key = (MediaType(outcome.media_type), outcome.tmdb_id)
        if outcome.media_item_guid in assigned:
            outcome.status = "taken"
            outcome.detail = "Dem Titel wurde inzwischen eine TMDB-ID zugeordnet."
        elif key in taken:
            outcome.status = "taken"
            outcome.detail = f"TMDB-ID {outcome.tmdb_id} ist für diesen Medientyp bereits vergeben."
        else:
            assigned.add(outcome.media_item_guid)
            taken.add(key)
            pending[key] = outcome

    if dry_run or not pending:
        return
    # Another scan can claim the same ID between the check and the write.
    statement = (
        pg_insert(MediaExternalId)
        .on_conflict_do_nothing(index_elements=["provider", "external_id", "media_type"])
        .returning(MediaExternalId.media_type, MediaExternalId.external_id)
    )
    # Acquire unique-index entries in a consistent order across scans.
    inserted = await db.execute(statement, [
        {
            "media_item_guid": UUID(o.media_item_guid),
            "media_type": kind,
            "external_id": number,
            "provider": "tmdb",
        }
        for (kind, number), o in sorted(pending.items())
    ])
    for key in pending.keys() - set(inserted.tuples().all()):
        pending[key].status = "taken"
        pending[key].detail = f"TMDB-ID {key[1]} wurde inzwischen vergeben."


async def match_media_items_impl(
    *,
    dry_run: bool = True,
    limit: int = 200,
    media_types: tuple[MediaType, ...] = (MediaType.MOVIES, MediaType.SHOWS),
    allow_search: bool = True,
    enqueue_metadata: Enqueue | None = None,
) -> dict[str, Any]:
    """Attach TMDB ids to top-level items that do not have one yet.

    ``allow_search=False`` restricts the run to ids that are already on
    disk, which is the only mode safe to run unattended: it resolves an id
    the library itself supplied instead of picking a candidate out of a
    search. An item with no such id is passed over without costing a
    request.
    """
    report = MatchReport(dry_run=dry_run)

    async with sessionmanager.session() as db:
        api_key = await get_tmdb_api_key(db)
        if not api_key:
            logger.warning("TMDB API key not configured; skipping match run")
            return {"status": "tmdb_not_configured", **report.as_dict()}

        items = (await db.execute(_candidates(media_types, limit))).unique().all()

    # Release the database connection while waiting on remote title lookups.
    tmdb = TMDB(api_key=api_key)
    try:
        for item, path in items:
            report.outcomes.append(await _resolve(tmdb, item, path, allow_search))
    finally:
        if hasattr(tmdb, "close"):
            await tmdb.close()

    async with sessionmanager.session() as db:
        await _reserve_ids(db, report.outcomes, dry_run)
        if not dry_run:
            await db.commit()

    report.summarize()
    if not dry_run and enqueue_metadata:
        for outcome in report.outcomes:
            if outcome.status == "matched":
                await enqueue_metadata(outcome.media_item_guid)

    logger.info(
        "Match run finished: considered=%s matched=%s ambiguous=%s not_found=%s "
        "skipped=%s dry_run=%s",
        report.considered, report.matched, report.ambiguous,
        report.not_found, report.skipped, dry_run,
    )
    return {"status": "completed", **report.as_dict()}
