"""Per-player game saves. The client can name a version, never a profile or path."""

import asyncio
import re
from typing import Annotated, Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from streamarr.infrastructure.http.http import get_pinned_async_client
from streamarr.modules.computing.services import runners


class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["status", "backup"]


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["settings"]
    keep: int = Field(ge=2, le=30)
    automatic: bool


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: str = Field(pattern=r"^[0-9]{19}$")


class Preview(Selection):
    action: Literal["preview"]


class Restore(Selection):
    action: Literal["restore"]
    confirmed: bool
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


Command = Annotated[
    Operation | Settings | Preview | Restore, Field(discriminator="action")
]


def target(game, config: dict) -> dict:
    """Use only the resolved launcher and catalogue metadata, never a caller's flags."""
    profile = config.get("launcher_binding")
    store = profile.launcher if profile else None
    env = config.get("app_env") or {}
    steam_id = None
    if store == "steam":
        data = (game.extra_data or {}).get("coordinator") or {}
        ref = str(data.get("app_ref") or "")
        if not ref:
            match = re.search(
                r"(?:-applaunch\s+|steam://rungameid/)([0-9]{1,10})\b",
                env.get("STEAM_STARTUP_FLAGS", ""),
            )
            ref = match[1] if match else ""
        if re.fullmatch(r"[0-9]{1,10}", ref) and 0 < int(ref) <= 4294967295:
            steam_id = int(ref)
    storage = (
        config.get("save_storage")
        if not store and config.get("state_scope") == "game"
        else None
    )
    return {
        **(storage or {}),
        "store": store,
        **(
            {"ge_proton": True}
            if not store and env.get("STREAMARR_GE_PROTON") == "1"
            else {}
        ),
        "title": game.original_title or game.title,
        "steam_id": steam_id,
    }


async def _host(db, required: str | None) -> runners.Host:
    # Capacity limits apply to new streams. A parked game may occupy the
    # last GPU slot while its owner is checking status or changing retention.
    nodes = [
        n
        for n in await runners.hosts(db)
        if "gaming" in n.policy.roles
        and n.secret
        and (required is None or n.id == required)
    ]
    samples = await asyncio.gather(*(n.sample() for n in nodes))
    for node, cap in zip(nodes, samples, strict=True):
        if cap and "gaming" in cap.roles:
            return node
    raise runners.Unavailable("No online gaming host")


async def request(
    db,
    owner: str,
    game: str,
    app: str,
    metadata: dict,
    command: Command,
    *,
    host: str | None = None,
) -> dict:
    """Use one signed request on shared storage. Never replay a write on failover."""
    if isinstance(command, Restore) and not command.confirmed:
        raise HTTPException(422, "confirmation")
    try:
        node = await _host(db, host)
        client = await get_pinned_async_client(node.url, runner=True)
        response = await client.post(
            f"{node.url}/api/game-saves",
            headers=node.headers(owner, scope=f"coordinator:saves:{game}"),
            json={"game": game, "app": app, "target": metadata, **command.model_dump()},
            follow_redirects=False,
            timeout=httpx.Timeout(170, connect=3),
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or not (
            "error" in payload or "versions" in payload
        ):
            raise ValueError("Invalid game save response")
        return payload
    except (httpx.HTTPError, runners.Unavailable, ValueError) as exc:
        raise HTTPException(503, "unavailable") from exc
