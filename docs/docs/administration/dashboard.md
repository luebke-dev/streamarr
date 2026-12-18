---
description: Check server activity and view the status of your Streamarr installation from the administration dashboard.
---

# Admin Dashboard

Open **User Menu** → **Administration** with a superuser account.

## Library overview

Compare the number of catalog entries with the number that have files on the server. Check storage use per library before adding more content.

## Active streams

The dashboard combines direct playback, transcoding and games in one list. Open **Active Sessions** to inspect or end a session. Device sign-ins appear under **Devices** and in the user's details.

For shared games, the latest reporting device supplies the stream measurements. Samples expire after 15 seconds and disappear on disconnect. Monitoring requires the updated Lightrays server. It grants no access to join a game or view its screen.

## Active downloads

The downloads panel shows transfers in progress. Open the download manager to review queued or completed items.

## System health

Open [System health](monitoring.md) for recent resource usage and service checks. Use **Tasks** to inspect running jobs, their duration and any reported failures.

## Storage (Sidebar)

Disk usage overview:

- **Per library**: space consumed by each library directory, with bars showing the relative share
- **Downloads**: size of the download directory, plus the usage percentage of the underlying disk
- **Transcodes**: temporary transcode files, plus the usage percentage of the underlying disk

!!! tip
    If the transcode directory keeps growing, review your session cleanup settings under [Transcoding](transcoding.md) and the storage-cleanup task in [Maintenance & Backups](maintenance.md).
