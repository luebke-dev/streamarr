from pydantic import BaseModel, Field


class NotificationEventDefinition(BaseModel):
    """Discoverable notification event shape for admin configuration."""

    event_type: str
    name: str
    description: str
    payload_schema: dict = Field(default_factory=dict)
    default_severity: str = "info"


EVENT_DEFINITIONS: list[NotificationEventDefinition] = [
    NotificationEventDefinition(
        event_type="activity.created",
        name="Activity Created",
        description="A durable server activity log entry was created.",
        payload_schema={
            "severity": {"type": "string", "required": False},
            "message": {"type": "string", "required": True},
            "entity_type": {"type": "string", "required": False},
            "entity_guid": {"type": "string", "required": False},
            "actor_guid": {"type": "string", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="task.failed",
        name="Task Failed",
        description="A scheduled or worker task failed.",
        payload_schema={
            "severity": {"type": "string", "required": False},
            "task_id": {"type": "string", "required": True},
            "message": {"type": "string", "required": False},
        },
        default_severity="error",
    ),
    NotificationEventDefinition(
        event_type="task.completed",
        name="Task Completed",
        description="A scheduled or worker task completed.",
        payload_schema={
            "task_id": {"type": "string", "required": True},
            "run_id": {"type": "string", "required": False},
            "message": {"type": "string", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="library.scan",
        name="Library Scan",
        description="A library scan completed.",
        payload_schema={
            "library_guid": {"type": "string", "required": False},
            "library_type": {"type": "string", "required": False},
            "discovered_count": {"type": "integer", "required": False},
            "added": {"type": "integer", "required": False},
            "updated": {"type": "integer", "required": False},
            "removed": {"type": "integer", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="library.scan_failed",
        name="Library Scan Failed",
        description="A library scan failed without removing existing assignments.",
        payload_schema={
            "library_guid": {"type": "string", "required": False},
            "library_type": {"type": "string", "required": False},
            "error": {"type": "string", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="library.refresh",
        name="Library Refresh",
        description="A library refresh completed.",
        payload_schema={
            "library_guid": {"type": "string", "required": False},
            "library_type": {"type": "string", "required": False},
            "discovered_count": {"type": "integer", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="metadata.manual_update",
        name="Metadata Updated",
        description="A media item's metadata was manually changed.",
        payload_schema={
            "entity_guid": {"type": "string", "required": False},
            "updated_fields": {"type": "array", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="metadata.identify_apply",
        name="Metadata Identify Applied",
        description="A provider identify result was applied to a media item.",
        payload_schema={
            "entity_guid": {"type": "string", "required": False},
            "provider": {"type": "string", "required": False},
            "provider_id": {"type": "string", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="metadata.images_update",
        name="Artwork Updated",
        description="A media item's artwork was changed.",
        payload_schema={
            "entity_guid": {"type": "string", "required": False},
            "updated_fields": {"type": "array", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="subtitle.download",
        name="Subtitle Downloaded",
        description="A subtitle provider result was attached to a media item.",
        payload_schema={
            "provider": {"type": "string", "required": True},
            "provider_id": {"type": "string", "required": True},
            "subtitle_id": {"type": "string", "required": False},
            "language": {"type": "string", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="subtitle.upload",
        name="Subtitle Uploaded",
        description="A user uploaded subtitle text for a media item.",
        payload_schema={
            "subtitle_id": {"type": "string", "required": False},
            "language": {"type": "string", "required": False},
            "format": {"type": "string", "required": False},
            "file_name": {"type": "string", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="offline.item_update",
        name="Offline Item Updated",
        description="A device offline-sync item changed state.",
        payload_schema={
            "device_id": {"type": "string", "required": False},
            "media_guid": {"type": "string", "required": True},
            "status": {"type": "string", "required": True},
        },
    ),
    NotificationEventDefinition(
        event_type="offline.sync_request",
        name="Offline Sync Requested",
        description="A media item was queued for offline availability on a device.",
        payload_schema={
            "device_id": {"type": "string", "required": False},
            "media_guid": {"type": "string", "required": True},
            "status": {"type": "string", "required": True},
        },
    ),
    NotificationEventDefinition(
        event_type="session.command",
        name="Session Command",
        description="A remote control command was sent to a device session.",
        payload_schema={
            "device_id": {"type": "string", "required": True},
            "command": {"type": "string", "required": True},
            "status": {"type": "string", "required": True},
        },
    ),
    NotificationEventDefinition(
        event_type="session.capabilities",
        name="Session Capabilities",
        description="A client device updated its playback/control capabilities.",
        payload_schema={
            "device_id": {"type": "string", "required": True},
            "supported_commands": {"type": "array", "required": False},
            "supports_play_queue": {"type": "boolean", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="session.user_add",
        name="Session User Added",
        description="A user was attached to a collaborative device session.",
        payload_schema={
            "device_id": {"type": "string", "required": True},
            "target_user_guid": {"type": "string", "required": True},
        },
    ),
    NotificationEventDefinition(
        event_type="session.user_remove",
        name="Session User Removed",
        description="A user was detached from a collaborative device session.",
        payload_schema={
            "device_id": {"type": "string", "required": True},
            "target_user_guid": {"type": "string", "required": True},
        },
    ),
    NotificationEventDefinition(
        event_type="cast.command",
        name="Cast Command",
        description="A command was sent to a configured cast target.",
        payload_schema={
            "target_id": {"type": "string", "required": True},
            "protocol": {"type": "string", "required": True},
            "command": {"type": "string", "required": True},
        },
    ),
    NotificationEventDefinition(
        event_type="cast.targets_update",
        name="Cast Targets Updated",
        description="The configured cast target registry was changed.",
        payload_schema={"count": {"type": "integer", "required": False}},
    ),
    NotificationEventDefinition(
        event_type="backup.database_export",
        name="Database Backup Exported",
        description="A database backup export was generated.",
        payload_schema={
            "table_counts": {"type": "object", "required": False},
            "include_secrets": {"type": "boolean", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="backup.database_restore",
        name="Database Backup Restored",
        description="A database backup restore was applied.",
        payload_schema={
            "table_counts": {"type": "object", "required": False},
            "delete_missing": {"type": "boolean", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="backup.media_manifest_copy",
        name="Media Manifest Copy",
        description="Media files were copied from a backup manifest.",
        payload_schema={
            "dry_run": {"type": "boolean", "required": False},
            "copied": {"type": "integer", "required": False},
            "failed": {"type": "integer", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="settings.network_update",
        name="Network Settings Updated",
        description="Network or SSL settings were changed.",
        payload_schema={
            "changed_fields": {"type": "array", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="api_key.created",
        name="API Key Created",
        description="An API key was created.",
        payload_schema={
            "entity_guid": {"type": "string", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="api_key.revoked",
        name="API Key Revoked",
        description="An API key was revoked.",
        payload_schema={
            "entity_guid": {"type": "string", "required": False},
        },
    ),
    NotificationEventDefinition(
        event_type="branding.update",
        name="Branding Updated",
        description="Public branding configuration was changed.",
        payload_schema={
            "changed_fields": {"type": "array", "required": False},
        },
    ),
]
