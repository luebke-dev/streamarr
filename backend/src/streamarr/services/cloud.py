"""Outbound-only installation identity. No credentials in general settings or exports."""

import asyncio
import base64
import hashlib
import json
import logging
import os
import ssl
import tempfile
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import HTTPException

logger = logging.getLogger(__name__)


def encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def origin() -> str:
    url = os.environ.get("STREAMARR_CLOUD_URL", "").rstrip("/")
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.path
        or parts.query
        or parts.fragment
    ):
        raise HTTPException(503, "Configure STREAMARR_CLOUD_URL with an HTTPS origin")
    return url


def directory() -> Path:
    return Path(os.environ.get("STREAMARR_CLOUD_DIR", "/state/cloud"))


def key(create=False) -> Ed25519PrivateKey | None:
    path = directory() / "identity"
    if create:
        directory().mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=directory()) as tmp:
            tmp.write(Ed25519PrivateKey.generate().private_bytes_raw())
            tmp.flush()
            os.fsync(tmp.fileno())
            try:
                os.link(tmp.name, path)
            except FileExistsError:
                pass
    try:
        return Ed25519PrivateKey.from_private_bytes(path.read_bytes())
    except FileNotFoundError:
        return None


def public(private: Ed25519PrivateKey) -> str:
    return encode(private.public_key().public_bytes_raw())


def fingerprint(private: Ed25519PrivateKey) -> str:
    return encode(hashlib.sha256(public(private).encode()).digest())[:16]


def relay_enabled(private: Ed25519PrivateKey) -> bool:
    return (directory() / public(private)).is_file()


def set_relay(private: Ed25519PrivateKey, enabled: bool):
    path = directory() / public(private)
    if enabled:
        path.touch(mode=0o600)
    else:
        path.unlink(missing_ok=True)


def sign(private: Ed25519PrivateKey, action: str, approval: str = "") -> dict:
    timestamp = int(time.time())
    ident = public(private)
    nonce = encode(os.urandom(16))
    message = f"streamarr-cloud-v1\n{action}\n{ident}\n{timestamp}\n{nonce}\n{approval}"
    proof = {
        "timestamp": timestamp,
        "nonce": nonce,
        "key": ident,
        "signature": encode(private.sign(message.encode())),
        "approval": approval,
    }
    return proof


def client(timeout=3):
    ca = os.environ.get("STREAMARR_CLOUD_CA_FILE")
    return httpx.AsyncClient(
        timeout=timeout,
        verify=ssl.create_default_context(cafile=ca) if ca else True,
        trust_env=False,
    )


async def request(
    private: Ed25519PrivateKey, action: str, approval: str = "", *, transport=None
) -> dict:
    if transport is None:
        async with client(20 if action.startswith("backup-") else 3) as session:
            return await request(private, action, approval, transport=session)
    response = await transport.post(
        f"{origin()}/v1/{action}", json=sign(private, action, approval)
    )
    response.raise_for_status()
    value = response.json()
    if not isinstance(value, dict):
        raise ValueError("Invalid cloud response")
    return value


async def game_ice(user_id: str, sid: str, ice: list[dict] | None) -> list[dict] | None:
    """Resolve the actual Lightrays configuration before requesting any cloud relay."""
    from streamarr.services import lightrays

    def own(items):
        return any(
            str(url).lower().startswith(("turn:", "turns:"))
            for entry in items
            for url in (
                entry["urls"]
                if isinstance(entry.get("urls"), list)
                else [entry.get("urls", "")]
            )
        )

    if (
        not os.getenv("STREAMARR_CLOUD_URL")
        or not lightrays.LIGHTRAYS_JWT_SECRET
        or own(ice or [])
    ):
        return ice
    try:
        private = key()
        enabled = private is not None and relay_enabled(private)
        if not enabled and ice is not None:
            return ice
        headers = lightrays._auth_headers(user_id, scope=f"lightrays:relay:{sid}")
        async with asyncio.timeout(2.5), httpx.AsyncClient(trust_env=False) as client:

            async def install(payload):
                r = await client.post(
                    f"{lightrays.LIGHTRAYS_URL}/api/relay/{quote(sid, safe='')}",
                    headers={**headers, "Content-Type": "application/json"},
                    content=json.dumps(payload),
                )
                r.raise_for_status()
                return r.json()["ice_servers"]

            if ice is None:
                ice = await install(None)
                if own(ice):
                    return ice
            if not enabled or private is None:
                return ice
            lease = await request(private, "turn")
            return await install(lease)
    except (
        TimeoutError,
        httpx.HTTPError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        HTTPException,
    ):
        logger.warning("Cloud relay unavailable, keeping local ICE configuration")
        return ice
