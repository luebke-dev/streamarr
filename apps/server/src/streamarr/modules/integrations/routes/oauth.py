"""Public OAuth discovery and token exchange. Consent requires a Streamarr session."""

import json
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from streamarr.api.dependencies import DatabaseSession
from streamarr.api.rate_limit import rate_limit
from streamarr.modules.integrations.services import flows, tokens
from streamarr.modules.integrations.services.scopes import (
    API_SCOPES,
    DEVICE_GRANT,
    MCP,
    MCP_SCOPES,
    OAuthError,
    issuer,
)

router = APIRouter(dependencies=[Depends(issuer)], include_in_schema=False)
_PRIVATE = {
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Referrer-Policy": "no-referrer",
}
_MAX_BODY = 16384
_new = rate_limit(scope="integrations-new", max_calls=20, window_seconds=60)
_exchange = rate_limit(scope="integrations-exchange", max_calls=90, window_seconds=60)


async def error_response(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, OAuthError):
        raise exc
    return JSONResponse({"error": exc.error}, status_code=exc.status, headers=_PRIVATE)


@router.get("/.well-known/oauth-protected-resource/api/mcp")
@router.get("/.well-known/oauth-protected-resource")
async def protected_resource():
    return {
        "resource": issuer() + MCP,
        "authorization_servers": [issuer()],
        "bearer_methods_supported": ["header"],
        "scopes_supported": MCP_SCOPES,
        "resource_name": "Streamarr MCP",
    }


@router.get("/.well-known/oauth-authorization-server")
async def metadata():
    base = issuer() + "/api/oauth/"
    return {
        "issuer": issuer(),
        "authorization_endpoint": base + "authorize",
        "device_authorization_endpoint": base + "device",
        "registration_endpoint": base + "register",
        "token_endpoint": base + "token",
        "revocation_endpoint": base + "revoke",
        "authorization_response_iss_parameter_supported": True,
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token", DEVICE_GRANT],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
        "scopes_supported": sorted(set(MCP_SCOPES) | set(API_SCOPES)),
    }


async def _body(request: Request, *, json_body: bool = False) -> dict:
    content_type = (
        "application/json" if json_body else "application/x-www-form-urlencoded"
    )
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != content_type
    ):
        raise OAuthError()
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > _MAX_BODY:
            raise OAuthError()
        data.extend(chunk)
    try:
        if json_body:
            payload = json.loads(data)
            if not isinstance(payload, dict):
                raise OAuthError()
            return payload
        fields = parse_qsl(data.decode(), keep_blank_values=True, max_num_fields=32)
        if len(fields) != len(dict(fields)):
            raise OAuthError()
        return dict(fields)
    except (ValueError, RecursionError):
        raise OAuthError() from None


@router.post("/api/oauth/register", dependencies=[Depends(_new)])
async def register(request: Request):
    client = await flows.register(await _body(request, json_body=True))
    return JSONResponse(client, status_code=201, headers=_PRIVATE)


@router.get("/api/oauth/authorize", dependencies=[Depends(_new)])
async def authorize(request: Request):
    params = request.query_params
    if len(params.multi_items()) != len(params):
        raise OAuthError()
    uri = await flows.begin_browser(dict(params))
    return RedirectResponse(uri, status_code=303, headers=_PRIVATE)


@router.post("/api/oauth/device", dependencies=[Depends(_new)])
async def device(request: Request):
    return JSONResponse(
        await flows.begin_device(await _body(request)), headers=_PRIVATE
    )


@router.post("/api/oauth/token", dependencies=[Depends(_exchange)])
async def token(request: Request, db: DatabaseSession):
    params = await _body(request)
    kind = params.get("grant_type")
    if not params.get("client_id") or request.headers.get("authorization"):
        raise OAuthError("invalid_client")
    try:
        if kind == "refresh_token":
            result = await tokens.rotate(
                db,
                request,
                params.get("refresh_token", ""),
                params["client_id"],
                params.get("resource"),
                params.get("scope"),
            )
        elif kind in {"authorization_code", DEVICE_GRANT}:
            result = await flows.exchange(
                db, request, params, device=kind == DEVICE_GRANT
            )
        else:
            raise OAuthError("unsupported_grant_type")
    except HTTPException as exc:
        if exc.status_code == 403:
            raise OAuthError("access_denied") from None
        raise
    return JSONResponse(result, headers=_PRIVATE)


@router.post("/api/oauth/revoke", dependencies=[Depends(_exchange)])
async def revoke(request: Request, db: DatabaseSession):
    params = await _body(request)
    if not params.get("client_id") or not params.get("token"):
        raise OAuthError()
    await tokens.revoke_token(db, params["token"], params["client_id"])
    return Response(status_code=200, headers=_PRIVATE)
