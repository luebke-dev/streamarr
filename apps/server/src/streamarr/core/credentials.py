"""Purpose-specific encryption for private integration credentials."""

import base64
import hashlib
import hmac
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from streamarr.core.config import settings


def credential_cipher(purpose: bytes, *, secret: str | None = None) -> AESGCM:
    if secret is None:
        secret = settings.secret_key
    if not secret:
        raise RuntimeError("Missing server secret")
    return AESGCM(hmac.digest(secret.encode(), purpose, hashlib.sha256))


def seal_credential(purpose: bytes, field: str, token: str) -> str:
    """Bind the encrypted value to one use and destination."""
    nonce = os.urandom(12)
    encrypted = credential_cipher(purpose).encrypt(
        nonce, token.encode(), field.encode()
    )
    return base64.urlsafe_b64encode(nonce + encrypted).decode("ascii")


def open_credential(purpose: bytes, field: str, value: str) -> str:
    data = base64.urlsafe_b64decode(value)
    return (
        credential_cipher(purpose)
        .decrypt(data[:12], data[12:], field.encode())
        .decode()
    )
