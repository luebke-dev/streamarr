"""Small, paginated projections for linking existing games to IGDB."""

from collections.abc import AsyncIterator, Iterable
from itertools import batched
from typing import Any

from .provider import GAME_PARENT_FIELDS, IGDB, IGDBUnavailable

# IGDB platform IDs by Streamarr platform. Family Computer and its western
# counterpart, for example, are the same platform in the local library.
PLATFORMS = {
    "nes": (18, 99, 51),
    "snes": (19, 58),
    "n64": (4, 416),
    "gamecube": (21,),
    "wii": (5,),
    "wiiu": (41,),
    "switch": (130,),
    "switch2": (508,),
    "gamewatch": (307,),
    "gb": (33,),
    "gbc": (22,),
    "gba": (24,),
    "ds": (20,),
    "dsi": (159,),
    "3ds": (37, 137),
    "pokemini": (166,),
    "virtualboy": (87,),
    "psx": (7,),
    "ps2": (8,),
    "ps3": (9,),
    "ps4": (48,),
    "ps5": (167,),
    "psp": (38,),
    "vita": (46,),
    "xbox": (11,),
    "xbox360": (12,),
    "xboxone": (49,),
    "xboxseries": (169,),
    "genesis": (29,),
    "mastersystem": (64,),
    "sg1000": (84,),
    "gamegear": (35,),
    "megacd": (78,),
    "sega32x": (30,),
    "saturn": (32,),
    "dreamcast": (23,),
    "atari2600": (59,),
    "atari5200": (66,),
    "atari7800": (60,),
    "jaguar": (62,),
    "lynx": (61,),
    "pcengine": (86,),
    "pcenginecd": (150,),
    "supergrafx": (128,),
    "pcfx": (274,),
    "arcade": (52, 79),
    "neocd": (136,),
    "ngp": (119,),
    "ngpc": (120,),
    "3do": (50,),
    "colecovision": (68,),
    "wonderswan": (57,),
    "wonderswancolor": (123,),
    "channel_f": (127,),
    "intellivision": (67,),
    "odyssey2": (133,),
    "vectrex": (70,),
    "supervision": (415,),
    "arduboy": (438,),
    "pc": (6, 3, 14, 13),
}

_IDENTITY = "id,name,platforms,slug,first_release_date,game_type,version_parent,alternative_names.name,game_localizations.name"
_DETAILS = (
    f"{GAME_PARENT_FIELDS},summary,storyline,cover.image_id,screenshots.image_id,artworks.image_id,genres.name,"
    "age_ratings.organization.name,age_ratings.rating_category.rating"
)
_PAGE = 500
type Game = dict[str, Any]


async def _pages(
    igdb: IGDB, endpoint: str, fields: str, condition: str
) -> AsyncIterator[Game]:
    """Fail closed if a page is missing, malformed or the cursor stops advancing."""
    cursor = 0
    while True:
        rows = await igdb.catalog_query(
            endpoint,
            f"fields {fields};where {condition} & id>{cursor};sort id asc;limit {_PAGE};",
        )
        if not rows:
            return
        for row in rows:
            if not isinstance(row.get("id"), int) or row["id"] <= cursor:
                raise IGDBUnavailable("Unordered IGDB page")
            cursor = row["id"]
            yield row


async def platform_catalog(igdb: IGDB, platforms: set[str]) -> AsyncIterator[Game]:
    """Fetch only the requested console catalogs, without sending local titles."""
    ids = sorted({number for key in platforms for number in PLATFORMS[key]})
    if ids:
        async for row in _pages(
            igdb, "games", _IDENTITY, f"platforms=({','.join(map(str, ids))})"
        ):
            yield row


async def steam_games(igdb: IGDB, app_ids: set[str]) -> dict[str, set[int]]:
    """Only numeric Steam app IDs, scoped to the Steam external game source."""
    results: dict[str, set[int]] = {}
    for batch in batched(sorted(app_ids), 100, strict=False):
        uids = ",".join(f'"{int(value)}"' for value in batch)
        async for row in _pages(
            igdb,
            "external_games",
            "id,game,uid,external_game_source",
            f"external_game_source=1 & uid=({uids})",
        ):
            if (
                row.get("external_game_source") == 1
                and row.get("uid") in batch
                and isinstance(row.get("game"), int)
            ):
                results.setdefault(row["uid"], set()).add(row["game"])
    return results


async def title_candidates(igdb: IGDB, title: str) -> list[Game]:
    escaped = igdb._escape_str(title)
    return await igdb.catalog_query(
        "games", f'search "{escaped}";fields {_IDENTITY},bundles;limit 100;'
    )


async def game_details(igdb: IGDB, game_ids: Iterable[int]) -> dict[int, Game]:
    result = {}
    for batch in batched(sorted(set(game_ids)), 100, strict=False):
        ids = ",".join(str(int(value)) for value in batch)
        rows = await igdb.catalog_query(
            "games",
            f"fields {_IDENTITY},{_DETAILS};where id=({ids});limit {len(batch)};",
        )
        for row in rows:
            if row.get("id") not in batch or row["id"] in result or not row.get("name"):
                raise IGDBUnavailable("Invalid IGDB details")
            result[row["id"]] = row
    return result
