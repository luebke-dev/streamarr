"""Purpose-specific encryption for private integration credentials."""

import hashlib
import hmac

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from streamarr.core.config import settings


def credential_cipher(purpose: bytes) -> AESGCM:
    if not settings.secret_key:
        raise RuntimeError("Missing server secret")
    return AESGCM(hmac.digest(settings.secret_key.encode(), purpose, hashlib.sha256))
