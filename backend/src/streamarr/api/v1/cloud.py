"""Local administrator controls for Streamarr Cloud."""

import os
import time
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from streamarr.api.dependencies import CurrentSuperuser
from streamarr.services import cloud

router = APIRouter()


class Command(BaseModel):
    action: Literal["start", "activate", "disconnect", "enable", "disable"]
    approval: str = Field(default="", max_length=128)


async def remote(private, action, approval=""):
    try:
        return await cloud.request(private, action, approval)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        raise HTTPException(
            status if status in (409, 507) else 502, "Cloud request rejected"
        ) from exc
    except (httpx.HTTPError, ValueError, OSError) as exc:
        raise HTTPException(503, "Cloud unavailable") from exc


@router.get("")
async def status(current_user: CurrentSuperuser, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if not os.getenv("STREAMARR_CLOUD_URL"):
        return {"configured": False}
    endpoint = cloud.origin()
    private = cloud.key()
    if not private:
        return {"configured": True, "endpoint": endpoint, "connected": False}
    local = {
        "configured": True,
        "endpoint": endpoint,
        "fingerprint": cloud.fingerprint(private),
        "relay": cloud.relay_enabled(private),
    }
    start = time.monotonic()
    try:
        result = await remote(private, "status")
    except HTTPException:
        return {**local, "offline": True}
    local["api_ms"] = round((time.monotonic() - start) * 1000)
    local["checked_at"] = int(time.time())
    if result.get("connected"):
        return {
            **local,
            "connected": True,
            "email": result.get("email"),
            "plan": result.get("plan"),
        }
    return {
        **local,
        "connected": False,
        "url": f"{cloud.origin()}/connect?key={cloud.public(private)}",
        "approval": result.get("approval"),
        "email": result.get("email"),
    }


@router.get("/usage")
async def usage(current_user: CurrentSuperuser, response: Response):
    response.headers["Cache-Control"] = "no-store"
    private = cloud.key()
    if not private:
        raise HTTPException(409, "Server not linked")
    return await remote(private, "usage")


@router.post("")
async def change(body: Command, current_user: CurrentSuperuser, response: Response):
    response.headers["Cache-Control"] = "no-store"
    cloud.origin()
    private = cloud.key(create=body.action == "start")
    if not private:
        raise HTTPException(409, "No installation identity")
    if body.action == "activate":
        if not body.approval:
            raise HTTPException(400, "Missing confirmation")
        await remote(private, "activate", body.approval)
    elif body.action == "disconnect":
        cloud.set_relay(private, False)
        await remote(private, "disconnect")
        (cloud.directory() / "identity").unlink(missing_ok=True)
    elif body.action == "enable":
        if not (await remote(private, "status")).get("connected"):
            raise HTTPException(409, "Server not linked")
        cloud.set_relay(private, True)
    elif body.action == "disable":
        cloud.set_relay(private, False)
    return await status(current_user, response)
