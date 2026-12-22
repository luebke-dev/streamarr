"""Installation service for initial system setup."""

import logging

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from streamarr.modules.auth.security.jwt_handler import jwt_handler
from streamarr.modules.auth.security.password import validate_password_strength
from streamarr.modules.settings.models.setting import (
    INSTALLATION_KEYS,
    WIZARD_COMPLETED,
    Setting,
)
from streamarr.modules.settings.services.store import DEFAULT_LOCALE, SettingsService
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)


class InstallationService:
    """Service for performing initial system setup."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def lock(self) -> None:
        # Serialize first-admin creation, wizard updates and completion across workers.
        if self.db.get_bind().dialect.name == "postgresql":
            await self.db.execute(text("SELECT pg_advisory_xact_lock(734008910)"))

    async def state(self) -> tuple[bool, bool]:
        """Return (has users, wizard closed), reading the latest committed state.

        A new install explicitly opens onboarding in the first user's transaction.
        Older installations with users and no marker have already been installed.
        Never reopen setup if all users are removed later.
        """
        has_users = await self.db.scalar(select(User.guid).limit(1)) is not None
        rows = await self.db.execute(
            select(Setting.key, Setting.value).where(Setting.key.in_(INSTALLATION_KEYS))
        )
        markers = dict(rows.all())
        if not has_users:
            return False, bool(markers)
        return True, markers.get(WIZARD_COMPLETED) is not False

    async def perform_initial_setup(
        self,
        *,
        email: str,
        password: str,
        first_name: str,
        last_name: str,
        site_name: str | None = "Streamarr",
        locale: str | None = DEFAULT_LOCALE,
        graphics: dict | None = None,
    ) -> User:
        """Create the first admin user and configure basic system settings.

        This method:
        1. Creates the first admin user with hashed password
        2. Configures system settings (site name, locale)
        3. Marks the system as installed

        Args:
            email: Admin user email
            password: Admin user password (plaintext, will be hashed)
            first_name: Admin user first name
            last_name: Admin user last name
            site_name: Site name setting
            locale: System locale setting

        Returns:
            The created admin User object

        Raises:
            Exception: If setup fails (caller should handle rollback)
        """
        logger.info("Starting initial setup for admin email=%s locale=%s", email, locale)

        # Defense-in-depth: enforce password policy at the service layer so
        # direct callers (scripts, admin tooling) can't bypass the API schema.
        validate_password_strength(password)

        # Create the first admin user
        hashed_password = await jwt_handler.hash_password_async(password)

        admin_user = User(
            email=email,
            first_name=first_name,
            last_name=last_name,
            hashed_password=hashed_password,
            is_active=True,
            is_superuser=True,  # First user is always admin
            email_verified=True,  # Admin created during install is auto-verified
            ui_language=locale,
        )

        self.db.add(admin_user)
        await self.db.flush()
        logger.info("Created admin user email=%s id=%s", email, admin_user.guid)

        # set_many commits the initial account and all its settings atomically.
        await SettingsService(self.db).set_many(
            {
                **(graphics or {}),
                **({"system.site_name": site_name} if site_name else {}),
                **({"system.locale": locale} if locale else {}),
                "system.installed": True,
                "system.installed_at": str(admin_user.created_at),
                WIZARD_COMPLETED: False,
            }
        )

        logger.info("Initial setup completed. Admin user created: %s", email)

        return admin_user
