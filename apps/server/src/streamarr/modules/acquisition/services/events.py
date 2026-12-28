"""Media activity that must survive changes to the job queue and local inventory."""

import json
from pathlib import Path

from streamarr.modules.admin.models.activity_log import ActivityLog

# This allowlist is deliberately independent of the admin activity feed. Never
# return arbitrary audit messages, configuration data or paths to backup files.
FILE_EVENTS = (
    "media.download",
    "media.failure",
    "media.import",
    "media.installation",
    "media.manual_import",
    "media.scan",
    "media.missing",
    "media.removed",
    "media.duplicate",
    "media.expired",
    "media.upgrade",
    "media.restore",
    "media.optimize",
    "media.recovery_expired",
)


def record(db, guid, event, message, *, details=None):
    """Keep the per-title audit trail independent of transient download rows."""
    db.add(
        ActivityLog(
            entity_type="media_item",
            entity_guid=guid,
            event_type="media." + event,
            message=message[:1000],
            extra_data=json.dumps(details) if details else None,
        )
    )


def record_file(db, media_guid, event: str, path: str) -> None:
    record(db, media_guid, event, f"{event} · {Path(path).name}")
