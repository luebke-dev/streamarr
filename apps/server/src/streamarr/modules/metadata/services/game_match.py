"""Resolve game identities without guessing editions or changing launch settings."""

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from uuid import UUID

from streamarr.integrations.igdb import catalog
from streamarr.integrations.igdb.catalog import PLATFORMS, Game
from streamarr.integrations.igdb.provider import IGDB, game_names
from streamarr.modules.gaming.services.game_platforms import normalize_platform
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.metadata.services.metadata_refresh import MetadataService
from streamarr.shared.extra_data import load_extra_data


def _key(title: str) -> str:
    """Compare whole titles, including sequence numbers, edition and '+' suffixes."""
    title = re.sub(
        r"^(.+), (The|A|An)(?=$|\s*[-:])", r"\2 \1", title.strip(), flags=re.I
    )
    title = unicodedata.normalize("NFKD", title.casefold().replace("&", " and "))
    return "".join(c for c in title if c.isalnum() or c in "+#")


def _names(game: Game) -> set[str]:
    return {key for name in game_names(game) if (key := _key(name))}


def _public_title(title: str) -> bool:
    # Never use a path, URL, account name or file name as a fallback search term.
    return (
        bool(title.strip())
        and len(title) <= 200
        and not re.search(r"[/\\@\x00-\x1f]|\.[\w]{2,5}$", title)
    )


@dataclass(frozen=True, slots=True)
class LocalGame:
    guid: UUID
    title: str
    year: int | None
    platforms: frozenset[str]
    steam_id: str | None

    @classmethod
    def from_item(cls, item: MediaItem) -> "LocalGame":
        data = load_extra_data(item)
        config = data.get("coordinator") or {}
        if not isinstance(config, dict):
            config = {}
        profile = str(config.get("profile") or "")
        platforms = {normalize_platform(p.name) or "unknown" for p in item.platforms}
        ids = {x.external_id for x in item.external_ids if x.provider == "steam"}
        if profile in ("steam", "local-steam") and config.get("app_ref"):
            ids.add(str(config["app_ref"]))
        steam = next(iter(ids)) if len(ids) == 1 else None
        if not platforms and (
            ids or profile.startswith("local-") or profile in ("steam", "lutris")
        ):
            platforms.add("pc")
        return cls(
            item.guid,
            item.title,
            item.release_date.year if item.release_date else None,
            frozenset(platforms),
            steam if steam and re.fullmatch(r"[1-9][0-9]{0,9}", steam) else None,
        )

    def supports(self, game: Game) -> bool:
        ids = set(game.get("platforms", []))
        # A combined ROM entry may refer to several consoles. A match for one
        # of those consoles alone would attach metadata to the others as well.
        return all(not ids.isdisjoint(PLATFORMS.get(key, ())) for key in self.platforms)

    def matches(self, game: Game, *, steam_parent: int | None = None) -> bool:
        if _key(self.title) not in _names(game) or not self.supports(game):
            return False
        # Stores keep the same app ID across reissues. An exact edition with
        # that parent is stronger evidence than the base game's release year.
        if steam_parent and game.get("version_parent") == steam_parent:
            return True
        if self.year:
            date = MetadataService.parse_date(game.get("first_release_date"))
            return date is not None and date.year == self.year
        return bool(self.platforms)


@dataclass(frozen=True, slots=True)
class Match:
    local: LocalGame
    igdb_id: int
    steam_parent: int | None = None
    primary: bool = False

    def verifies(self, game: Game) -> bool:
        return game.get("id") == self.igdb_id and (
            self.local.supports(game)
            if self.steam_parent == self.igdb_id
            else self.local.matches(game, steam_parent=self.steam_parent)
        )


async def _catalog_matches(
    igdb: IGDB, games: list[LocalGame], platforms: set[str]
) -> dict[UUID, dict[int, str]]:
    by_title: dict[str, list[LocalGame]] = defaultdict(list)
    for game in games:
        by_title[_key(game.title)].append(game)
    matches: dict[UUID, dict[int, str]] = defaultdict(dict)
    async for row in catalog.platform_catalog(igdb, platforms):
        for key in _names(row):
            for game in by_title.get(key, ()):
                if game.matches(row):
                    matches[game.guid][row["id"]] = row["name"]
    return matches


async def _search(
    igdb: IGDB, game: LocalGame, steam_id: int | None
) -> dict[int, str] | None:
    if not _public_title(game.title) or not (game.platforms or game.year):
        return {}
    rows = await catalog.title_candidates(igdb, game.title)
    if not rows and len(game.title.split()) > 4:
        # The provider may index a long subtitle as an alias but only return
        # the game for a shorter query. Still verify the *entire* local title.
        rows = await catalog.title_candidates(igdb, " ".join(game.title.split()[:4]))
    if len(rows) >= 100:
        return None
    matches = [
        row
        for row in rows
        if game.matches(row, steam_parent=steam_id)
        and (not steam_id or steam_id in (row["id"], row.get("version_parent")))
    ]
    # A store package can have exactly the name of the playable expanded
    # edition it contains. Keep an explicit store ID authoritative.
    packages = {
        bundle
        for row in matches
        if not steam_id
        and row.get("game_type") == 10
        and _key(row["name"]) == _key(game.title)
        for bundle in row.get("bundles") or ()
    }
    return {
        row["id"]: row["name"]
        for row in matches
        if not (row.get("game_type") == 3 and row["id"] in packages)
    }


def _unique(matches: list[Match], taken: set[int]) -> list[Match]:
    """When the same ID is claimed via aliases, keep only a unique main title."""
    groups: dict[int, list[Match]] = defaultdict(list)
    for match in matches:
        if match.igdb_id not in taken:
            groups[match.igdb_id].append(match)
    kept = []
    for group in groups.values():
        candidates = group if len(group) == 1 else [m for m in group if m.primary]
        if len(candidates) == 1:
            kept.extend(candidates)
    return kept


async def resolve(
    igdb: IGDB, games: list[LocalGame], taken: set[int]
) -> tuple[list[Match], Counter[str]]:
    """An ID must be unique in both directions. Never break ties by result order."""
    steam = await catalog.steam_games(igdb, {g.steam_id for g in games if g.steam_id})
    counts = Counter(p for g in games for p in g.platforms)
    # Large retro libraries are cheaper and more reliable to compare locally
    # than thousands of individual fuzzy searches. Never pull the PC catalog.
    bulk = {
        p for p, count in counts.items() if count >= 20 and p in PLATFORMS and p != "pc"
    }
    by_console = await _catalog_matches(igdb, games, bulk)
    report: Counter[str] = Counter(scanned=len(games))
    proposals: list[Match] = []
    for game in games:
        store = steam.get(game.steam_id or "", set())
        if len(store) > 1:
            report["ambiguous"] += 1
            continue
        parent = next(iter(store), None)
        candidates = (
            by_console.get(game.guid, {})
            if not store and game.platforms & bulk
            else await _search(igdb, game, parent)
        )
        if candidates is None or len(candidates) > 1:
            report["ambiguous"] += 1
        elif candidates:
            number, title = next(iter(candidates.items()))
            proposals.append(
                Match(game, number, parent, _key(title) == _key(game.title))
            )
        elif parent:
            proposals.append(Match(game, parent, parent))
        else:
            report["unmatched"] += 1
    linked = _unique(proposals, taken)
    report["conflicts"] = len(proposals) - len(linked)
    report["matched"] = len(linked)
    return linked, report
