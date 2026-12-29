"""
Auth Service

Handles authentication business logic: local login, registration,
email verification, password reset, and OIDC user management.
"""

import logging
import uuid as uuid_mod
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.core.config import get_app_url, settings
from streamarr.infrastructure.messaging.email import email_service
from streamarr.modules.auth.security.jwt_handler import jwt_handler
from streamarr.modules.auth.security.password import validate_password_strength
from streamarr.modules.auth.security.token_revocation import revoke_user_refresh_tokens
from streamarr.modules.users.models.user import User
from streamarr.modules.users.services.avatar import PICTURE_PREFIX

logger = logging.getLogger(__name__)

# A fixed, valid password hash used to spend the same PBKDF2 work on the
# unknown-email / no-local-password paths as on a real verification, so login
# response timing doesn't reveal whether an account exists. Computed once.
_DUMMY_PASSWORD_HASH = jwt_handler.get_password_hash("timing-equalizer-not-a-secret")

# ── Email i18n strings ──────────────────────────────────────────────────

EMAIL_I18N: dict[str, dict[str, dict[str, str]]] = {
    "welcome": {
        "en": {
            "subject": "Welcome to {app_name}",
            "heading": "Welcome, {user_name}!",
            "body": "Thanks for signing up at {app_name}. Your account has been created successfully!",
            "features": "You can now access your media library and enjoy all the great features {app_name} has to offer.",
            "button": "Log in now",
            "help": "If you have any questions or need help, don't hesitate to reach out.",
        },
        "de": {
            "subject": "Willkommen bei {app_name}",
            "heading": "Willkommen, {user_name}!",
            "body": "Vielen Dank für Ihre Registrierung bei {app_name}. Ihr Account wurde erfolgreich erstellt!",
            "features": "Sie können jetzt auf Ihre Medienbibliothek zugreifen und all die großartigen Funktionen nutzen, die {app_name} zu bieten hat.",
            "button": "Jetzt anmelden",
            "help": "Falls Sie Fragen haben oder Hilfe benötigen, zögern Sie nicht, sich an uns zu wenden.",
        },
    },
    "notification": {
        "en": {
            "footer": "This email was sent automatically by {app_name}.",
            "ignore_hint": "If you did not request this email, you can safely ignore it.",
        },
        "de": {
            "footer": "Diese E-Mail wurde automatisch von {app_name} gesendet.",
            "ignore_hint": "Falls Sie diese E-Mail nicht angefordert haben, können Sie sie ignorieren.",
        },
    },
    "verify_email": {
        "en": {
            "subject": "Verify your email — {app_name}",
            "heading": "Verify your email address",
            "greeting": "Hi",
            "body": "Thanks for signing up! Please confirm your email address by clicking the button below:",
            "button": "Verify Email",
            "link_hint": "If the button doesn't work, copy and paste this link into your browser:",
            "expiry_note": "This link expires in 24 hours. If you didn't create an account, you can safely ignore this email.",
        },
        "de": {
            "subject": "E-Mail bestätigen — {app_name}",
            "heading": "E-Mail-Adresse bestätigen",
            "greeting": "Hallo",
            "body": "Vielen Dank für Ihre Registrierung! Bitte bestätigen Sie Ihre E-Mail-Adresse mit einem Klick auf den Button:",
            "button": "E-Mail bestätigen",
            "link_hint": "Falls der Button nicht funktioniert, kopieren Sie diesen Link in Ihren Browser:",
            "expiry_note": "Dieser Link ist 24 Stunden gültig. Falls Sie kein Konto erstellt haben, können Sie diese E-Mail ignorieren.",
        },
    },
    "password_reset": {
        "en": {
            "subject": "Reset your password — {app_name}",
            "heading": "Reset your password",
            "greeting": "Hi",
            "body": "We received a request to reset your password. Click the button below to choose a new password:",
            "button": "Reset Password",
            "link_hint": "If the button doesn't work, copy and paste this link into your browser:",
            "expiry_note": "This link expires in 1 hour. If you didn't request a password reset, you can safely ignore this email.",
        },
        "de": {
            "subject": "Passwort zurücksetzen — {app_name}",
            "heading": "Passwort zurücksetzen",
            "greeting": "Hallo",
            "body": "Wir haben eine Anfrage zum Zurücksetzen Ihres Passworts erhalten. Klicken Sie auf den Button, um ein neues Passwort festzulegen:",
            "button": "Passwort zurücksetzen",
            "link_hint": "Falls der Button nicht funktioniert, kopieren Sie diesen Link in Ihren Browser:",
            "expiry_note": "Dieser Link ist 1 Stunde gültig. Falls Sie kein Zurücksetzen angefordert haben, können Sie diese E-Mail ignorieren.",
        },
    },
}


def _get_email_i18n(template_key: str, user: User) -> dict[str, str]:
    """Get i18n strings for an email template based on user language."""
    lang = (user.ui_language or "en-US")[:2].lower()
    strings = EMAIL_I18N.get(template_key, {})
    return strings.get(lang, strings.get("en", {}))


class AuthService:
    def __init__(self, db: AsyncSession):
        self.db = db

    # ── Helpers ──────────────────────────────────────────────────────────

    async def _get_site_name(self) -> str:
        """Load site name from DB settings, fallback to 'Streamarr'."""
        from streamarr.modules.settings.services.store import SettingsService

        try:
            return await SettingsService(self.db).get("system.site_name", "Streamarr")
        except Exception:
            return "Streamarr"

    async def _send_welcome_email(self, user: User, app_name: str = "Streamarr") -> bool:
        """Send a welcome email to a newly registered user."""
        i18n_raw = _get_email_i18n("welcome", user)
        lang = (user.ui_language or "en-US")[:2].lower()
        user_name = user.first_name or user.email

        # Replace placeholders in i18n strings
        i18n = {
            k: v.replace("{app_name}", app_name).replace("{user_name}", user_name)
            for k, v in i18n_raw.items()
        }
        subject = i18n.get("subject", f"Welcome to {app_name}")

        app_url = get_app_url()
        context = {
            "user_name": user_name,
            "app_name": app_name,
            "slogan": "One server. Endless entertainment." if app_name == "Streamarr" else None,
            "app_url": app_url,
            "subject": subject,
            "lang": lang,
            "i18n": i18n,
        }

        sent = await email_service.send_email(
            to_email=user.email,
            subject=subject,
            template_name="welcome",
            context=context,
        )

        if not sent:
            logger.warning("Failed to send welcome email to %s", user.email)

        return sent

    async def request_email_change(self, user: User, address: str) -> bool:
        """Leave the sign-in and recovery address intact until the owner confirms."""
        change_id = uuid_mod.uuid4()
        sent = await self._send_verification_email(
            user, await self._get_site_name(), address=address, change_id=change_id,
        )
        if sent:
            user.pending_email_change_id = change_id
        return sent

    async def _send_verification_email(
        self, user: User, app_name: str = "Streamarr", *,
        address: str | None = None, change_id: uuid_mod.UUID | None = None,
    ) -> bool:
        """Generate a verification token and send the verification email."""
        address = address or user.email
        token = jwt_handler.create_email_verify_token(
            user_id=str(user.guid), email=address, change_id=change_id,
        )

        app_url = get_app_url()
        i18n_raw = _get_email_i18n("verify_email", user)
        lang = (user.ui_language or "en-US")[:2].lower()

        # Replace {app_name} placeholder in i18n strings
        i18n = {k: v.replace("{app_name}", app_name) for k, v in i18n_raw.items()}
        subject = i18n.get("subject", f"Verify your email — {app_name}")

        context = {
            "user_name": user.first_name or user.email,
            "verify_url": f"{app_url}/auth/verify-email#token={token}",
            "app_name": app_name,
            "app_url": app_url,
            "subject": subject,
            "lang": lang,
            "i18n": i18n,
        }

        sent = await email_service.send_email(
            to_email=address,
            subject=subject,
            template_name="verify_email",
            context=context,
        )

        if not sent:
            logger.warning("Failed to send verification email for user %s", user.guid)

        return sent

    async def _send_password_reset_email(self, user: User, app_name: str = "Streamarr") -> bool:
        """Generate a reset token and send the password reset email."""
        token = jwt_handler.create_password_reset_token(
            user_id=str(user.guid),
            email=user.email,
            password_hash=user.hashed_password,
        )

        app_url = get_app_url()
        i18n_raw = _get_email_i18n("password_reset", user)
        lang = (user.ui_language or "en-US")[:2].lower()

        # Replace {app_name} placeholder in i18n strings
        i18n = {k: v.replace("{app_name}", app_name) for k, v in i18n_raw.items()}
        subject = i18n.get("subject", f"Reset your password — {app_name}")

        context = {
            "user_name": user.first_name or user.email,
            "reset_url": f"{app_url}/auth/reset-password#token={token}",
            "app_name": app_name,
            "app_url": app_url,
            "subject": subject,
            "lang": lang,
            "i18n": i18n,
        }

        sent = await email_service.send_email(
            to_email=user.email,
            subject=subject,
            template_name="password_reset",
            context=context,
        )

        if sent:
            logger.info("Password reset email sent to %s", user.email)
        else:
            logger.warning("Failed to send password reset email to %s", user.email)

        return sent

    def _create_token_pair(
        self, user: User, device_id: str | None = None, device_session: str | None = None
    ) -> tuple[str, str, int]:
        """Create access + refresh tokens. Returns (access_token, refresh_token, expires_in)."""
        token_data: dict[str, Any] = {"sub": str(user.guid)}
        if device_id:
            token_data["device_id"] = device_id
            if device_session:
                token_data["device_session"] = device_session

        access_token = jwt_handler.create_access_token(token_data)
        refresh_token = jwt_handler.create_refresh_token(token_data)
        expires_in = settings.oidc.jwt_access_token_expire_minutes * 60
        return access_token, refresh_token, expires_in

    # ── Local Login ──────────────────────────────────────────────────────

    async def complete_device_login(
        self, user: User, device_id: str | None, device_info: dict | None, client_ip: str | None
    ) -> tuple[str, str, int]:
        # Update last login
        user.last_login = datetime.now(UTC)
        await self.db.commit()

        # Older clients omit the ID. Give each sign-in its own revocable device
        # rather than grouping all anonymous clients under one shared identity.
        device_id = device_id or str(uuid_mod.uuid4())
        from streamarr.modules.devices.services.device import DeviceService

        device = await DeviceService(self.db).get_or_create_device(
            user_id=user.guid,
            device_id=device_id,
            device_info=device_info,
            ip_address=client_ip,
        )

        return self._create_token_pair(
            user, device_id, str(device.session_id) if device.session_id else None
        )

    async def local_login(
        self,
        email: str,
        password: str,
        device_id: str | None = None,
        device_info: dict | None = None,
        client_ip: str | None = None,
    ) -> tuple[User, str, str, int]:
        """
        Authenticate a local user.
        Returns (user, access_token, refresh_token, expires_in).

        Raises ValueError with codes:
            "local_auth_disabled", "invalid_credentials",
            "no_local_password", "user_inactive"
        """
        if not settings.oidc.local_auth_enabled:
            raise ValueError("local_auth_disabled")

        if "@" in email:
            result = await self.db.execute(select(User).where(User.email == email))
            user = result.scalar_one_or_none()
        else:
            # preferred_username is not a unique identifier. Never pick one
            # account when two local or federated identities share a name.
            matches = (await self.db.scalars(
                select(User).where(func.lower(User.preferred_username) == email.lower()).limit(2)
            )).all()
            user = matches[0] if len(matches) == 1 else None

        if not user:
            # Don't leak account existence at WARN; INFO is enough for ops.
            # Spend the same hashing work as a real verify so the response time
            # doesn't distinguish unknown emails from registered ones, and use
            # the same generic error code.
            await jwt_handler.verify_password_async(password, _DUMMY_PASSWORD_HASH)
            logger.info("Local login failed for unknown or ambiguous account")
            raise ValueError("invalid_credentials")

        if not user.hashed_password:
            # Account exists but is OIDC-only. Don't reveal that distinction:
            # equalize timing and return the same generic error as a bad
            # password / unknown email.
            await jwt_handler.verify_password_async(password, _DUMMY_PASSWORD_HASH)
            logger.info("Local login refused (no local password) user=%s", user.guid)
            raise ValueError("invalid_credentials")

        if not await jwt_handler.verify_password_async(password, user.hashed_password):
            logger.warning(
                "Local login failed (bad password) user=%s ip=%s",
                user.guid, client_ip or "-",
            )
            raise ValueError("invalid_credentials")

        if not user.is_active:
            logger.warning("Local login refused (user inactive) user=%s", user.guid)
            raise ValueError("user_inactive")

        if not user.email_verified:
            logger.info("Local login refused (email not verified) user=%s", user.guid)
            raise ValueError("email_not_verified")

        access_token, refresh_token, expires_in = await self.complete_device_login(
            user, device_id, device_info, client_ip
        )
        logger.info(
            "Local login success user=%s email=%s device=%s ip=%s",
            user.guid, user.email, device_id or "-", client_ip or "-",
        )
        return user, access_token, refresh_token, expires_in

    # ── Registration ─────────────────────────────────────────────────────

    @staticmethod
    def _validate_registration_input(
        email: str, password: str | None, first_name: str, last_name: str
    ) -> str:
        """
        Validate registration fields. Returns the normalised email.

        Raises ValueError with codes:
            "invalid_email", "weak_password", "name_required"
        """
        email = email.strip().lower()
        if not email or "@" not in email or len(email) > 254:
            raise ValueError("invalid_email")

        if password and settings.oidc.local_auth_enabled:
            validate_password_strength(password)

        if not first_name.strip() or not last_name.strip():
            raise ValueError("name_required")

        return email

    async def _validate_and_consume_invite(self, invite_token: str, email: str):
        """
        Verify the invite token, check for duplicate email, and mark the
        invite as used.

        Returns (invite, invite_result).

        Raises ValueError with codes:
            "invalid_invite_token", "invite_invalid_or_expired",
            "email_exists", "invite_use_failed"
        """
        from streamarr.modules.users.services.invite import InviteService

        invite_data = jwt_handler.verify_invite_token(invite_token)
        if not invite_data:
            raise ValueError("invalid_invite_token")

        invite_service = InviteService(self.db)
        invite = await invite_service.get_valid_by_token(invite_token)
        if not invite:
            raise ValueError("invite_invalid_or_expired")

        # Check duplicate email
        stmt = select(User).where(func.lower(User.email) == email)
        result = await self.db.execute(stmt)
        if result.scalar_one_or_none():
            raise ValueError("email_exists")

        # Atomically consume one use. use_invite() performs a guarded UPDATE, so
        # a concurrent registration that raced past get_valid_by_token above
        # loses here (rowcount 0 -> None) and is rejected as exhausted.
        invite_result = await invite_service.use_invite(invite.guid, None)
        if not invite_result:
            raise ValueError("invite_use_failed")

        return invite, invite_result

    async def _create_registered_user(
        self,
        email: str,
        password: str | None,
        first_name: str,
        last_name: str,
        preferred_username: str | None,
        ui_language: str | None,
        audio_languages: list[str] | None,
        subtitle_language: str | None,
    ) -> User:
        """Create and persist a new locally-registered user."""
        new_user = User(
            email=email,
            first_name=first_name.strip(),
            last_name=last_name.strip(),
            preferred_username=preferred_username,
            is_active=True,
            is_superuser=False,
            last_login=datetime.now(UTC),
            ui_language=ui_language or "en-US",
            audio_languages=audio_languages or ["en"],
            subtitle_language=subtitle_language,
        )

        if password and settings.oidc.local_auth_enabled:
            new_user.hashed_password = await jwt_handler.hash_password_async(password)

        self.db.add(new_user)
        try:
            await self.db.commit()
        except IntegrityError:
            # Unique-constraint on ``email`` — two concurrent registrations
            # raced and the pre-check both passed. Rollback + translate to
            # the same ValueError code as the pre-check.
            await self.db.rollback()
            logger.info("Concurrent registration collided on email=%s", email)
            raise ValueError("email_exists")
        await self.db.refresh(new_user)
        return new_user

    async def _link_invite_and_befriend(self, invite, invite_result, new_user: User) -> None:
        """Link the invite to the new user and auto-befriend with the inviter."""
        from streamarr.modules.users.services.friendship import FriendshipService

        invite_result.used_by_user_id = new_user.guid
        await self.db.commit()

        if invite.created_by_user_id:
            try:
                await FriendshipService(self.db).create_accepted(
                    user_a_id=invite.created_by_user_id,
                    user_b_id=new_user.guid,
                )
            except Exception as e:
                logger.warning("Failed to auto-befriend with inviter: %s", e)

    async def register_with_invite(
        self,
        email: str,
        password: str | None,
        first_name: str,
        last_name: str,
        invite_token: str,
        preferred_username: str | None = None,
        ui_language: str | None = None,
        audio_languages: list[str] | None = None,
        subtitle_language: str | None = None,
    ) -> User:
        """
        Register a new user with an invite token.
        Return the user pending email verification without creating a session.

        Raises ValueError with codes:
            "invites_disabled", "invalid_email", "weak_password",
            "name_required", "invalid_invite_token",
            "invite_invalid_or_expired", "email_exists", "invite_use_failed"
        """
        if not settings.invites.enabled:
            raise ValueError("invites_disabled")

        email = self._validate_registration_input(email, password, first_name, last_name)
        invite, invite_result = await self._validate_and_consume_invite(invite_token, email)

        new_user = await self._create_registered_user(
            email, password, first_name, last_name,
            preferred_username, ui_language, audio_languages, subtitle_language,
        )

        await self._link_invite_and_befriend(invite, invite_result, new_user)

        logger.info(
            "New user registered (pending email verification): %s (invited by %s)",
            email, invite.created_by_user_id,
        )

        # No tokens are issued until the email is verified (hard gate). Send the
        # welcome & verification emails so the user can confirm their address.
        app_name = await self._get_site_name()
        await self._send_welcome_email(new_user, app_name=app_name)
        await self._send_verification_email(new_user, app_name=app_name)

        return new_user

    async def register_open(
        self,
        email: str,
        password: str | None,
        first_name: str,
        last_name: str,
        preferred_username: str | None = None,
        ui_language: str | None = None,
        audio_languages: list[str] | None = None,
        subtitle_language: str | None = None,
    ) -> User:
        """
        Register a new user without an invite (open registration).
        Return the user pending email verification without creating a session.

        Raises ValueError with codes:
            "open_registration_disabled", "invalid_email", "weak_password",
            "name_required", "email_exists"
        """
        if settings.oidc.open_registration is not True:
            raise ValueError("open_registration_disabled")
        if settings.oidc.local_auth_enabled and not password:
            raise ValueError("weak_password")

        email = self._validate_registration_input(email, password, first_name, last_name)

        # Check duplicate email
        stmt = select(User).where(func.lower(User.email) == email)
        result = await self.db.execute(stmt)
        if result.scalar_one_or_none():
            raise ValueError("email_exists")

        new_user = await self._create_registered_user(
            email, password, first_name, last_name,
            preferred_username, ui_language, audio_languages, subtitle_language,
        )

        logger.info("New user registered (open, pending email verification): %s", email)

        # No tokens are issued until the email is verified (hard gate).
        app_name = await self._get_site_name()
        await self._send_welcome_email(new_user, app_name=app_name)
        await self._send_verification_email(new_user, app_name=app_name)

        return new_user

    # ── Email Verification ───────────────────────────────────────────────

    async def verify_email(self, token: str) -> dict[str, str]:
        """
        Verify a user's email using a verification token.
        Returns {"message": "..."}.

        Raises ValueError with codes:
            "invalid_or_expired_token", "invalid_token_payload",
            "user_not_found", "email_mismatch"
        """
        payload = jwt_handler.verify_email_verify_token(token)
        if not payload:
            raise ValueError("invalid_or_expired_token")

        user_id = payload.get("sub")
        token_email = payload.get("email")
        if not user_id or not token_email:
            raise ValueError("invalid_token_payload")

        stmt = select(User).where(User.guid == uuid_mod.UUID(user_id)).with_for_update().execution_options(populate_existing=True)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()
        if not user:
            raise ValueError("user_not_found")
        if payload.get("email_change") is True:
            if (not user.is_active or user.oidc_sub or not user.pending_email_change_id
                or str(user.pending_email_change_id) != payload.get("jti")):
                raise ValueError("invalid_or_expired_token")
            if await self.db.scalar(select(User.guid).where(func.lower(User.email) == token_email.lower(), User.guid != user.guid)):
                raise ValueError("email_mismatch")
            user.pending_email_change_id = None
            user.email = token_email.lower()
            user.email_verified = True
            user.token_valid_after = datetime.now(UTC)
            try:
                await self.db.commit()
            except IntegrityError as exc:
                await self.db.rollback()
                raise ValueError("email_mismatch") from exc
            await revoke_user_refresh_tokens(user.guid)
            return {"message": "Email verified successfully"}

        if user.email_verified:
            return {"message": "Email already verified"}

        if user.email.lower() != token_email.lower():
            raise ValueError("email_mismatch")

        user.email_verified = True
        await self.db.commit()

        logger.info("Email verified for user %s (%s)", user.guid, user.email)
        return {"message": "Email verified successfully"}

    async def resend_verification_email(self, user: User) -> dict[str, str]:
        """
        Resend email verification to user. Returns {"message": "..."}.

        Raises ValueError with codes: "send_failed"
        """
        if user.email_verified:
            return {"message": "Email already verified"}

        app_name = await self._get_site_name()
        sent = await self._send_verification_email(user, app_name=app_name)
        if not sent:
            raise ValueError("send_failed")

        return {"message": "Verification email sent"}

    async def resend_verification_by_email(self, email: str) -> dict[str, str]:
        """Public resend keyed by email (unverified users hold no token yet).

        Always returns the same message regardless of whether the account
        exists or is already verified, so it can't be used to enumerate users.
        """
        generic = {
            "message": "If an unverified account with that email exists, a new "
            "verification link has been sent."
        }
        if not email:
            return generic
        stmt = select(User).where(func.lower(User.email) == email.strip().lower())
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()
        if user and not user.email_verified:
            app_name = await self._get_site_name()
            await self._send_verification_email(user, app_name=app_name)
        return generic

    # ── Password Reset ───────────────────────────────────────────────────

    async def request_password_reset(self, email: str) -> dict[str, str]:
        """
        Send a password reset email if the user exists and is eligible.
        Always returns a generic message (anti-enumeration).

        Raises ValueError with codes: "local_auth_disabled"
        """
        if not settings.oidc.local_auth_enabled:
            logger.warning("Password reset refused: local auth disabled (email=%s)", email)
            raise ValueError("local_auth_disabled")

        email = email.strip().lower()
        stmt = select(User).where(func.lower(User.email) == email)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if user and user.hashed_password and user.is_active:
            app_name = await self._get_site_name()
            await self._send_password_reset_email(user, app_name=app_name)
            logger.info("Password reset email sent for user=%s", user.guid)
        else:
            logger.info("Password reset requested for unknown/ineligible email: %s", email)

        return {"message": "If an account with that email exists, a reset link has been sent."}

    async def change_password(self, user: User, new_password: str) -> None:
        """Apply the same policy and account-wide revocation to changes and resets."""
        validate_password_strength(new_password)
        user.pending_email_change_id = None
        user.hashed_password = await jwt_handler.hash_password_async(new_password)
        user.token_valid_after = datetime.now(UTC)
        await self.db.commit()
        await revoke_user_refresh_tokens(user.guid)
        logger.info("Changed password for user %s", user.guid)

    async def reset_password(self, token: str, new_password: str) -> dict[str, str]:
        """
        Reset a user's password using a valid reset token.
        Returns {"message": "..."}.

        Raises ValueError with codes:
            "local_auth_disabled", "invalid_or_expired_token",
            "invalid_token_payload", "user_not_found",
            "email_mismatch", "weak_password"
        """
        if not settings.oidc.local_auth_enabled:
            raise ValueError("local_auth_disabled")

        payload = jwt_handler.verify_password_reset_token(token)
        if not payload:
            logger.warning("Password reset attempted with invalid/expired token")
            raise ValueError("invalid_or_expired_token")

        user_id = payload.get("sub")
        token_email = payload.get("email")
        if not user_id or not token_email:
            logger.warning("Password reset token has incomplete payload")
            raise ValueError("invalid_token_payload")

        stmt = select(User).where(User.guid == uuid_mod.UUID(user_id)).with_for_update().execution_options(populate_existing=True)
        result = await self.db.execute(stmt)
        user = result.scalar_one_or_none()

        if not user:
            logger.warning("Password reset token referenced unknown user=%s", user_id)
            raise ValueError("user_not_found")

        if user.email.lower() != token_email.lower():
            logger.warning(
                "Password reset rejected: token email mismatch user=%s", user.guid,
            )
            raise ValueError("email_mismatch")

        # Single-use enforcement: the token carries a fingerprint of the
        # password hash it was issued against. If the password has since
        # changed (including by a prior successful use of this same link) the
        # fingerprint no longer matches and the token is rejected.
        token_pwf = payload.get("pwf")
        if token_pwf is not None and token_pwf != jwt_handler.password_fingerprint(
            user.hashed_password
        ):
            logger.warning(
                "Password reset rejected: token already used or stale user=%s",
                user.guid,
            )
            raise ValueError("invalid_or_expired_token")

        await self.change_password(user, new_password)
        return {"message": "Password has been reset successfully"}

    # ── OIDC User Management ─────────────────────────────────────────────

    async def _update_user_from_oidc(self, user: User, user_data: dict[str, Any]) -> User:
        """Refresh profile claims without changing the owner of the account."""
        if not user.is_active:
            raise ValueError("user_inactive")
        # A local upload or explicit choice of initials takes priority on every login.
        if user.picture != "" and not (user.picture or "").startswith(PICTURE_PREFIX):
            if user_data.get("picture") is not None:
                user.picture = user_data["picture"]
        for field in ("first_name", "last_name", "preferred_username", "locale", "groups"):
            if user_data.get(field) is not None:
                setattr(user, field, user_data[field])
        if user_data.get("email_verified") is True and user_data.get("email"):
            email = user_data["email"].strip().lower()
            if email != user.email.lower():
                occupied = await self.db.scalar(
                    select(User.guid).where(func.lower(User.email) == email, User.guid != user.guid)
                )
                if occupied:
                    raise ValueError("oidc_identity_conflict")
                user.email = email
            user.email_verified = True
        user.last_login = datetime.now(UTC)
        try:
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            raise ValueError("oidc_identity_conflict") from exc
        await self.db.refresh(user)
        return user

    def _create_oidc_user_model(self, user_data: dict[str, Any]) -> User:
        """Build a new User model from OIDC claims (does not persist)."""
        email = user_data["email"].strip().lower()
        fallback_name = user_data.get("preferred_username") or email.split("@")[0]
        return User(
            email=email,
            first_name=user_data.get("first_name") or fallback_name,
            last_name=user_data.get("last_name") or "",
            oidc_sub=user_data["oidc_sub"],
            oidc_provider=user_data["oidc_provider"],
            preferred_username=user_data.get("preferred_username"),
            picture=user_data.get("picture"),
            locale=user_data.get("locale"),
            groups=user_data.get("groups"),
            is_active=settings.oidc.default_user_active,
            is_superuser=settings.oidc.default_user_superuser,
            email_verified=user_data.get("email_verified") is True,
            last_login=datetime.now(UTC),
        )

    async def get_or_create_oidc_user(self, user_data: dict[str, Any]) -> User:
        """Resolve by issuer and subject. Only an unclaimed OIDC-only account
        may be activated by its matching provider-verified address.
        """
        subject = user_data.get("oidc_sub")
        if not isinstance(subject, str) or not subject.strip():
            raise ValueError("missing_oidc_sub")
        issuer = user_data.get("oidc_provider")
        user = await self.db.scalar(
            select(User).where(User.oidc_sub == subject)
            .with_for_update().execution_options(populate_existing=True)
        )
        if user:
            if not issuer or issuer != user.oidc_provider:
                raise ValueError("oidc_identity_conflict")
            return await self._update_user_from_oidc(user, user_data)

        email = user_data.get("email")
        if isinstance(email, str):
            email = email.strip().lower()
        if email:
            provisioned = await self.db.scalar(
                select(User).where(func.lower(User.email) == email)
                .with_for_update().execution_options(populate_existing=True)
            )
            if provisioned:
                if user_data.get("email_verified") is not True:
                    raise ValueError("oidc_email_unverified")
                if not issuer or provisioned.oidc_sub or provisioned.oidc_provider or provisioned.hashed_password:
                    raise ValueError("oidc_identity_conflict")
                if not provisioned.is_active:
                    raise ValueError("user_inactive")
                provisioned.pending_email_change_id = None
                provisioned.oidc_sub = subject
                provisioned.oidc_provider = issuer
                return await self._update_user_from_oidc(provisioned, user_data)

        if not settings.oidc.auto_register_users:
            raise ValueError("registration_disabled")
        if not email:
            raise ValueError("email_required")
        if not issuer:
            raise ValueError("oidc_identity_conflict")
        if user_data.get("email_verified") is not True:
            raise ValueError("oidc_email_unverified")

        new_user = self._create_oidc_user_model(user_data)
        self.db.add(new_user)
        try:
            await self.db.commit()
        except IntegrityError as exc:
            await self.db.rollback()
            raise ValueError("oidc_identity_conflict") from exc
        await self.db.refresh(new_user)
        return new_user
