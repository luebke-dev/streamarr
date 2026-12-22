"""JWT Token Handler for authentication."""

import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import anyio
from jose import JWTError, jwt

from streamarr.core.config import settings
from streamarr.modules.auth.security.password import password_service

logger = logging.getLogger(__name__)


# Limit password work independently of file serving and the event loop.
_PASSWORD_WORK = anyio.CapacityLimiter(4)


class JWTHandler:
    """Handler for JWT token creation and validation."""

    def __init__(self):
        self.secret_key = settings.secret_key
        self.algorithm = "HS256"
        self.access_token_expire_minutes = 30
        self.refresh_token_expire_days = 7

    def create_access_token(
        self, data: dict[str, Any], expires_delta: timedelta | None = None
    ) -> str:
        """Create an access token."""
        to_encode = data.copy()

        if expires_delta:
            expire = datetime.now(UTC) + expires_delta
        else:
            expire = datetime.now(UTC) + timedelta(
                minutes=self.access_token_expire_minutes
            )

        to_encode.update(
            {"exp": expire, "iat": datetime.now(UTC).timestamp(), "type": "access"}
        )

        encoded_jwt = jwt.encode(to_encode, self.secret_key, algorithm=self.algorithm)
        return encoded_jwt

    def create_refresh_token(self, data: dict[str, Any]) -> str:
        """Create a refresh token."""
        to_encode = data.copy()
        expire = datetime.now(UTC) + timedelta(days=self.refresh_token_expire_days)

        to_encode.update(
            {
                "exp": expire,
                "iat": datetime.now(UTC).timestamp(),
                "type": "refresh",
                "jti": str(uuid.uuid4()),
            }
        )

        encoded_jwt = jwt.encode(to_encode, self.secret_key, algorithm=self.algorithm)
        return encoded_jwt

    def create_invite_token(
        self, data: dict[str, Any], expires_delta: timedelta
    ) -> str:
        """Create an invite token."""
        to_encode = data.copy()
        expire = datetime.now(UTC) + expires_delta

        to_encode.update(
            {
                "exp": expire,
                "iat": datetime.now(UTC),
                "type": "invite",
                "jti": str(uuid.uuid4()),
            }
        )

        encoded_jwt = jwt.encode(to_encode, self.secret_key, algorithm=self.algorithm)
        return encoded_jwt

    def verify_token(self, token: str) -> dict[str, Any] | None:
        """Verify a JWT token."""
        try:
            payload = jwt.decode(token, self.secret_key, algorithms=[self.algorithm])
            return payload
        except JWTError:
            return None

    async def verify_password_async(self, password: str, stored_hash: str) -> bool:
        return await anyio.to_thread.run_sync(
            self.verify_password, password, stored_hash, limiter=_PASSWORD_WORK
        )

    async def hash_password_async(self, password: str) -> str:
        return await anyio.to_thread.run_sync(
            self.get_password_hash, password, limiter=_PASSWORD_WORK
        )

    def verify_password(self, plain_password: str, hashed_password: str) -> bool:
        """Verify a password against its hash. Delegates to PasswordService."""
        return password_service.verify_password(plain_password, hashed_password)

    def get_password_hash(self, password: str) -> str:
        """Create a password hash. Delegates to PasswordService."""
        return password_service.get_password_hash(password)

    def extract_user_id(self, token: str) -> str | None:
        """Extract user ID from a token."""
        payload = self.verify_token(token)
        if payload:
            return payload.get("sub")
        return None

    def create_email_verify_token(
        self, user_id: str, email: str, *, change_id: uuid.UUID | None = None
    ) -> str:
        """Create a token for email address verification (24h expiry)."""
        to_encode = {
            "sub": user_id,
            "email": email,
            "type": "email_verify",
            "email_change": change_id is not None,
            "jti": str(change_id or uuid.uuid4()),
            "exp": datetime.now(UTC) + timedelta(hours=24),
            "iat": datetime.now(UTC),
        }
        return jwt.encode(to_encode, self.secret_key, algorithm=self.algorithm)

    def verify_email_verify_token(self, token: str) -> dict[str, Any] | None:
        """Verify an email verification token. Returns payload or None."""
        payload = self.verify_token(token)
        if payload and payload.get("type") == "email_verify":
            return payload
        return None

    def password_fingerprint(self, password_hash: str | None) -> str:
        """Derive a short, non-reversible fingerprint of a password hash.

        Bound into password-reset tokens so a token stops verifying the moment
        the password changes — making reset links effectively single-use
        (a successful reset changes the hash, so replay no longer matches) and
        invalidating outstanding links after any password change.
        """
        material = (password_hash or "").encode("utf-8")
        return hashlib.sha256(
            self.secret_key.encode("utf-8") + b":pwreset:" + material
        ).hexdigest()[:32]

    def create_password_reset_token(
        self, user_id: str, email: str, password_hash: str | None = None
    ) -> str:
        """Create a token for password reset (1h expiry).

        ``password_hash`` (the user's current hash) is fingerprinted into the
        token so it becomes invalid once the password changes — see
        ``password_fingerprint``.
        """
        to_encode = {
            "sub": user_id,
            "email": email,
            "type": "password_reset",
            "jti": str(uuid.uuid4()),
            "pwf": self.password_fingerprint(password_hash),
            "exp": datetime.now(UTC) + timedelta(hours=1),
            "iat": datetime.now(UTC),
        }
        return jwt.encode(to_encode, self.secret_key, algorithm=self.algorithm)

    def verify_password_reset_token(self, token: str) -> dict[str, Any] | None:
        """Verify a password reset token. Returns payload or None."""
        payload = self.verify_token(token)
        if payload and payload.get("type") == "password_reset":
            return payload
        return None

    def verify_invite_token(self, token: str) -> dict[str, Any] | None:
        """Verify an invite token."""
        payload = self.verify_token(token)
        if payload and payload.get("type") == "invite":
            return payload
        return None

    def extract_invite_data(self, token: str) -> dict[str, Any] | None:
        """Extract invite data from a token."""
        payload = self.verify_invite_token(token)
        if payload:
            return {
                "created_by_user_id": payload.get("created_by_user_id"),
                "jti": payload.get("jti"),
                "exp": payload.get("exp"),
                "iat": payload.get("iat"),
            }
        return None

    def is_token_expired(self, token: str) -> bool:
        """Check if a token is expired."""
        payload = self.verify_token(token)
        if not payload:
            return True

        exp = payload.get("exp")
        if not exp:
            return True

        return datetime.now(UTC).timestamp() > exp


# Global instance
jwt_handler = JWTHandler()
