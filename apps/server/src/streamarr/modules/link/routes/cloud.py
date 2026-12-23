"""Administrator controls for Streamarr Link."""

import asyncio
import os
import time
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr

from streamarr.api.dependencies import CurrentSuperuser
from streamarr.modules.auth.security.dependencies import can_manage_link_administration
from streamarr.modules.link.services import cloud, link_backup, link_remote

router = APIRouter()


class Command(BaseModel):
    action: Literal[
        "start",
        "activate",
        "disconnect",
        "enable",
        "disable",
        "remote-enable",
        "remote-disable",
        "admin-enable",
        "admin-disable",
    ]
    approval: str = Field(default="", max_length=128)


async def remote(private, action, approval=""):
    try:
        return await cloud.request(private, action, approval)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        raise HTTPException(
            409 if status == 409 else 502, "Cloud request rejected"
        ) from exc
    except (httpx.HTTPError, ValueError, OSError) as exc:
        raise HTTPException(503, "Cloud unavailable") from exc


@router.get("")
async def status(current_user: CurrentSuperuser, response: Response, request: Request):
    return await _cloud_status(response, request)


async def _cloud_status(response: Response, request: Request):
    response.headers["Cache-Control"] = "no-store"
    endpoint = cloud.origin()
    service = {
        "configured": True,
        "endpoint": endpoint,
        "account_url": cloud.account_url(endpoint),
    }
    private = cloud.key()
    if not private:
        return {**service, "connected": False}
    local = {
        **service,
        "fingerprint": cloud.fingerprint(private),
        "relay": cloud.relay_enabled(private),
        "remote_enabled": bool(link_remote.enabled(private)),
        "administration_enabled": link_remote.administration_enabled(private),
        "can_manage_administration": can_manage_link_administration(request),
        "remote_online": link_remote.online(private),
        "gateway": link_remote.gateway_configured(),
        "daily": link_backup.schedule_path(private).is_file(),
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
            "tier": result.get("tier"),
            "relay_allowed": result.get("relay_allowed") is True,
            "limit_bytes": result.get("limit_bytes"),
            "used_bytes": result.get("used_bytes"),
            "billing_url": cloud.account_url(endpoint, "billing")
            if result.get("billing") is True
            else None,
            "host": (result.get("remote") or {}).get("host"),
            "backups": result.get("backups", False),
        }
    return {
        **local,
        "connected": False,
        "url": f"{cloud.account_url(endpoint, 'connect')}?key={cloud.public(private)}",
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


async def _change_administration(request: Request, private, allow: bool) -> None:
    if not can_manage_link_administration(request):
        raise HTTPException(403, "Change Link administration on your local network")
    try:
        await asyncio.to_thread(link_remote.set_administration, private, allow)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(409, "Enable remote access first") from exc
    except OSError as exc:
        raise HTTPException(503, "Unable to update Link administration") from exc


@router.post("")
async def change(
    body: Command,
    current_user: CurrentSuperuser,
    response: Response,
    request: Request,
):
    response.headers["Cache-Control"] = "no-store"
    cloud.origin()
    private = cloud.key(create=body.action == "start")
    if not private:
        raise HTTPException(409, "No installation identity")
    if body.action in {"admin-enable", "admin-disable"}:
        await _change_administration(request, private, body.action == "admin-enable")
    elif body.action == "activate":
        if not body.approval:
            raise HTTPException(400, "Missing confirmation")
        await remote(private, "activate", body.approval)
    elif body.action == "disconnect":
        link_remote.disable(private)
        link_backup.schedule(private, None)
        cloud.set_relay(private, False)
        await remote(private, "disconnect")
        (cloud.directory() / "identity").unlink(missing_ok=True)
    elif body.action == "remote-disable":
        link_remote.disable(private)
    elif body.action in {"remote-enable", "enable"}:
        info = await remote(private, "status")
        if not info.get("connected"):
            raise HTTPException(409, "Server not linked")
        if info.get("relay_allowed") is not True:
            raise HTTPException(409, "Link relay is unavailable for this month")
        if body.action == "enable":
            cloud.set_relay(private, True)
        elif not info.get("remote") or not link_remote.gateway_configured():
            raise HTTPException(409, "Link gateway not configured")
        else:
            try:
                await link_remote.enable(private, info["remote"])
            except (ValueError, OSError, KeyError, TypeError) as exc:
                raise HTTPException(
                    503, "Check gateway and remote access policy"
                ) from exc
    elif body.action == "disable":
        cloud.set_relay(private, False)
    return await _cloud_status(response, request)


@router.get("/certificate", include_in_schema=False)
async def permit_certificate(domain: str):
    """Caddy on-demand TLS permission check. Never authorize a wildcard."""
    if link_remote.gateway_configured() and (private := cloud.key()):
        data = link_remote.enabled(private)
        if data and domain == data["host"] and await link_remote.allowed():
            return Response(status_code=204)
    raise HTTPException(403, "Unassigned hostname")


class SnapshotCommand(BaseModel):
    action: Literal["key", "list", "create", "delete", "recover", "daily", "stop"]
    key: SecretStr = SecretStr("")
    id: UUID | None = None


@router.post("/backups")
async def snapshots(
    body: SnapshotCommand,
    current_user: CurrentSuperuser,
    response: Response,
):
    response.headers["Cache-Control"] = "no-store"
    private = cloud.key()
    if not private:
        raise HTTPException(409, "No installation identity")
    action = body.action
    if action == "key":
        return {"key": cloud.encode(os.urandom(32))}
    if action == "stop":
        link_backup.schedule(private, None)
        return {"daily": False}
    if action == "list":
        return await remote(private, "backup-list")
    key = body.key.get_secret_value()
    try:
        if action in ("create", "daily"):
            if (await remote(private, "status")).get("backups") is not True:
                raise HTTPException(403, "Link backups are not enabled for this plan")
            result = await link_backup.create(private, key)
            if action == "daily":
                link_backup.schedule(private, key)
            return result
        if not body.id:
            raise HTTPException(400, "Missing backup ID")
        uid = str(body.id)
        if action == "delete":
            return await remote(private, "backup-delete", uid)
        return await link_backup.recover(private, key, uid)
    except FileExistsError as exc:
        raise HTTPException(409, "This archive is already staged") from exc
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(400, "Invalid key, archive or size") from exc
    except (httpx.HTTPError, OSError, RuntimeError) as exc:
        raise HTTPException(503, "Backup unavailable") from exc
