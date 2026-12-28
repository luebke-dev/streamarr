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
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import HTTPException

logger = logging.getLogger(__name__)
DEFAULT_ORIGIN = "https://api.streamarr.luebke.dev"
ACCOUNT_ORIGIN = "https://account.streamarr.luebke.dev"


def encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def origin() -> str:
    # Simply knowing the service address does not create an installation
    # identity. Only the local administrator's start action does that.
    url = (os.getenv("STREAMARR_CLOUD_URL", "").strip() or DEFAULT_ORIGIN).rstrip("/")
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


def account_url(endpoint: str, page: str = "") -> str:
    """Keep operator links on the configured service for private deployments."""
    if endpoint == DEFAULT_ORIGIN:
        return f"{ACCOUNT_ORIGIN}/{page}"
    return f"{endpoint}/{page or 'account'}"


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


def sign(
    private: Ed25519PrivateKey,
    action: str,
    approval: str = "",
    *,
    nonce: str | None = None,
) -> dict:
    timestamp = int(time.time())
    ident = public(private)
    nonce = nonce or encode(os.urandom(16))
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


async def require_registration(*, qr_slot: str | None = None) -> str:
    """Verify this installation, without sending a user, grant or login proof to Link."""
    required = HTTPException(403, "Register this server with Streamarr Link first")
    unavailable = HTTPException(503, "Streamarr Link is unavailable")
    try:
        private = key()
        if private is None:
            raise required
        if qr_slot is not None:
            reply = await request(private, "qr-reserve", encode(bytes.fromhex(qr_slot)))
            allowed = reply.get("reserved")
        else:
            reply = await request(private, "status")
            allowed = reply.get("connected")
        if allowed is True:
            return public(private)
        if allowed is False:
            raise required
        raise unavailable
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (401, 403):
            raise required from exc
        if exc.response.status_code == 409:
            raise HTTPException(409, "Pairing already approved") from exc
        raise unavailable from exc
    except (httpx.RequestError, OSError, ValueError) as exc:
        raise unavailable from exc


def _usable_turn(url: str, via_link: bool) -> bool:
    scheme, _, address = url.partition(":")
    if scheme.lower() not in ("turn", "turns"):
        return False
    if not via_link:
        return True
    # Keep a public, self-hosted TURN ahead of Link. A private IP offered
    # by the bundled LAN relay cannot be reached by an external device.
    try:
        host = urlsplit("//" + address.removeprefix("//")).hostname
    except ValueError:
        return False
    if not host or host.rstrip(".") == "localhost":
        return False
    try:
        return ip_address(host).is_global
    except ValueError:
        return True  # DNS names may point at a public self-hosted relay.


def has_turn(items: list[dict], via_link: bool) -> bool:
    return any(
        _usable_turn(str(url), via_link)
        for entry in items
        for url in (
            entry["urls"]
            if isinstance(entry.get("urls"), list)
            else [entry.get("urls", "")]
        )
    )


async def _turn_lease(private):
    """Retry transient issuance failures within the reconnect ticket budget."""
    for attempt in range(2):
        try:
            async with asyncio.timeout(1.05):
                return await request(private, "turn")
        except httpx.HTTPStatusError as exc:
            if attempt or exc.response.status_code < 500:
                raise
        except (TimeoutError, httpx.TransportError):
            if attempt:
                raise
        await asyncio.sleep(0.08)


def _fallback_ice(ice, via_link):
    if not via_link or not ice:
        return ice
    result = []
    for entry in ice:
        urls = entry.get("urls")
        if not isinstance(urls, list):
            if not has_turn([entry], False) or has_turn([entry], True):
                result.append(entry)
            continue
        reachable = [
            url
            for url in urls
            if not _usable_turn(str(url), False) or _usable_turn(str(url), True)
        ]
        if not reachable:
            continue
        filtered = {**entry, "urls": reachable}
        if not has_turn([filtered], True):
            filtered = {"urls": reachable}
        result.append(filtered)
    return result


async def game_ice(
    user_id: str, sid: str | None, ice: list[dict] | None, *, via_link: bool = False
) -> list[dict] | None:
    """Resolve the actual Coordinator configuration before requesting any cloud relay."""
    from streamarr.modules.computing.services import credentials
    from streamarr.modules.gaming.services import coordinator

    if sid is None:
        # A preflight has no game or relay slot to mutate. Only return
        # reachable relay options and never disclose private LAN credentials.
        public = [
            item for item in _fallback_ice(ice or [], True) if has_turn([item], True)
        ]
        if public or not credentials.COORDINATOR_JWT_SECRET:
            return public
        private = key()
        if private is None or not relay_enabled(private):
            return []
        lease = await _turn_lease(private)
        return [{k: lease[k] for k in ("urls", "username", "credential")}]

    if not credentials.COORDINATOR_JWT_SECRET or has_turn(ice or [], via_link):
        return _fallback_ice(ice, via_link)
    try:
        private = key()
        enabled = private is not None and relay_enabled(private)
        if not enabled and ice is not None:
            return _fallback_ice(ice, via_link)
        node = await coordinator.session_host(sid)
        headers = node.headers(user_id, scope=f"coordinator:relay:{sid}")
        async with asyncio.timeout(2.5), httpx.AsyncClient(trust_env=False) as client:

            async def install(payload):
                r = await client.post(
                    f"{node.url}/api/relay/{quote(sid, safe='')}",
                    headers={**headers, "Content-Type": "application/json"},
                    content=json.dumps(payload),
                )
                r.raise_for_status()
                return r.json()["ice_servers"]

            if ice is None:
                ice = await install(None)
                if has_turn(ice, via_link):
                    return _fallback_ice(ice, via_link)
            if not enabled or private is None:
                return _fallback_ice(ice, via_link)
            lease = await _turn_lease(private)
            return _fallback_ice(await install(lease), via_link)
    except (
        TimeoutError,
        httpx.HTTPError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        HTTPException,
        coordinator.runners.Unavailable,
    ) as exc:
        logger.warning("Link relay unavailable (%s)", type(exc).__name__)
        return _fallback_ice(ice, via_link)
