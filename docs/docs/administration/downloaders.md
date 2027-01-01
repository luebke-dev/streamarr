---
description: Configure Usenet, BitTorrent and the optional YouTube service, set up WireGuard, enter NNTP credentials and check download progress and imports.
---

# Downloaders

An [indexer](indexers.md) finds releases. A downloader transfers the selected files. You can scan and play your own library without configuring either.

## The built-in downloader services

The [Compose installation](../getting-started/installation.md#included-services) starts the bundled services on its private network. **Administration → Downloaders** and the **Extensions** step during setup show discovered and configured downloaders in one list. A configured client replaces the matching suggestion. Another client of the same type at a different address has its own entry.

Streamarr checks availability automatically. To configure another instance, use **+** at the bottom right. Select **Use service** to review and save a detected client. For a service you already use, open its actions menu to edit or remove it. Search and sorting appear for lists of four or more downloaders.

| Service | Address inside the standard Compose network | Accepts |
| --- | --- | --- |
| Streamarr Usenet | `http://usenet-downloader:3000` | NZB releases. Requires an NNTP provider. |
| Streamarr Torrent | `http://torrent-downloader:3000` | Torrent links and magnet URIs. |
| Streamarr YouTube | `http://ytdlp-downloader:3000` | Matching music recordings and trailers from title metadata. |

Keep the service addresses private. Your browser and apps talk to the Streamarr API over HTTPS. Only the server contacts the downloaders using signed requests.

### Music and trailers from YouTube

Streamarr YouTube is off until you register it. Use it only when the source
and the rights holder allow the transfer, for example for your own or
licensed recordings. A listing in TMDB gives Streamarr a video ID. It
does not establish download rights.

1. In **Administration → Downloaders**, choose **Use service** on **Streamarr YouTube**. This service has a fixed internal address and requires no account or cookies.
2. If a VPN is required, set a unique [WireGuard profile](#wireguard-for-downloads) before saving. Search, inspection and transfer all follow the same network policy.
3. Save once. You can pause the service or set a speed limit from its card. The regular queue shows individual transfers.

When Streamarr looks for a recording, it searches YouTube Music alongside
the configured indexers. The search sends the artist, title and available
album name. An identifiable recording competes under the same quality
rules as other releases. Ambiguous results and alternate versions drop
out of automatic selection. A better existing copy stays in place.

For a movie or series, enable on-demand downloads in the library. Open
its details and choose **Watch trailer** (the clapperboard beside the
playback actions). Streamarr uses trailer metadata such as the video
IDs supplied by TMDB, considers your preferred languages and reuses a
local copy when available. It queues a missing trailer on the first
click and plays it after verification. Multiple viewers can wait for
the same job. Closing the player leaves the shared transfer in the queue.
Older titles may need a metadata refresh before the button appears.

The service accepts direct AAC audio in M4A up to 20 minutes and 96 MiB,
and H.264 video with AAC in MP4 up to 1080p, 10 minutes and 512 MiB.
A source that needs a login, DRM, a live stream or an unsupported format
may be unavailable. The downloader accepts neither arbitrary media URLs
nor credentials. No per-title confirmation is required.

### Read and control one queue

While this page is visible, the app requests one status snapshot per service every five seconds. The counters show active, queued, paused, completed, failed and cancelled jobs. Seeding appears separately when present. Usenet counts connections currently handling requests. Torrent counts connected peers. A job can stay active with no connection while it waits for the provider or processes files.

Choose **Pause** on a configured service to suspend that queue, including active transfers. The pause survives a service restart. Choose **Resume** to continue. Individually paused jobs stay paused. If storage is unavailable or full, restore it before resuming. Use [Downloads](#monitoring-the-download-queue) for individual jobs or for all queues at once.

### Usenet provider

1. Open **Streamarr Usenet → ⋮ → Edit**. Use the pencil icon during setup or when the service still needs credentials. Expand **Usenet provider (NNTP)** if it is collapsed.
2. Enter the NNTP host as a hostname, the provider’s port and TLS setting, your username and password, and the number of connections allowed by your plan.
3. Under **Advanced settings**, choose the number of requests per connection and simultaneous downloads (1–16 each). Leave early extraction off if your archives need repair before extraction.
4. If you use WireGuard, select its profile in the same dialog. Select **Save** once. Streamarr applies VPN protection first, saves the NNTP settings and registers the service when it is ready. You can also save a VPN profile before entering credentials.

New jobs pick up these settings without a restart. Jobs in progress keep their current connection pool. Leave the password blank to keep it when changing limits. Enter a password when changing the host, port, TLS mode or username. Configure indexer API keys separately under [Indexers](indexers.md).

### WireGuard for downloads

Each built-in downloader can run its own WireGuard tunnel. A fresh downloader starts in direct mode. If you require a VPN, set it up **before** enabling downloads. Each service runs the tunnel in its own process. It needs no shared socket, extra container, host routing changes, `NET_ADMIN` capability or `/dev/net/tun` device.

1. Export a separate WireGuard device profile for each downloader. Two different VPN servers can still use the same device key. Use separate keys so the connections stay independent.
2. Open **Administration → Downloaders** over HTTPS. Choose **Edit** on the built-in service, or **Use service** when adding it. In setup, use the pencil icon to edit an existing entry.
3. Turn on **WireGuard**, choose the `.conf` file and select **Save**. When adding a downloader, Streamarr applies the VPN setting before registering it for downloads. The list shows the VPN status for each service.
4. Look for the green shield next to the downloader name. Each service has its own card. Each protected service shows its public VPN IP, VPN endpoint, last handshake and traffic totals. The public IP can differ from the endpoint.

Each connected downloader checks its public IP through the VPN over HTTPS at ipify.org when the tunnel connects and every five minutes afterwards, even with no app open. The overview reads the cached result. If the check fails, the downloader retries after one minute and never falls back to a direct connection. Disconnecting or changing profiles clears the saved result.

To switch profiles, wait for active transfers to finish, choose a new file under **Edit** and select **Save**. Leave the file empty to keep the existing profile. **Cancel** discards pending changes.

Use a file up to 16 KiB with one interface and one peer. Supply a numeric endpoint IP and UDP port, a DNS server IP reachable through the tunnel, and one address per IP version in use. Set `AllowedIPs` to `0.0.0.0/0` for IPv4, `::/0` for IPv6, or both for a dual-stack tunnel. Streamarr rejects split routes and scripts. Allow outbound UDP to the profile endpoint in the host or network firewall.

The tunnel carries the downloader's DNS requests, NZB or torrent file retrieval, YouTube lookups and payload transfers. It also carries tracker requests and supported peer discovery. The Torrent service uses outgoing TCP peers in VPN mode. It does not open a direct peer listener. Indexer searches run on the server. Job requests and callbacks stay on the service network.

**If the tunnel goes down**, the affected service blocks download traffic and retries the tunnel. A missing or unreadable saved profile also blocks downloads. Check the endpoint, UDP access and device key before reimporting a profile. To allow direct connections again, turn off **WireGuard** in **Edit**, confirm direct downloads and select **Save**. This also applies to queued jobs. Select **Remove profile** only if you want to erase the saved profile.

Back up the complete `/data` directory of each downloader, including its SQLite database and `.vpn-required` marker, and protect the shared signing secret separately. The API encrypts each profile before sending it to the service. After rotating the shared secret, reimport the original profiles. An empty replacement data directory is a new installation.

### Archive limits

The Usenet downloader checks RAR, ZIP and split 7z archives before importing their contents. For split 7z, the NZB must list a single set starting with `.7z.001`, followed by `.7z.002` and so on without gaps. Extraction runs after any necessary repairs. A generic `.001` suffix alone does not identify a 7z volume.

The same limits apply to direct unpack and extraction after a transfer. Each job allows up to 4,096 entries, 512 GiB of extracted data and a 200-fold expansion. The most restrictive limit applies. Archive listings have an 8 MiB limit and a one-minute timeout. Extraction stops after one hour. Leave room for both the original volumes and the extracted files.

An incomplete direct unpack can be retried after download and repair. If a valid archive exceeds these limits, use a smaller release. A failed job never publishes a partially verified archive.

### Administrator API

| Operation | Purpose |
| --- | --- |
| `GET /api/downloaders/internal/usenet` | Read the host, port, TLS flag, username and connection count. The password is omitted. |
| `PUT /api/downloaders/internal/usenet` | Supply `host`, `port`, `tls`, `username` and `connections`. Optional fields are `pipeline_requests`, `max_concurrent_jobs` and `direct_unpack`. Supply `password` on first setup and when changing host, port, TLS or username. |
| `GET /api/downloaders/{downloader_id}/status` | Read queue state, counters, connections or peers, and WireGuard status including the cached public IP. Use the downloader UUID, or `usenet`, `torrent` or `ytdlp` for discovery. The response excludes keys and profile data. |
| `PUT /api/downloaders/internal/{service}/wireguard` | Supply `enabled` and the profile text in `profile` on first use. Disabling an active VPN requires `confirm_direct: true`. Set `remove: true` as well to forget the saved profile. |
| `GET /api/downloads/queue` | Read a page of jobs with live status and counts. Use `page` and `per_page` (default 24, maximum 100). Filter by `group`, `search` or `user_guid`. |
| `POST /api/downloads/control/{downloader_id}/{action}` | Use a registered downloader UUID and either `pause` or `resume`. The server checks storage before resuming. |
| `POST /api/downloads/{download_id}/retry-submission` | Retry one pending job after restoring indexer access. A 409 means the server could not confirm a new submission. |

For the server queue, keep `overview.revision` from the first page. Pass it as `known_revision` when checking for progress. A response with `updates` replaces live progress only. A response with `items` replaces the page and its counters. Fetch the page without a revision periodically to pick up imports and other changes to the saved history.

Use an authenticated, protected connection. A provider directory error means the API cannot access its configuration mount. In Compose, the API writes to `/run/streamarr-nntp` and the Usenet service reads that directory. Protect the backing directory when taking backups.

### Paths and callbacks

The default stack shares each completed-download folder with the server.

| Service | Service path | Server and worker path |
| --- | --- | --- |
| Usenet | `/downloads` | `/usenet-downloads` |
| Torrent | `/downloads` | `/torrent-downloads` |
| YouTube | `/downloads` | `/ytdlp-downloads` |

**Update the API, worker and bundled downloaders together.** The API and worker sign job requests. The downloaders sign callbacks to `/api/webhooks/usenet`, `/api/webhooks/torrent` and `/api/webhooks/ytdlp`. Earlier clients and services cannot authenticate these requests. Running jobs and pending events stay in the per-service SQLite database.

Compose provisions the signing key automatically. For a custom deployment, use the same strong random value for `DOWNLOADER_WEBHOOK_SECRET` on the API and worker and `WEBHOOK_SECRET` on each downloader. Only the operator can set `WEBHOOK_URL`. Callbacks always go directly to that address, including retries. Keep clocks synchronized within five minutes. Rotate the key across these services together if it may have been exposed.

Only `GET /api/health` is public. Keep job and callback traffic inside a trusted service network. Signatures protect integrity. Use TLS on links between hosts to keep the contents private. Check service health with `docker compose ps`.

## Managing downloaders

Open **Administration → Downloaders**. Choose **Use service** for a detected instance. To connect another instance of Streamarr Usenet or Streamarr Torrent, choose **Add Downloader**, enter a label, select the service and provide its base URL. Use an address the API and worker can reach. For HTTPS, keep certificate verification enabled.

Each instance must use the same signing key as the server and make completed files available to the worker. If the bundled service is configured, Streamarr uses it exclusively for that protocol, including retries. This keeps downloads on the configured VPN path.

### Set a speed limit per downloader

Select the speedometer on a registered downloader card. Choose a preset or enter a whole number in **KiB/s**, then select **Save**. The limit covers all downloads on that service and survives restarts. A change leaves the other downloaders and the pause state alone.

Select **Unlimited** or enter `0` to remove the limit. Usenet accepts limits starting at 1 KiB/s. Torrent needs at least 16 KiB/s for a full block. For example, limit background torrents to 1 MiB/s and leave Usenet unrestricted.

## Monitoring the download queue

Each built-in downloader gives all available download slots to the highest active priority.

1. **Play now** downloads a missing title when someone presses Play.
2. **Next episode** prefetches the following episode when **Prefetch next episode** is enabled in **Libraries → Shows → General**.
3. **Background** covers regular downloads, including library updates.

Lower priorities yield at the next checkpoint and resume automatically. Pressing Play for a queued or running episode raises its priority in place. Explicit pauses and speed limits stay in effect. Browsing a library or checking availability leaves priorities unchanged.

For movies and episodes requested with **Play now** and episodes fetched with **Next episode**, Streamarr starts generating seek previews as soon as the import finishes. It checks for missing credits and compares episodes in the same season to find missing intros. Playback can start while the previews are still being generated. For background downloads, preview generation starts at playback.

If a Usenet provider temporarily stops responding, the downloader keeps the same jobs and their saved progress. It retries when the provider is available again. Check the provider settings if the queue stays idle.

**Dashboard → Active Downloads** shows transfers in progress. **Administration → Downloads** refreshes automatically. Active transfers appear first, ordered by progress. Search by title, episode number, release, downloader or user. The search covers the entire history. The numbers on the status filters count all jobs, including those outside the search results. The link under the total rate opens **Downloaders**.

- **Pause all** and **Resume all** affect the configured queue across clients.
- Use the pause or resume action on a card to control a single transfer. Pausing a torrent frees its download slot. When you resume it, the client checks the pieces already on disk before requesting missing data.
- The **Failed** filter includes cancelled jobs. Review the error details before removing entries. The confirmation shows how many jobs will be removed. Clearing the history leaves imported files in the library.

**Download complete. Import unconfirmed.** means the downloader has finished, but Streamarr has no record of a successful import. Check the [import status](#recovering-an-interrupted-import) before requesting the same release again. Streamarr hides pause and resume controls for finished transfers.

## Restoring indexer access

If an indexer returns HTTP 401 or 403, Streamarr stops automatic submission attempts for that job. Check your API key and account status with the indexer. Repeated requests for the same release can trigger a lock.

After restoring access, open **Administration → Downloads** and select **Retry after restoring access** on the pending job. Streamarr checks the original downloader first. It sends the job again only if the downloader confirms that the ID is missing. The job keeps its ID and priority. If the check fails, verify that the downloader is reachable before trying again.

## Recovering an interrupted import

If a service accepts a job but the response is lost, Streamarr retries on the same instance with the same job ID. This prevents a second transfer of the same release.

After a transfer finishes, Streamarr saves the import path and file list. If the library mount is temporarily unavailable, restore the mount and let the worker retry. A missing mount does not blacklist the release. The worker stops after seven deliveries. Check storage and worker logs before reimporting.

For a video with a hexadecimal filename, the Usenet downloader can identify a single archive by matching the file identifier across its volumes and the extracted video. The server checks the signed file list, file size, NZB title, selected release and expected movie or episode. If the identity check fails, Streamarr skips that source for the title, even if it appears under a second listing. Check the existing files before selecting a different release.

## A completed download still will not play

1. Check that the selected [indexer categories](indexers.md) match the release and its protocol has a configured client.
2. For Usenet, check provider access, verification and extraction. A transfer can reach 100% before processing is complete.
3. Check the worker can read the finished file through its container path. Review webhook errors and [Tasks and Logs](monitoring.md).
4. Confirm the import matched the intended movie, episode, album or book. Review [import mode and recovery](acquisition.md#inspect-and-recover-files) before deleting the download copy.
