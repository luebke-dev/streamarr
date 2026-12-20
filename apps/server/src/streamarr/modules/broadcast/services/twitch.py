"""Twitch Helix and device grant. No secrets in URLs, exceptions or logs."""

import re
import time
import unicodedata

import httpx
from fastapi import HTTPException

from streamarr.modules.settings.services.store import SettingsService

SCOPES = "channel:read:stream_key channel:manage:broadcast"
SETTING = "twitch.client_id"


async def client_id(db):
    return await SettingsService(db).get(SETTING) or ""


async def request(method, path, *, account=None, data=None, params=None, payload=None):
    headers = {}
    if account:
        headers = {
            "Client-Id": account["client_id"],
            "Authorization": "Bearer " + account["access_token"],
        }
    base = (
        "https://id.twitch.tv/oauth2/"
        if path in ("device", "token", "validate", "revoke")
        else "https://api.twitch.tv/helix/"
    )
    try:
        async with httpx.AsyncClient(timeout=6, trust_env=False) as http:
            response = await http.request(
                method,
                base + path,
                headers=headers,
                data=data,
                params=params,
                json=payload,
            )
        if response.status_code == 401:
            raise HTTPException(409, "Reconnect Twitch")
        if path == "token" and response.status_code == 400:
            if response.json().get("message") == "authorization_pending":
                return None
            raise HTTPException(409, "Reconnect Twitch")
        response.raise_for_status()
        return response.json() if response.content else {}
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Twitch unavailable") from None


def tokens(cid, result):
    if not result or not set(SCOPES.split()).issubset(result.get("scope", [])):
        raise HTTPException(409, "Required Twitch scopes missing")
    return {
        "client_id": cid,
        "access_token": result["access_token"],
        "refresh_token": result["refresh_token"],
        "expires": time.time() + result["expires_in"],
    }


async def validate(account):
    auth = await request("GET", "validate", account=account)
    if (
        auth.get("client_id") != account["client_id"]
        or not auth.get("user_id")
        or not re.fullmatch("[a-zA-Z0-9_]{1,25}", auth.get("login", ""))
        or account.get("id", auth["user_id"]) != auth["user_id"]
        or not set(SCOPES.split()).issubset(auth.get("scopes") or [])
    ):
        raise HTTPException(409, "Reconnect Twitch")
    account.update(
        id=auth["user_id"], login=auth["login"].lower(), validated=time.time()
    )


async def link(cid, code):
    result = await request(
        "POST",
        "token",
        data={
            "client_id": cid,
            "device_code": code,
            "scopes": SCOPES,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        },
    )
    if result is None:
        return None
    account = tokens(cid, result)
    await validate(account)
    response = await request(
        "GET", "streams/key", account=account, params={"broadcaster_id": account["id"]}
    )
    key = response["data"][0]["stream_key"]
    if not re.fullmatch(r"live_[a-zA-Z0-9_-]{11,251}", key):
        raise HTTPException(502, "Unsupported stream key")
    account.update(key=key, automatic=True, tags=True)
    return account


async def renew(account):
    if account["expires"] < time.time() + 120:
        cid = account["client_id"]
        result = await request(
            "POST",
            "token",
            data={
                "client_id": cid,
                "grant_type": "refresh_token",
                "refresh_token": account["refresh_token"],
            },
        )
        account.update(tokens(cid, result), validated=0)
    if time.time() - account["validated"] >= 3500:
        await validate(account)
        return True
    return False


def game_tags(title, genres):
    tags = []
    for label in [title, *sorted(genres)]:
        clean = "".join(c for c in unicodedata.normalize("NFKC", label) if c.isalnum())
        if len(clean) > 25:
            clean = "".join(word[0] for word in re.findall(r"[^\W_]+", label))
        if 1 < len(clean) <= 25 and clean.casefold() not in {
            t.casefold() for t in tags
        }:
            tags.append(clean)
        if len(tags) == 10:
            break
    return tags


def category_names(title):
    """Prefer the exact spelling. Only change a standalone sequel number."""
    title = title.strip()
    yield title
    base, _, suffix = title.rpartition(" ")
    if not base:
        return
    for i, roman in enumerate(
        "II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX".split(),
        2,
    ):
        if suffix == str(i):
            yield f"{base} {roman}"
        elif suffix == roman:
            yield f"{base} {i}"


async def sync_game(account, game):
    changes = {}
    if account["automatic"]:
        changes["title"] = game.title.strip()[:140]
        igdb = next(
            (
                x.external_id
                for x in game.external_ids
                if x.provider == "igdb" and x.external_id.isdigit()
            ),
            None,
        )
        queries = [{"igdb_id": igdb}] if igdb else []
        queries.extend({"name": name} for name in category_names(game.title))
        for query in queries:
            games = (await request("GET", "games", account=account, params=query))[
                "data"
            ]
            matches = [
                g
                for g in games
                if (
                    g.get("igdb_id") == igdb
                    if "igdb_id" in query
                    else g["name"].casefold() == query["name"].casefold()
                )
            ]
            if len(matches) > 1:
                break
            if len(matches) == 1:
                changes["game_id"] = matches[0]["id"]
                break
    if account["tags"]:
        tags = game_tags(game.title, [g.name for g in game.genres])
        if tags:
            changes["tags"] = tags
    if changes:
        await request(
            "PATCH",
            "channels",
            account=account,
            params={"broadcaster_id": account["id"]},
            payload=changes,
        )


async def channel_info(account):
    live = (
        await request(
            "GET", "streams", account=account, params={"user_id": account["id"]}
        )
    )["data"]
    info = (
        live
        or (
            await request(
                "GET",
                "channels",
                account=account,
                params={"broadcaster_id": account["id"]},
            )
        )["data"]
    )
    data = info[0] if info else {}
    return {
        "title": data.get("title", ""),
        "category": data.get("game_name", ""),
        "tags": data.get("tags", []),
        "started_at": data.get("started_at") if live else None,
        "viewers": data.get("viewer_count") if live else None,
    }


async def lookup_login(db, key):
    """Best-effort legacy lookup. Only send the numeric ID to Helix."""
    from streamarr.modules.settings.services.store import get_igdb_credentials

    match = re.fullmatch(r"live_([0-9]{1,20})_[a-zA-Z0-9_-]+", key)
    if not match:
        return ""
    cid, secret = await get_igdb_credentials(db)
    if not cid or not secret:
        return ""
    try:
        token = await request(
            "POST",
            "token",
            data={
                "client_id": cid,
                "client_secret": secret,
                "grant_type": "client_credentials",
            },
        )
        if not token:
            return ""
        user_id = match[1]
        data = await request(
            "GET",
            "users",
            account={"client_id": cid, "access_token": token["access_token"]},
            params={"id": user_id},
        )
        for user in data["data"]:
            if user.get("id") == user_id and re.fullmatch(
                "[a-z0-9_]{1,25}", user.get("login", "")
            ):
                return user["login"]
    except (HTTPException, KeyError, TypeError):
        pass
    return ""
