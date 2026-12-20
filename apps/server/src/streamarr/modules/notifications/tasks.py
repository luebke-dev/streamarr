import logging

from streamarr.core.database import sessionmanager
from streamarr.infrastructure.messaging.broker import broker
from streamarr.infrastructure.messaging.email import email_service
from streamarr.modules.notifications.services.notification import NotificationService

# Unified media models
from streamarr.modules.users.models.user import User

logger = logging.getLogger(__name__)


@broker.task(task_name="streamarr.worker:send_notification_email")
async def send_notification_email(notification_id: str) -> None:
    """Send notification email asynchronously."""
    try:
        async with sessionmanager.session() as db:
            notification_service = NotificationService(db)
            notification = await notification_service.get_by_id(notification_id)

            if not notification:
                logger.error("Notification %s not found", notification_id)
                return

            if not notification.send_email:
                logger.info(
                    "Notification %s has send_email=False, skipping", notification_id
                )
                return

            # Get user
            user = await db.get(User, notification.user_id)
            if not user:
                logger.error("User %s not found", notification.user_id)
                await notification_service.mark_as_sent(
                    notification_id, success=False, error_message="User not found"
                )
                return

            # Resolve i18n for notification email
            from streamarr.modules.auth.services.auth import _get_email_i18n
            from streamarr.modules.settings.services.store import SettingsService

            i18n = _get_email_i18n("notification", user)
            lang = (user.ui_language or "en-US")[:2].lower()
            try:
                app_name = await SettingsService(db).get(
                    "system.site_name", "Streamarr"
                )
            except Exception:
                app_name = "Streamarr"

            # Replace {app_name} placeholder in i18n strings
            i18n = {k: v.replace("{app_name}", app_name) for k, v in i18n.items()}

            # Send email
            success = await email_service.send_notification_email(
                to_email=user.email,
                subject=notification.subject,
                message=notification.message,
                notification_type=notification.notification_type.value,
                i18n=i18n,
                lang=lang,
                app_name=app_name,
            )

            # Update notification status
            if success:
                await notification_service.mark_as_sent(notification_id, success=True)
                logger.info(
                    "Notification email sent successfully to %s: %s",
                    user.email,
                    notification.subject,
                )
            else:
                await notification_service.mark_as_sent(
                    notification_id,
                    success=False,
                    error_message="Failed to send email",
                )
                logger.error(
                    "Failed to send notification email to %s: %s",
                    user.email,
                    notification.subject,
                )

    except Exception as e:
        logger.error("Error sending notification email %s: %s", notification_id, e)
        async with sessionmanager.session() as db:
            notification_service = NotificationService(db)
            await notification_service.mark_as_sent(
                notification_id, success=False, error_message=str(e)
            )
