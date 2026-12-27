---
description: Inspect active video, music and game sessions, review active downloads and compare the Streamarr media catalog with files on disk.
---

# Dashboard and sessions

Open **Administration → Dashboard**. The online count links to user management. Each activity panel shows its own count. On smaller screens, tap the arrow beside a heading for details. A connected device may be idle, and one user can have more than one playback.

## Playback statistics

Open **Administration → Statistics** to compare all users over 7, 30, 90 or 365 days. Filter by library to see what people play, which hours are busiest and how many playbacks overlapped. Select **Active time** to rank titles by measured duration. Select **Plays** to see popular titles ranked by unique users, then by plays. The most active accounts are ranked by measured time, then by plays. Select an account and open **Activity** for its charts.

Use **Connection** to compare direct playback traffic, Streamarr Link, TURN relays and offline files where available. For games, the selected WebRTC connection determines the transport even when the signalling channel uses Link. The charts distinguish display resolution from stream resolution. Codecs, network type and client are shown only when known, so a breakdown can add up to less than 100%.

[Active time](../user-guide/history.md#statistics) is stored with the playback history. Removing an entry also removes its measurements. These reports do not store IP addresses or send data to a third party.

## Active playbacks

The dashboard combines direct playback, direct streams, transcodes and games. Use **View All** or **Active Sessions** to inspect the full list and playback history. To check a [device session](user-management.md#devices-and-sessions), open **Users**, select an account and choose **Devices**.

1. Match the user, title and device. An episode can include both the show and episode title.
2. Check the playback type. For a transcode, review [conversion settings](transcoding.md). For a game, look for recent client statistics.
3. If you need to stop a session, check who is connected first. Ending a shared game disconnects all participants and can lose unsaved progress.

**Parked** games still use server resources. They appear in the list with a separate count and have no connected display. If a player rejoins before you confirm a stop, check the updated state before trying again.

For shared games, the last reporting device supplies the measurements. Samples expire after 15 seconds and disappear on disconnect. An empty value can mean no client has reported recently. Viewing these metrics gives no access to the game screen.

## Active downloads

This panel contains active transfers ordered by progress. Open [Downloads](downloaders.md#monitoring-the-download-queue) to see queued or paused transfers and speed controls. An empty dashboard panel does not imply an empty queue.

## System usage

The dashboard shows the latest sample even when nobody is playing anything. Each [Coordinator host](coordinator.md) has its own CPU, memory, network and GPU readings. Each GPU shows its load and video memory separately. Streamarr also reports the API host and its network traffic.

Choose **History** to [compare hosts](monitoring.md#system-health). When a game or transcode has a known host, its name appears in **Active playbacks**. The CPU and RAM in the expanded game details belong to the game container.

## Media catalog

Compare the library total with the number of items that have files. For music the count is in tracks. A catalog match can have a poster and details before a file exists.

Expand **Analyze disk usage** for the storage breakdown. Library, download and transcode directories can share a filesystem. Avoid adding their free-space readings together. A warning here is a reason to check [System health](monitoring.md) and [storage maintenance](maintenance.md) before starting more downloads.

## Configuration

Use the links to inspect indexers, downloaders and [Coordinator hosts](coordinator.md). Open a library from the media catalog to change its settings. The dashboard updates automatically. If data remains stale, check **Tasks** for a failed or delayed scan.
