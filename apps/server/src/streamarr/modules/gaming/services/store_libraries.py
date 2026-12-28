"""Observations of a player's own library. Only store clients decide play rights."""

import asyncio
import json
import logging
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from streamarr.infrastructure.http.http import make_async_client
from streamarr.integrations.launchers.catalog import BY_KEY, DIRECT_STORES
from streamarr.integrations.launchers.inventory import (
    LIBRARY_FILE,
    LIBRARY_LIMIT,
    LIBRARY_TITLES,
    installation,
    read_private,
)
from streamarr.modules.gaming.models.installations import GameBuild, StoreLibrary
from streamarr.modules.gaming.services import launchers
from streamarr.modules.media.models.media import MediaItem
from streamarr.modules.media.services.media_access import can_discover_media
from streamarr.modules.users.services.permission import PermissionService

logger = logging.getLogger(__name__)

SUPPORTED = {*DIRECT_STORES, "steam"}
OPEN = {"pending", "login"}
MAX_AGE = timedelta(minutes=20)


def utcnow():
    return datetime.now(UTC).replace(tzinfo=None)


def _record(entries: dict, game, access: str) -> None:
    """One ambiguous product must not authorize its edition or discard unrelated games."""
    item = {"ref": game.ref, "title": game.title, "access": access}
    previous = entries.setdefault(game.ref, item)
    if previous != item:
        previous["access"] = "unknown"


def _steam_entries(payload):
    body = payload.get("response") if isinstance(payload, dict) else None
    if not isinstance(body, dict) or type(body.get("game_count")) is not int:
        return "private", []
    games = body.get("games", [])
    if not isinstance(games, list) or body["game_count"] < 0:
        return "unavailable", []
    titles: dict[str, dict[str, str]] = {}
    for value in games[:LIBRARY_TITLES]:
        if not isinstance(value, dict) or type(value.get("appid")) is not int:
            continue
        game = installation(
            BY_KEY["steam"], "steam", str(value["appid"]), value.get("name")
        )
        if game:
            # Never infer a family licence from manifests, playtime or matching titles.
            family = value.get("is_family_shared", False)
            access = (
                "shared"
                if family is True
                else "owned"
                if family is False
                else "unknown"
            )
            _record(titles, game, access)
    complete = len(titles) == len(games) == body["game_count"] and all(
        item["access"] != "unknown" for item in titles.values()
    )
    status = "ready" if complete else "partial"
    return status, list(titles.values())


async def steam_library(account: str, api_key: str):
    """Fixed upstream. The player's key lives for this request only."""
    params = {
        "input_json": json.dumps(
            {
                "steamid": account,
                "include_appinfo": True,
                "include_played_free_games": False,
            }
        )
    }
    try:
        async with (
            asyncio.timeout(18),
            make_async_client(timeout=15, trust_env=False) as http,
        ):
            async with http.stream(
                "GET",
                "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/",
                headers={"x-webapi-key": api_key, "Accept-Encoding": "identity"},
                params=params,
                follow_redirects=False,
            ) as reply:
                if reply.status_code in {401, 403}:
                    return "private", []
                if (
                    reply.status_code != 200
                    or reply.headers.get("content-encoding", "identity") != "identity"
                ):
                    return "unavailable", []
                body = bytearray()
                async for chunk in reply.aiter_bytes(chunk_size=16384):
                    if len(body) + len(chunk) > LIBRARY_LIMIT:
                        return "unavailable", []
                    body.extend(chunk)
                return _steam_entries(json.loads(body))
    except (TimeoutError, httpx.HTTPError, OSError, ValueError, RecursionError):
        return "unavailable", []


def _receipt(row: StoreLibrary, limit: int = LIBRARY_LIMIT):
    state = Path(os.environ.get("COORDINATOR_STATE_DIR", "/state/coordinator"))
    content = read_private(state, row.owner, row.binding, LIBRARY_FILE, limit)
    if not content:
        return None
    try:
        data = json.loads(content)
    except (ValueError, RecursionError):
        return "unavailable", []
    if not isinstance(data, dict) or data.get("store") != row.store:
        return None
    status = data.get("status")
    if data.get("request") != str(row.sync_id):
        # A previous launcher can sign out while its replacement is
        # pending. Invalidate the old share, never accept an old catalogue.
        if (
            row.status in OPEN
            and (row.games or row.share_with_admin)
            and status in ("login", "signed_out")
        ):
            return "login", [], True
        return None
    if status in ("login", "unavailable", "signed_out"):
        return status, [], status == "login" or data.get("new_login") is True
    values = data.get("games")
    if (
        status not in ("ready", "partial")
        or not isinstance(values, list)
        or len(values) > LIBRARY_TITLES
    ):
        return "unavailable", []
    result: dict[str, dict[str, str]] = {}
    for pair in values:
        if isinstance(pair, list) and len(pair) == 2:
            game = installation(BY_KEY[row.store], row.store, *pair)
            if game:
                _record(result, game, "owned")
    if len(result) != len(values):
        status = "partial"
    return status, list(result.values()), data.get("new_login") is True


def recent(row: StoreLibrary) -> bool:
    return bool(
        row.status in {"ready", "partial"}
        and row.refreshed_at
        and row.refreshed_at >= utcnow() - timedelta(days=1)
    )


async def logout_event(row: StoreLibrary):
    """Check a tiny logout event at point of use, even after sync completed."""
    if row.store in DIRECT_STORES and row.status != "signed_out":
        result = await asyncio.to_thread(_receipt, row, 512)
        if result and result[0] in ("signed_out", "login"):
            return result
    return None


def apply_snapshot(
    row: StoreLibrary, status: str, entries: list[dict], new_login: bool = False
):
    row.status = status
    if status == "signed_out" or new_login:
        row.games = []
        row.share_with_admin = False
        row.refreshed_at = None
    if status in ("ready", "partial"):
        unique = {v["ref"]: v for v in entries}
        if status == "partial":
            for old in row.games or []:
                unique.setdefault(old["ref"], {**old, "access": "unknown"})
        row.games = sorted(
            unique.values(), key=lambda g: (g["title"].casefold(), g["ref"])
        )
        row.refreshed_at = utcnow()


async def persist(db):
    try:
        await db.commit()
    except (IntegrityError, StaleDataError):
        await db.rollback()
        raise HTTPException(409, "library_changed") from None


async def refresh(db, user, permissions, store, request):
    profile = await require_profile(db, user, permissions, store)
    binding = launchers.binding_id(profile, BY_KEY[store])
    row = await db.get(StoreLibrary, (user.guid, store), populate_existing=True)
    if row is None:
        row = StoreLibrary(owner=user.guid, store=store, binding=binding)
        db.add(row)
    if row.binding != binding or await logout_event(row):
        apply_snapshot(row, "signed_out", [])
        row.binding = binding
        row.host = ""
    row.sync_id = uuid.uuid4()
    row.status = "pending"
    row.requested_at = utcnow()
    if store == "steam":
        if not request.steam_id or not request.key:
            raise HTTPException(422, "steam_credentials")
        # A new Steam account never inherits a previous share or a partial
        # snapshot. Store only an owner-scoped change marker.
        account = uuid.uuid5(user.guid, f"steam:{request.steam_id}")
        apply_snapshot(
            row,
            *await steam_library(request.steam_id, request.key.get_secret_value()),
            new_login=account != row.steam_account,
        )
        row.steam_account = account
    elif request.key or request.steam_id:
        raise HTTPException(422, "unexpected_credentials")
    await persist(db)
    return row.status


async def require_profile(db, user, permissions, store):
    if store in SUPPORTED and await launchers.permitted(db, user, permissions):
        profile = (await launchers.active_profiles(db)).get(store)
        if profile and launchers.has_inventory(profile, BY_KEY[store]):
            return profile
    raise HTTPException(404, "store_unavailable")


async def collect(db, user, permissions, store):
    profile = await require_profile(db, user, permissions, store)
    row = await db.get(StoreLibrary, (user.guid, store), populate_existing=True)
    if not row or row.binding != launchers.binding_id(profile, BY_KEY[store]):
        raise HTTPException(404, "store_unavailable")
    if row.status in OPEN and utcnow() - row.requested_at > MAX_AGE:
        row.status = "expired"
    elif store in DIRECT_STORES:
        result = await asyncio.to_thread(_receipt, row)
        if result and (row.status in OPEN or result[0] == "signed_out"):
            apply_snapshot(row, *result)
    await persist(db)
    return row.status


async def launcher_export(db, owner, profile):
    """The launcher receives a one-use receipt id only after a private sync request."""
    if profile.launcher not in DIRECT_STORES:
        return {}
    row = await db.get(StoreLibrary, (owner, profile.launcher), populate_existing=True)
    if not row or row.binding != launchers.binding_id(profile, BY_KEY[row.store]):
        return {}
    if row.status in OPEN and utcnow() - row.requested_at <= MAX_AGE:
        if event := await logout_event(row):
            apply_snapshot(row, *event)
            await persist(db)
            if row.status == "signed_out":
                return {}
        return {"STREAMARR_LAUNCHER_SYNC": str(row.sync_id)}
    if row.status != "signed_out":
        return {"STREAMARR_LAUNCHER_REVOKE": str(row.sync_id)}
    return {}


async def remember_host(db, owner, env, host):
    """Use the host that actually accepted the launch. Never create an opt-in."""
    store = (env or {}).get("STREAMARR_LAUNCHER")
    if not host or store not in SUPPORTED or not env.get("STREAMARR_LAUNCHER_BINDING"):
        return
    try:
        await db.execute(
            update(StoreLibrary)
            .where(
                StoreLibrary.owner == owner,
                StoreLibrary.store == store,
                StoreLibrary.binding == uuid.UUID(env["STREAMARR_LAUNCHER_BINDING"]),
                StoreLibrary.host != host,
            )
            .values(host=host)
        )
        await db.commit()
    except Exception:
        await db.rollback()
        # A monitoring failure must never orphan an already launched session.
        logger.warning("Unable to record the profile host for %s", store)


async def _matches(db, user, permissions, libraries):
    matches = {}
    if not libraries:
        return matches
    query = (
        select(
            GameBuild.source,
            GameBuild.product,
            GameBuild.host,
            GameBuild.edition,
            GameBuild.release,
            GameBuild.platform,
            GameBuild.components,
            GameBuild.plan["sharing"],
            MediaItem,
        )
        .join(MediaItem, GameBuild.game_guid == MediaItem.guid)
        .where(GameBuild.source.in_(libraries), GameBuild.phase == "published")
    )
    for (
        store,
        product,
        host,
        edition,
        release,
        platform,
        components,
        sharing,
        game,
    ) in await db.execute(query):
        if not can_discover_media(user, permissions, game):
            continue
        rules = sharing or {}
        separate = rules.get("requires_separate_installation", False)
        matches.setdefault((store, product), []).append(
            {
                "host": host,
                "edition": edition,
                "release": release,
                "platform": platform,
                "components": components,
                "game_guid": game.guid,
                "separate": separate,
                "assigned": not separate and str(user.guid) in rules.get("players", []),
            }
        )
    return matches


async def library_view(db, user, permissions, *, admin=False):
    if not await launchers.permitted(db, user, permissions):
        return []
    profiles = await launchers.active_profiles(db)
    query = select(StoreLibrary).where(StoreLibrary.owner == user.guid)
    if admin:
        query = query.where(StoreLibrary.share_with_admin)
    libraries = {row.store: row for row in await db.scalars(query)}
    output = []
    matches = await _matches(db, user, permissions, libraries)
    for name in sorted(SUPPORTED.intersection(profiles)):
        profile = profiles[name]
        launcher = BY_KEY[name]
        if not launchers.has_inventory(profile, launcher):
            continue
        binding = launchers.binding_id(profile, launcher)
        row = libraries.get(name)
        if row and row.binding != binding:
            row = None
        if row and (event := await logout_event(row)):
            apply_snapshot(row, *event)
            await persist(db)
        if admin and (not row or not row.share_with_admin):
            continue
        installed = (
            await launchers.installations(user, profile, launcher) if row else None
        )
        games = {item["ref"]: dict(item) for item in row.games} if row else {}
        for item in installed or ():
            entry = games.setdefault(
                item.ref, {"ref": item.ref, "title": item.title, "access": "unknown"}
            )
            entry["installed"] = True
            if not admin:
                entry["target"] = item.target(launcher, user.guid, binding)
        current = bool(row and recent(row))
        for ref, info in games.items():
            if not current:
                info["access"] = "unknown"
            info["builds"] = matches.get((name, ref), [])
            info.setdefault("installed", False if installed is not None else None)
        output.append(
            {
                "store": name,
                "title": launcher.title,
                "guid": launcher.guid,
                "status": "stale"
                if row and row.status in {"ready", "partial"} and not current
                else row.status
                if row
                else "disconnected",
                "host": row.host if row and row.host else None,
                "share_with_admin": row.share_with_admin if row else False,
                **({"revision": row.version} if row and not admin else {}),
                "refreshed_at": row.refreshed_at.replace(tzinfo=UTC)
                if row and row.refreshed_at
                else None,
                "games": sorted(games.values(), key=lambda g: g["title"].casefold()),
            }
        )
    return output


async def shared_libraries(db, user):
    permissions = await PermissionService(db).resolve_user_permissions(user.guid)
    return await library_view(db, user, permissions, admin=True)


async def collect_pending(db) -> int:
    """Finish opt-in requests even when opening the launcher navigates away from the dialog."""
    from streamarr.modules.users.models.user import User

    rows = (
        await db.execute(
            select(StoreLibrary.owner, StoreLibrary.store)
            .where(StoreLibrary.status.in_(OPEN), StoreLibrary.store.in_(DIRECT_STORES))
            .order_by(StoreLibrary.requested_at)
            .limit(100)
        )
    ).all()
    completed = 0
    for owner, store in rows:
        try:
            user = await db.get(User, owner, populate_existing=True)
            if user and user.is_active:
                permissions = await PermissionService(db).resolve_user_permissions(
                    owner
                )
                status = await collect(db, user, permissions, store)
                if status not in OPEN:
                    completed += 1
                continue
        except HTTPException as error:
            if error.status_code != 404:
                continue
        # A disabled store, changed binding or revoked permission invalidates this receipt.
        row = await db.get(StoreLibrary, (owner, store), populate_existing=True)
        if row and row.status in OPEN:
            row.status = "expired"
            row.share_with_admin = False
            await persist(db)
    return completed
