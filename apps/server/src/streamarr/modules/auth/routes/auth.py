"""Authentication API Endpoints."""

import logging
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from jose import JWTError, jwt
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.api.clients import CatalogCaller, limited
from streamarr.api.rate_limit import rate_limit
from streamarr.core.config import get_app_url, settings
from streamarr.core.database import get_db_session
from streamarr.modules.auth.schemas.auth import (
    AuthStatus,
    BackgroundImageResponse,
    ForgotPasswordRequest,
    RegistrationResult,
    ResetPasswordRequest,
    TokenResponse,
    UserInfo,
)
from streamarr.modules.auth.security.cookies import (
    clear_refresh_cookie,
    client_wants_cookie,
    set_refresh_cookie,
)
from streamarr.modules.auth.security.dependencies import (
    get_current_user,
    get_current_user_optional,
    get_interactive_session,
    require_oidc_enabled,
    verify_refresh_token,
)
from streamarr.modules.auth.security.oidc_client import oidc_client
from streamarr.modules.auth.security.token_revocation import revoke_user_refresh_tokens
from streamarr.modules.auth.services import qr_login
from streamarr.modules.auth.services.auth import AuthService
from streamarr.modules.media.services.media_access import max_age_for_user
from streamarr.modules.users.models.user import User
from streamarr.modules.users.schemas.invite import InviteUse
from streamarr.modules.users.schemas.user import LocalLoginRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])

# 5 attempts per minute per IP is enough for a human but blocks credential
# stuffing and account-enumeration scripts. Applied to login and registration.
_auth_rate_limit = rate_limit(max_calls=5, window_seconds=60, scope="auth")
# Password-reset endpoints are slower to abuse but we still cap email floods.
_reset_rate_limit = rate_limit(max_calls=3, window_seconds=300, scope="auth-reset")

OIDC_STATE_TYPE = "oidc_state"
OIDC_STATE_TTL_MINUTES = 10


# ── ValueError → HTTPException mapping ──────────────────────────────────

_ERROR_MAP: dict[str, tuple[int, str]] = {
    # login
    "local_auth_disabled": (
        status.HTTP_501_NOT_IMPLEMENTED,
        "Local authentication is not enabled",
    ),
    "invalid_credentials": (status.HTTP_401_UNAUTHORIZED, "Invalid email or password"),
    "no_local_password": (
        status.HTTP_401_UNAUTHORIZED,
        "User has no local password set. Please use OIDC login.",
    ),
    "user_inactive": (status.HTTP_401_UNAUTHORIZED, "User account is disabled"),
    "email_not_verified": (
        status.HTTP_403_FORBIDDEN,
        "Please verify your email address before logging in. Check your inbox for the verification link.",
    ),
    "open_registration_disabled": (
        status.HTTP_403_FORBIDDEN,
        "Public registration is disabled.",
    ),
    # registration
    "invites_disabled": (status.HTTP_403_FORBIDDEN, "Invite system is disabled"),
    "invalid_email": (status.HTTP_400_BAD_REQUEST, "Invalid email address"),
    "weak_password": (
        status.HTTP_400_BAD_REQUEST,
        f"Password must be at least {settings.oidc.min_password_length} characters",
    ),
    "name_required": (
        status.HTTP_400_BAD_REQUEST,
        "First name and last name are required",
    ),
    "invalid_invite_token": (status.HTTP_400_BAD_REQUEST, "Invalid invite token"),
    "invite_invalid_or_expired": (
        status.HTTP_400_BAD_REQUEST,
        "Invite token is invalid, expired, or already used",
    ),
    "email_exists": (
        status.HTTP_400_BAD_REQUEST,
        "User with this email already exists",
    ),
    "invite_use_failed": (status.HTTP_400_BAD_REQUEST, "Invite could not be used"),
    # email verification
    "invalid_or_expired_token": (
        status.HTTP_400_BAD_REQUEST,
        "Invalid or expired verification link",
    ),
    "invalid_token_payload": (
        status.HTTP_400_BAD_REQUEST,
        "Invalid verification token",
    ),
    "user_not_found": (status.HTTP_404_NOT_FOUND, "User not found"),
    "email_mismatch": (
        status.HTTP_400_BAD_REQUEST,
        "Verification link does not match current email address",
    ),
    "send_failed": (
        status.HTTP_503_SERVICE_UNAVAILABLE,
        "Failed to send verification email. Please try again later.",
    ),
    # OIDC
    "missing_oidc_sub": (
        status.HTTP_400_BAD_REQUEST,
        "Missing OIDC subject identifier",
    ),
    "registration_disabled": (
        status.HTTP_403_FORBIDDEN,
        "User registration is disabled",
    ),
    "email_required": (
        status.HTTP_400_BAD_REQUEST,
        "Email is required for user creation",
    ),
    "oidc_email_unverified": (
        status.HTTP_403_FORBIDDEN,
        "The identity provider must verify the email address first.",
    ),
    "oidc_identity_conflict": (
        status.HTTP_403_FORBIDDEN,
        "Sign in with the method originally associated with this account.",
    ),
}


def _raise_for_value_error(e: ValueError) -> None:
    """Convert a service ValueError to an HTTPException."""
    code = str(e)
    status_code, detail = _ERROR_MAP.get(code, (status.HTTP_400_BAD_REQUEST, code))
    raise HTTPException(status_code=status_code, detail=detail)


def _token_response(
    request: Request,
    response: Response,
    access_token: str,
    refresh_token: str,
    expires_in: int,
) -> TokenResponse:
    """Deliver the refresh token as an httpOnly cookie for web clients, or in
    the response body for native/API clients."""
    if client_wants_cookie(request):
        set_refresh_cookie(response, refresh_token)
        return TokenResponse(
            access_token=access_token, refresh_token=None, expires_in=expires_in
        )
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=expires_in,
    )


def _safe_return_to(value: str | None) -> str:
    if (
        not isinstance(value, str)
        or not value.startswith("/")
        or value.startswith("//")
        or "\\" in value
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        return "/"
    return value


def _create_oidc_state(
    return_to: str | None = None, device_id: str | None = None
) -> tuple[str, str]:
    nonce = secrets.token_urlsafe(32)
    payload = {
        "type": OIDC_STATE_TYPE,
        "device_id": device_id,
        "nonce": nonce,
        "return_to": _safe_return_to(return_to),
        "jti": secrets.token_urlsafe(16),
        "iat": datetime.now(UTC),
        "exp": datetime.now(UTC) + timedelta(minutes=OIDC_STATE_TTL_MINUTES),
    }
    token = jwt.encode(payload, settings.secret_key, algorithm="HS256")
    return token, nonce


def _verify_oidc_state(state: str | None) -> dict:
    if not state:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Missing state parameter"
        )
    try:
        payload = jwt.decode(state, settings.secret_key, algorithms=["HS256"])
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid state parameter"
        )
    if payload.get("type") != OIDC_STATE_TYPE or not payload.get("nonce"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid state parameter"
        )
    payload["return_to"] = _safe_return_to(payload.get("return_to"))
    return payload


# ── Routes ──────────────────────────────────────────────────────────────


def _user_info(current_user: User) -> UserInfo:
    permissions = getattr(current_user, "_request_permissions", None)
    return UserInfo(
        guid=str(current_user.guid),
        email=current_user.email,
        first_name=current_user.first_name,
        last_name=current_user.last_name,
        preferred_username=current_user.preferred_username,
        picture=current_user.picture,
        is_active=current_user.is_active,
        is_superuser=current_user.is_superuser,
        email_verified=current_user.email_verified,
        oidc_linked=bool(current_user.oidc_sub),
        last_login=current_user.last_login,
        ui_language=current_user.ui_language,
        audio_languages=current_user.audio_languages,
        subtitle_language=current_user.subtitle_language,
        parental_max_age=max_age_for_user(current_user),
        allowed_libraries=getattr(
            permissions, "allowed_libraries", current_user.allowed_libraries
        ),
        party_join=getattr(permissions, "party_join", True),
        party_create=getattr(permissions, "party_create", True),
        party_control=getattr(permissions, "party_control", True),
    )


@router.get("/status", response_model=AuthStatus)
async def get_auth_status(
    current_user: User | None = Depends(get_current_user_optional),
):
    """Return the current authentication status."""
    user_info = _user_info(current_user) if current_user else None

    auth_methods = []
    if oidc_client.is_enabled():
        auth_methods.append("oidc")
    if settings.oidc.local_auth_enabled:
        auth_methods.append("local")

    return AuthStatus(
        authenticated=current_user is not None,
        qr_login_enabled=await qr_login.available(),
        gaming_enabled=True,
        user=user_info,
        oidc_enabled=oidc_client.is_enabled(),
        local_auth_enabled=settings.oidc.local_auth_enabled,
        open_registration=settings.oidc.open_registration is True,
        min_password_length=settings.oidc.min_password_length,
        require_password_complexity=settings.oidc.require_password_complexity,
        auth_methods=auth_methods,
    )


@router.get("/background", response_model=BackgroundImageResponse)
async def get_background_image(response: Response):
    """Compatibility response for older sign-in screens. Never query the library."""
    response.headers["Cache-Control"] = "no-store"
    return BackgroundImageResponse(url=None, title=None, year=None)


@router.get("/login")
async def login(return_to: str | None = None, device_id: str | None = None):
    """Startet den OIDC Login Flow"""
    if device_id and len(device_id) > 128:
        raise HTTPException(422, "Invalid device ID")
    require_oidc_enabled()

    state, nonce = _create_oidc_state(return_to=return_to, device_id=device_id)
    auth_url = await oidc_client.get_authorization_url(state, nonce=nonce)
    return RedirectResponse(url=auth_url)


@router.get("/callback")
async def auth_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    session: AsyncSession = Depends(get_db_session),
):
    """OIDC Callback Handler"""
    require_oidc_enabled()

    frontend_url = get_app_url()
    callback_url = f"{frontend_url}/auth/callback"

    if error:
        # Do not reflect arbitrary IdP error descriptions into an app redirect.
        if error == "access_denied":
            return RedirectResponse(url=f"{callback_url}?error=access_denied")
        return RedirectResponse(url=f"{callback_url}?error=authentication_failed")

    state_payload = _verify_oidc_state(state)
    stored_nonce = state_payload["nonce"]
    return_to = state_payload.get("return_to") or "/"

    if not code:
        return RedirectResponse(url=f"{callback_url}?error=missing_code")

    try:
        token_response = await oidc_client.exchange_code_for_tokens(code, state or "")

        id_token = token_response.get("id_token")
        if id_token:
            id_claims = await oidc_client.verify_id_token(id_token, nonce=stored_nonce)
        else:
            access_token = token_response["access_token"]
            id_claims = await oidc_client.get_userinfo(access_token)
            issuer = (await oidc_client.get_provider_metadata())["issuer"]
            if id_claims.get("iss", issuer) != issuer:
                raise HTTPException(403, "Unexpected identity provider")
            id_claims = {**id_claims, "iss": issuer}

        user_data = oidc_client.map_claims_to_user_data(id_claims)

        auth_service = AuthService(session)
        try:
            user = await auth_service.get_or_create_oidc_user(user_data)
        except ValueError as e:
            _raise_for_value_error(e)

        access_token, refresh_token, _ = await auth_service.complete_device_login(
            user,
            state_payload.get("device_id"),
            {"user_agent": request.headers.get("user-agent")},
            request.client.host if request.client else None,
        )

        # The OIDC callback is a browser redirect (web flow): deliver the
        # long-lived refresh token as an httpOnly cookie instead of in the URL
        # fragment (which lands in history / referrers). Only the short-lived
        # access token travels in the fragment for the SPA to pick up.
        redirect_url = (
            f"{callback_url}?return_to={quote(return_to, safe='/')}"
            f"#access_token={access_token}"
        )
        redirect = RedirectResponse(url=redirect_url)
        set_refresh_cookie(redirect, refresh_token)
        return redirect

    except HTTPException:
        raise
    except Exception as e:
        logger.error("OIDC callback failed (%s)", type(e).__name__)
        error_url = f"{callback_url}?error=authentication_failed"
        return RedirectResponse(url=error_url)


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(
    request: Request,
    response: Response,
    user_and_jti: tuple[User, str] = Depends(verify_refresh_token),
    session: AsyncSession = Depends(get_db_session),
):
    """Erneuert einen Access Token mit einem Refresh Token"""
    user, _ = user_and_jti
    claims = getattr(request.state, "device_claims", {})
    access_token, new_refresh_token, expires_in = AuthService(
        session
    )._create_token_pair(user, claims.get("device_id"), claims.get("device_session"))
    return _token_response(
        request, response, access_token, new_refresh_token, expires_in
    )


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
):
    """Loggt den Benutzer aus"""
    from streamarr.modules.devices.services.device import DeviceService

    device_id = getattr(request.state, "login_device", None)
    if device_id:
        service = DeviceService(session)
        device = await service.get_by_device_id(current_user.guid, device_id)
        if device and device.is_active:
            await service.deactivate_device(device.guid)
    else:
        # Legacy tokens without a device identity require account-wide revocation.
        await revoke_user_refresh_tokens(current_user.guid)
    clear_refresh_cookie(response)

    if oidc_client.is_enabled():
        logout_url = await oidc_client.get_logout_url()
        return {"logout_url": logout_url}
    else:
        return {"message": "Logged out successfully"}


class PairApproval(BaseModel):
    challenge: str = Field(pattern=r"^[a-f0-9]{64}$")
    slot: str = Field(pattern=r"^[a-f0-9]{64}$")


class PairProof(BaseModel):
    verifier: str = Field(pattern=r"^[a-f0-9]{64}$")


class PairExchange(PairProof):
    grant: str = Field(pattern=r"^[a-zA-Z0-9_-]{43}$")
    device_id: str = Field(min_length=1, max_length=128)
    device_info: dict | None = None


@router.post("/qr/approve", dependencies=[Depends(_auth_rate_limit)])
async def approve_pairing(
    body: PairApproval,
    response: Response,
    approval: tuple[User, int, dict] = Depends(get_interactive_session),
):
    user, issued, claims = approval
    response.headers["Cache-Control"] = "no-store"
    return {
        "grant": await qr_login.approve(user, body.challenge, body.slot, issued, claims)
    }


@router.post(
    "/qr/pending",
    dependencies=[
        Depends(rate_limit(max_calls=120, window_seconds=60, scope="qr-poll"))
    ],
)
async def pending_pairing(body: PairProof, response: Response):
    """Same-origin browsers can collect approval without contacting the public relay."""
    response.headers["Cache-Control"] = "no-store"
    return {"grant": await qr_login.pending(body.verifier)}


@router.post(
    "/qr/exchange",
    response_model=TokenResponse,
    dependencies=[Depends(_auth_rate_limit)],
)
async def exchange_pairing(
    body: PairExchange,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
):
    user = await qr_login.redeem(session, request, body.grant, body.verifier)
    tokens = await AuthService(session).complete_device_login(
        user,
        body.device_id,
        body.device_info,
        request.client.host if request.client else None,
    )
    response.headers["Cache-Control"] = "no-store"
    return _token_response(request, response, *tokens)


@router.post(
    "/local/login",
    response_model=TokenResponse,
    dependencies=[Depends(_auth_rate_limit)],
)
async def local_login(
    request: Request,
    response: Response,
    login_data: LocalLoginRequest,
    session: AsyncSession = Depends(get_db_session),
):
    """Lokale Benutzeranmeldung mit Email und Passwort"""
    auth_service = AuthService(session)
    try:
        user, access_token, refresh_token, expires_in = await auth_service.local_login(
            email=login_data.email,
            password=login_data.password,
            device_id=login_data.device_id,
            device_info=login_data.device_info,
            client_ip=request.client.host if request.client else None,
        )
    except ValueError as e:
        _raise_for_value_error(e)

    return _token_response(request, response, access_token, refresh_token, expires_in)


@router.post(
    "/register",
    response_model=RegistrationResult,
    dependencies=[Depends(_auth_rate_limit)],
)
async def register_with_invite(
    registration_data: InviteUse, session: AsyncSession = Depends(get_db_session)
):
    """Register a new user with an invite token.

    No tokens are issued: the user must verify their email before signing in.
    """
    auth_service = AuthService(session)
    try:
        user = await auth_service.register_with_invite(
            email=registration_data.email,
            password=registration_data.password,
            first_name=registration_data.first_name,
            last_name=registration_data.last_name,
            invite_token=registration_data.invite_token,
            preferred_username=registration_data.preferred_username,
            ui_language=registration_data.ui_language,
            audio_languages=registration_data.audio_languages,
            subtitle_language=registration_data.subtitle_language,
        )
    except ValueError as e:
        _raise_for_value_error(e)

    return RegistrationResult(email=user.email)


class OpenRegistration(BaseModel):
    email: str
    password: str | None = None
    first_name: str
    last_name: str
    preferred_username: str | None = None
    ui_language: str | None = None
    audio_languages: list[str] | None = None
    subtitle_language: str | None = None


@router.post(
    "/register/open",
    response_model=RegistrationResult,
    dependencies=[Depends(_auth_rate_limit)],
)
async def register_open(
    data: OpenRegistration, session: AsyncSession = Depends(get_db_session)
):
    """Register a new user without an invite (open registration).

    No tokens are issued: the user must verify their email before signing in.
    """
    auth_service = AuthService(session)
    try:
        user = await auth_service.register_open(
            email=data.email,
            password=data.password,
            first_name=data.first_name,
            last_name=data.last_name,
            preferred_username=data.preferred_username,
            ui_language=data.ui_language,
            audio_languages=data.audio_languages,
            subtitle_language=data.subtitle_language,
        )
    except ValueError as e:
        _raise_for_value_error(e)

    return RegistrationResult(email=user.email)


class EmailVerification(BaseModel):
    token: str = Field(min_length=1, max_length=4096)


@router.post("/verify-email")
async def verify_email(
    body: EmailVerification,
    session: AsyncSession = Depends(get_db_session),
):
    """Verify a user's email address using the token from the verification email."""
    auth_service = AuthService(session)
    try:
        return await auth_service.verify_email(body.token)
    except ValueError as e:
        _raise_for_value_error(e)


class ResendVerification(BaseModel):
    email: str


@router.post("/resend-verification", dependencies=[Depends(_reset_rate_limit)])
async def resend_verification_email(
    body: ResendVerification,
    session: AsyncSession = Depends(get_db_session),
):
    """Resend the verification link. Public and enumeration-safe, because an
    unverified user holds no access token yet. Rate-limited against email floods.
    """
    auth_service = AuthService(session)
    return await auth_service.resend_verification_by_email(body.email)


@router.post("/forgot-password", dependencies=[Depends(_reset_rate_limit)])
async def forgot_password(
    body: ForgotPasswordRequest,
    session: AsyncSession = Depends(get_db_session),
):
    """Request a password reset email."""
    auth_service = AuthService(session)
    try:
        return await auth_service.request_password_reset(body.email)
    except ValueError as e:
        _raise_for_value_error(e)


@router.post("/reset-password", dependencies=[Depends(_reset_rate_limit)])
async def reset_password(
    body: ResetPasswordRequest,
    session: AsyncSession = Depends(get_db_session),
):
    """Reset a user's password using a valid reset token."""
    auth_service = AuthService(session)
    try:
        return await auth_service.reset_password(body.token, body.password)
    except ValueError as e:
        _raise_for_value_error(e)


@router.get("/me", response_model=UserInfo)
async def get_current_user_info(caller: CatalogCaller):
    """An external client only needs the owner ID and its granted rights."""
    if caller.client:
        return limited(
            {"guid": str(caller.user.guid), "scopes": sorted(caller.client.grants)}
        )
    return _user_info(caller.user)
