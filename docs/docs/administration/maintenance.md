---
description: Inspect Taskiq runs, export server settings, distinguish JSON transfers from PostgreSQL backups and prepare a Streamarr recovery test.
---

# Maintenance and backups

## Background tasks

Open **Administration → Tasks**. Check **Running tasks** before starting another job. Open **Run History** to find the start time, status, duration and message for a run. Review the details of failed scans before retrying.

If a task stays queued, check the worker and queue services. If scheduled runs never appear, check the scheduler. For a live playback issue, start with [Active Sessions](dashboard.md#active-playbacks) and [Logs](monitoring.md#logs).

## Backups

Choose a backup based on what you need to recover.

| Goal | Use | Keep separately |
| --- | --- | --- |
| Move server preferences | **Settings → Backups → Export settings** | Credentials and files |
| Transfer selected database records | **Export database** and the database preview | A complete database backup |
| Recover PostgreSQL after data loss | A verified PostgreSQL dump or a consistent database snapshot | Server secrets, deployment configuration and file storage |
| Recover the whole installation | A tested [Compose backup](../getting-started/installation.md#updates-and-recovery) including persistent data | Media and other mounts outside that data directory |

### Transfer settings or records

1. Open **Administration → Settings → Backups**. Export settings or database records and save the JSON privately. Check row counts, redactions and any truncated tables.
2. On the destination, take a backup first. Paste the JSON into **Paste backup JSON**. Leave **Skip redacted credentials** on.
3. For database records, leave **Check database only** on and choose **Check database**. Review errors and planned changes. Turn the check off only when ready to apply a verified import.
4. For settings, review the keys before selecting **Apply settings**. This action writes immediately. Re-enter credentials omitted by the export and test the affected services.

!!! warning "Destructive synchronization"
    **Delete missing rows** can delete destination data absent from the source. Keep it off for a normal transfer, especially if a table was truncated. A JSON import can partially succeed. Test it on an isolated copy first.

### PostgreSQL archives

The scheduled database task runs at `02:00` on the scheduler’s clock. Confirm a successful task and a recent file on disk. A configured [Link backup](link.md#backups-via-link) can also use this archive.

| Administrator endpoint | Purpose |
| --- | --- |
| `GET /api/backups/disaster-recovery/status` | Check the availability of `pg_dump` and the configured destination. |
| `POST /api/backups/disaster-recovery/pg-dump` | Request a custom-format PostgreSQL archive on the server. |
| `GET /api/backups/media-manifest` | Export a file inventory. This contains paths and metadata, not media bytes. |

The default output directory is `/backups` inside the container. Standard Compose mounts it from `DATA_DIR/backups`. Copy archives to protected storage outside the host. A database dump can contain sensitive account information.

### Test a restore

Use a separate project, storage directory and database. Do not mount live writable paths in the test stack. Keep outgoing integrations, scheduled jobs and downloads disabled while verifying a copy.

- Check the archive with `pg_restore --list`, then test a full restore into an empty compatible PostgreSQL database.
- Restore the matching server secrets, configuration and media paths. Start the matching application version before testing an upgrade.
- Confirm sign-in, library counts and a known file. Test a saved position and an existing list. Rebuild the external search index if needed.
- Record the working restore procedure and the date of the last successful test.

## Storage cleanup

Check **Dashboard → Media catalog → Analyze disk usage** and [System health](monitoring.md). Look at free space on the actual disk behind each path.

The worker schedules temporary-file cleanup every 15 minutes and storage cleanup every six hours. Before starting a manual cleanup, check for active transcodes, pending imports and downloaded files [registered in place](acquisition.md#inspect-and-recover-files). Keep a recovery copy before removing library files, clearing trash or changing retention rules.
