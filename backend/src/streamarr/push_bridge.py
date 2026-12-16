"""Standalone, content-free Android wake bridge. No access to Streamarr databases."""

import asyncio
import hashlib
import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import redis.asyncio as redis
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from jose import jwt
from pydantic import BaseModel, ConfigDict, Field

DAILY_LIMIT = 500
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"


class Wake(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=32, max_length=4096, pattern=r"^[a-zA-Z0-9_:.-]+$")


class Firebase:
    def __init__(self, account: dict, client: httpx.AsyncClient):
        self.client = client
        self.account = account
        self.lock = asyncio.Lock()
        self.access = ""
        self.expires = 0.0

    async def authorize(self) -> str:
        async with self.lock:
            if time.monotonic() < self.expires:
                return self.access
            now = int(time.time())
            assertion = jwt.encode(
                {
                    "iss": self.account["client_email"],
                    "scope": SCOPE,
                    "aud": GOOGLE_TOKEN,
                    "iat": now,
                    "exp": now + 3600,
                },
                self.account["private_key"],
                algorithm="RS256",
            )
            response = await self.client.post(
                GOOGLE_TOKEN,
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
            )
            response.raise_for_status()
            credentials = response.json()
            self.access = credentials["access_token"]
            self.expires = time.monotonic() + int(credentials["expires_in"]) - 120
            return self.access

    async def send(self, token: str) -> int:
        project = self.account["project_id"]
        endpoint = f"https://fcm.googleapis.com/v1/projects/{project}/messages:send"
        response = await self.client.post(
            endpoint,
            headers={"Authorization": "Bearer " + await self.authorize()},
            json={
                "message": {
                    "token": token,
                    "data": {"event": "game_sessions"},
                    "android": {
                        "priority": "high",
                        "ttl": "300s",
                        "collapse_key": "game_sessions",
                    },
                }
            },
        )
        if response.status_code == 200:
            return 204
        if response.status_code == 401:
            self.expires = 0
        if response.status_code == 404 and any(
            detail.get("errorCode") == "UNREGISTERED"
            for detail in response.json().get("error", {}).get("details", [])
        ):
            return 410
        return 503


@asynccontextmanager
async def lifespan(app: FastAPI):
    account = json.loads(Path(os.environ["GOOGLE_APPLICATION_CREDENTIALS"]).read_text())
    async with (
        redis.from_url(os.environ["REDIS_URL"]) as store,
        httpx.AsyncClient(timeout=4) as client,
    ):
        app.state.store = store
        app.state.firebase = Firebase(account, client)
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(RequestValidationError)
async def invalid(_request: Request, _exc: RequestValidationError):
    # FastAPI's default validation response includes the submitted token.
    return Response(status_code=422)


@app.get("/health")
async def health(request: Request):
    await request.app.state.store.ping()
    return Response(status_code=204)


async def _limit(store, key: str, maximum: int):
    async with store.pipeline() as pipe:
        pipe.incr(key)
        pipe.expire(key, 60, nx=True)
        count, _ = await pipe.execute()
    if count > maximum:
        raise HTTPException(429, "Retry later", headers={"Retry-After": "60"})


def _utc_window() -> tuple[int, int]:
    day, elapsed = divmod(int(time.time()), 86400)
    return day, 86400 - elapsed


async def _reserve(store, device: str) -> str:
    day, remaining = _utc_window()
    key = f"daily:{day}:{device}"
    async with store.pipeline() as pipe:
        pipe.incr(key)
        pipe.expire(key, remaining + 60, nx=True)
        count, _ = await pipe.execute()
    if count > DAILY_LIMIT:
        await store.decr(key)
        raise HTTPException(
            429, "Daily limit reached", headers={"Retry-After": str(remaining)}
        )
    return key


@app.post("/push/v1/wake", status_code=204)
@app.post("/v1/wake", status_code=204)
async def wake(body: Wake, request: Request):
    store = request.app.state.store
    ip = request.client.host if request.client else "unknown"
    await _limit(store, "ip:" + ip, 120)
    device = hashlib.sha256(body.token.encode()).hexdigest()
    await _limit(store, "device:" + device, 12)
    reservation = await _reserve(store, device)
    status = 503
    try:
        status = await request.app.state.firebase.send(body.token)
    except (httpx.HTTPError, KeyError, ValueError):
        status = 503
    finally:
        if status != 204:
            await store.decr(reservation)
    return Response(status_code=status)
