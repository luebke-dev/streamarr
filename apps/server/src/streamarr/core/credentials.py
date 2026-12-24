"""Purpose-specific encryption for private integration credentials."""

import hashlib
import hmac

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from streamarr.core.config import settings


def credential_cipher(purpose: bytes, *, secret: str | None = None) -> AESGCM:
    if secret is None:
        secret = settings.secret_key
    if not secret:
        raise RuntimeError("Missing server secret")
    return AESGCM(hmac.digest(secret.encode(), purpose, hashlib.sha256))
