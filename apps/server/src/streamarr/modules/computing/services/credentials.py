"""Credentials for the bundled Coordinator and scoped tokens for each host."""

import logging
import os
from datetime import UTC, datetime, timedelta

from jose import jwt

logger = logging.getLogger(__name__)

COORDINATOR_URL = os.environ.get("COORDINATOR_URL", "http://coordinator:8080")
COORDINATOR_JWT_SECRET = os.environ.get("COORDINATOR_JWT_SECRET", "")

# Audience the Coordinator server validates tokens against (see Rust fix S-M3).
COORDINATOR_JWT_AUDIENCE = "coordinator"

# One-shot guard so a missing-secret misconfiguration is logged loudly once
# instead of silently sending unauthenticated requests on every call.
_warned_missing_secret = False


def create_coordinator_token(
    user_id: str,
    expires_minutes: int = 30,
    scope: str | None = None,
    *,
    session_id: str | None = None,
    secret: str | None = None,
    preview: dict | None = None,
) -> str:
    """Create a short-lived JWT for authenticating with Coordinator.

    Returns an empty string when no shared secret is configured (auth
    disabled). In that case a warning is logged once so an accidentally
    unset ``COORDINATOR_JWT_SECRET`` — which would make Coordinator reject every
    request — is visible rather than silent.
    """
    global _warned_missing_secret
    key = COORDINATOR_JWT_SECRET if secret is None else secret
    if not key:
        if not _warned_missing_secret:
            logger.warning(
                "COORDINATOR_JWT_SECRET is not set; sending UNAUTHENTICATED "
                "requests to Coordinator. If Coordinator enforces auth every call "
                "will be rejected — set COORDINATOR_JWT_SECRET."
            )
            _warned_missing_secret = True
        return ""

    payload: dict = {
        "sub": user_id,
        "aud": COORDINATOR_JWT_AUDIENCE,
        "exp": datetime.now(UTC) + timedelta(minutes=expires_minutes),
        "iat": datetime.now(UTC),
    }
    if scope:
        payload["scope"] = scope
    if session_id:
        payload["sid"] = session_id
    if preview is not None:
        payload["preview"] = preview
    return jwt.encode(payload, key, algorithm="HS256")
