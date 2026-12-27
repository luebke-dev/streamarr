"""One-time approvals shared by MCP authorization code and HA device grants."""

import hmac
import re
import secrets
from datetime import UTC, datetime
from urllib.parse import urlencode
from uuid import UUID

from authlib.oauth2.rfc7636 import create_s256_code_challenge
from fastapi import HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.infrastructure.cache.redis_client import get_redis
from streamarr.modules.auth.security.api_key_utils import hash_api_key
from streamarr.modules.auth.security.dependencies import require_mcp_access
from streamarr.modules.integrations.services import tokens
from streamarr.modules.integrations.services.scopes import (
    ACTIVITY,
    CATALOG,
    HOME_ASSISTANT,
    MCP,
    PERSONAL,
    OAuthError,
    capabilities,
    issuer,
    validate_scopes,
)
from streamarr.modules.users.models.user import User

APPROVAL_TTL = 600
CODE_TTL = 90
INTERVAL = 5
DEVICE_ALPHABET = "BCDFGHJKLMNPQRSTVWXYZ23456789"
LOOPBACK = re.compile(
    r"http://(?:127\.0\.0\.1|\[::1\]|localhost):([1-9][0-9]{0,4})(?:/[A-Za-z0-9._~/-]*)?"
)
PKCE = re.compile(r"[A-Za-z0-9._~-]{43,128}")
CHALLENGE = re.compile(r"[\w-]{43}", re.ASCII)


class Client(BaseModel):
    name: str
    redirects: list[str]


class Approval(BaseModel):
    name: str
    client_id: str
    target: str
    origin: str
    scopes: list[str]
    required: list[str]
    redirect_uri: str | None = None
    state: str | None = None
    challenge: str | None = None
    device_key: str | None = None
    user_code: str | None = None


class Decision(BaseModel):
    name: str
    client_id: str
    target: str
    origin: str
    scopes: list[str]
    user_guid: UUID
    approved_at: datetime
    redirect_uri: str | None = None
    challenge: str | None = None


def key(kind: str, raw: str) -> str:
    return f"oauth:{kind}:{hash_api_key(raw)}"


def _check_resource(params: dict[str, str], target: str, origin: str) -> None:
    # The MCP client must identify the resource on both legs of a PKCE flow.
    # The fixed device client is bound to the personal API at registration.
    resource = params.get("resource")
    if (target == MCP or resource is not None) and resource != origin + target:
        raise OAuthError("invalid_target")


def _scope(target: str, params: dict[str, str], required: list[str]) -> list[str]:
    _check_resource(params, target, issuer())
    allowed = capabilities(target)
    requested = set(params["scope"].split()) if params.get("scope") else set(allowed)
    requested.add(CATALOG)
    if not set(required).issubset(requested) or not validate_scopes(target, requested):
        raise OAuthError("invalid_scope")
    return [scope for scope in allowed if scope in requested]


def valid_redirect(uri: str) -> bool:
    # Only public, native clients. Never dereference a client-controlled URL.
    match = LOOPBACK.fullmatch(uri)
    return bool(match and int(match.group(1)) <= 65535 and len(uri) <= 512)


async def register(data: dict) -> dict:
    name = data.get("client_name", "MCP client")
    redirects = data.get("redirect_uris")
    if (
        not isinstance(redirects, list)
        or not 1 <= len(redirects) <= 5
        or not all(isinstance(uri, str) and valid_redirect(uri) for uri in redirects)
    ):
        raise OAuthError("invalid_redirect_uri")
    if (
        data.get("token_endpoint_auth_method", "none") != "none"
        or not isinstance(name, str)
        or not name.strip()
        or not name.isprintable()
        or len(name) > 100
    ):
        raise OAuthError("invalid_client_metadata")
    client = Client(name=name.strip(), redirects=redirects)
    client_id = "mcp_" + secrets.token_urlsafe(24)
    store = await get_redis()
    await store.set(key("client", client_id), client.model_dump_json(), ex=90 * 86400)
    return {
        "client_id": client_id,
        "client_name": client.name,
        "redirect_uris": redirects,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        "client_id_issued_at": int(datetime.now(UTC).timestamp()),
    }


def _url(handle: str | None = None) -> str:
    path = issuer() + "/integrations/authorize"
    return path if not handle else path + "?" + urlencode({"request": handle})


async def begin_browser(params: dict[str, str]) -> str:
    store = await get_redis()
    client_id = params.get("client_id", "")
    raw = await store.get(key("client", client_id))
    if not raw:
        raise OAuthError("invalid_client")
    client = Client.model_validate_json(raw)
    redirect = params.get("redirect_uri", "")
    challenge = params.get("code_challenge", "")
    if (
        redirect not in client.redirects
        or not valid_redirect(redirect)
        or params.get("response_type") != "code"
        or params.get("code_challenge_method") != "S256"
        or not CHALLENGE.fullmatch(challenge)
        or len(params.get("state", "")) > 1024
    ):
        raise OAuthError()
    approval = Approval(
        name=client.name,
        client_id=client_id,
        target=MCP,
        origin=issuer(),
        scopes=_scope(MCP, params, [CATALOG]),
        required=[CATALOG],
        redirect_uri=redirect,
        challenge=challenge,
        state=params.get("state"),
    )
    handle = secrets.token_urlsafe(32)
    await store.set(key("pending", handle), approval.model_dump_json(), ex=APPROVAL_TTL)
    return _url(handle)


async def begin_device(params: dict[str, str]) -> dict:
    if params.get("client_id") != HOME_ASSISTANT:
        raise OAuthError("invalid_client")
    required = [CATALOG, ACTIVITY]
    scopes = _scope(PERSONAL, params, required)
    device_code = secrets.token_urlsafe(32)
    device_key = key("device", device_code)
    store = await get_redis()
    for _ in range(3):
        code = "".join(secrets.choice(DEVICE_ALPHABET) for _ in range(8))
        user_code = code[:4] + "-" + code[4:]
        approval = Approval(
            name="Home Assistant",
            client_id=HOME_ASSISTANT,
            target=PERSONAL,
            origin=issuer(),
            scopes=scopes,
            required=required,
            device_key=device_key,
            user_code=user_code,
        )
        if await store.set(
            key("pending", user_code),
            approval.model_dump_json(),
            ex=APPROVAL_TTL,
            nx=True,
        ):
            await store.set(device_key, "pending", ex=APPROVAL_TTL)
            return {
                "device_code": device_code,
                "user_code": user_code,
                "verification_uri": _url(),
                "verification_uri_complete": _url(user_code),
                "expires_in": APPROVAL_TTL,
                "interval": INTERVAL,
            }
    raise OAuthError("temporarily_unavailable", 503)


async def pending(db: AsyncSession, user: User, handle: str) -> Approval:
    stored = await (await get_redis()).get(key("pending", handle))
    if not stored:
        raise HTTPException(410, "Approval unavailable or expired")
    approval = Approval.model_validate_json(stored)
    if approval.origin != issuer():
        raise HTTPException(410, "Server URL changed")
    if approval.target == MCP:
        await require_mcp_access(db, user)
    return approval


async def decide(
    db: AsyncSession,
    user: User,
    handle: str,
    scopes: list[str],
    approve: bool,
) -> str | None:
    approval = await pending(db, user, handle)
    selected = set(scopes)
    if approve and (
        not set(approval.required) <= selected <= set(approval.scopes)
        or not validate_scopes(approval.target, selected)
    ):
        raise HTTPException(400, "Invalid permissions")
    decision = Decision(
        name=approval.name,
        client_id=approval.client_id,
        target=approval.target,
        origin=approval.origin,
        scopes=sorted(selected),
        user_guid=user.guid,
        approved_at=datetime.now(UTC),
        redirect_uri=approval.redirect_uri,
        challenge=approval.challenge,
    )
    store = await get_redis()
    # Claim the request once. A second browser cannot replace the decision.
    claimed = await store.getdel(key("pending", handle))
    if not claimed or Approval.model_validate_json(claimed) != approval:
        raise HTTPException(410, "Approval already handled")
    if approval.device_key:
        saved = await store.set(
            approval.device_key,
            decision.model_dump_json() if approve else "denied",
            xx=True,
            keepttl=True,
        )
        if not saved:
            raise HTTPException(410, "Device code expired")
        return None
    if not approval.redirect_uri or not valid_redirect(approval.redirect_uri):
        raise HTTPException(400, "Invalid callback")
    result = {"iss": approval.origin}
    if approval.state is not None:
        result["state"] = approval.state
    if approve:
        result["code"] = secrets.token_urlsafe(32)
        await store.set(
            key("code", result["code"]), decision.model_dump_json(), ex=CODE_TTL
        )
    else:
        result["error"] = "access_denied"
    return approval.redirect_uri + "?" + urlencode(result)


async def _device_decision(params: dict[str, str]) -> Decision:
    if params.get("client_id") != HOME_ASSISTANT:
        raise OAuthError("invalid_client")
    store = await get_redis()
    device_key = key("device", params.get("device_code", ""))
    raw = await store.get(device_key)
    if raw == "pending":
        if not await store.set(device_key + ":poll", "1", nx=True, ex=INTERVAL):
            raise OAuthError("slow_down")
        raise OAuthError("authorization_pending")
    raw = await store.getdel(device_key)
    if not raw:
        raise OAuthError("expired_token")
    if raw == "denied":
        raise OAuthError("access_denied")
    return Decision.model_validate_json(raw)


async def _browser_decision(params: dict[str, str]) -> Decision:
    verifier = params.get("code_verifier", "")
    store = await get_redis()
    raw = await store.getdel(key("code", params.get("code", "")))
    if not raw or not PKCE.fullmatch(verifier):
        raise OAuthError("invalid_grant")
    decision = Decision.model_validate_json(raw)
    if params.get("redirect_uri") != decision.redirect_uri or not hmac.compare_digest(
        create_s256_code_challenge(verifier), decision.challenge or ""
    ):
        raise OAuthError("invalid_grant")
    return decision


async def exchange(
    db: AsyncSession, request: Request, params: dict[str, str], *, device: bool
) -> dict:
    decision = await (_device_decision(params) if device else _browser_decision(params))
    if decision.client_id != params.get("client_id") or decision.origin != issuer():
        raise OAuthError("invalid_grant")
    _check_resource(params, decision.target, decision.origin)
    return await tokens.issue(
        db,
        request,
        user_guid=decision.user_guid,
        approved_at=decision.approved_at,
        name=decision.name,
        client_id=decision.client_id,
        scopes=decision.scopes,
        target=decision.target,
    )
