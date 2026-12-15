---
description: Configure Streamarr’s built-in Usenet, BitTorrent and Spotify downloaders, or connect external download clients and manage the queue.
---

# Download Clients

Download clients fetch the releases found by your [indexers](indexers.md). streamarr.media speaks to two well-known external clients — **SABnzbd** (Usenet) and **Deluge** (BitTorrent) — and ships **three built-in Rust downloader services** for torrents, Usenet, and Spotify music.

## Supported client types

| Type | Protocol | What it is |
|------|----------|------------|
| **SABnzbd** | Usenet | External SABnzbd instance, authenticated with its API key |
| **Deluge** | BitTorrent | External Deluge instance, via its Web UI password |
| **Torrent service** (`torrent_downloader`) | BitTorrent | Built-in service using the librqbit engine |
| **Usenet service** (`usenet_downloader`) | Usenet | Built-in NNTP service with multi-server failover |
| **SpotDL** (`spotdl`) | Spotify | Built-in Spotify music service using librespot |

Streamarr selects a client by link type. NZBs go to the built-in Usenet downloader when configured. Magnet and torrent links prefer the built-in torrent downloader. If a built-in client fails, the worker retries within that client type. SABnzbd and Deluge are optional integrations for installations that explicitly configure them without the corresponding built-in downloader. Spotify links require SpotDL.

!!! note "SpotDL is a legacy name"
    The Spotify service is registered under the historical name *SpotDL*, but it does not use the spotdl tool — it downloads native OGG Vorbis audio through librespot.

## Managing downloaders

Navigate to **Admin → Downloaders** to see all configured download clients, with their **Label**, **Host**, **Type**, **SSL**/**Verify SSL** flags, and creation date. Each row can be edited or deleted.

Click **Add Downloader**, give the client a descriptive **Label**, and pick the **Downloader Type**. Each downloader record stores a host URL and, where needed, a credential:

| Type | Host | Credential |
|------|------|-----------|
| SABnzbd | Base URL of the instance, e.g. `http://sabnzbd:8080` | SABnzbd API key (Config → General in SABnzbd) |
| Deluge | Base URL of the Deluge Web UI, e.g. `http://deluge:8112` | Web UI password (stored in the API-key field) |
| Built-in services | Base URL of the service, e.g. `http://torrent-downloader:3000` | None |

!!! note "Registering the built-in torrent and Usenet services"
    The **Add Downloader** dialog currently offers SABnzbd, Deluge, and SpotDL. The built-in torrent and Usenet services are registered via the API instead — `POST /api/downloaders` with `type` set to `torrent_downloader` or `usenet_downloader` and `host` pointing at the service.

Saved API keys are never sent back to the browser; when editing, leave the field empty to keep the existing key. A downloader that is temporarily unreachable is retried with backoff and skipped for the current poll rather than failing your downloads outright.

## The built-in downloader services

Enable any combination of the `usenet`, `torrent` and `spotify` profiles in [Docker Compose](../getting-started/installation.md#optional-services). For example, set `COMPOSE_PROFILES=usenet,torrent,spotify` in `.env` and run `docker compose up -d`. Configure each service and register it in Streamarr.

=== "Torrent"

    Accepts magnet URIs and `.torrent` URLs via librqbit. DHT peer discovery can be toggled (`ENABLE_DHT`), concurrency is capped by `MAX_CONCURRENT_DOWNLOADS` (default 5), and finished downloads keep **seeding** until the configured `SEED_RATIO` is reached (`0` = no seeding).

=== "Usenet"

    A full NNTP client: multi-connection downloads over TLS, yEnc decoding with CRC32 checks, **PAR2 verify and repair** (recovery volumes are only fetched when actually needed), and **Direct Unpack** — archives are extracted with unrar while later volumes are still downloading, including password-protected releases. The primary server is set via `USENET_HOST`, `USENET_PORT`, `USENET_USERNAME`, `USENET_PASSWORD`, and `USENET_CONNECTIONS`; up to five prioritized backup servers (`BACKUP_SERVER_1_HOST`, …) provide **failover**, each with its own connection count and retention window. An optional global speed cap is available via `SPEED_LIMIT_KBPS`.

=== "Spotify"

    Downloads tracks as native OGG Vorbis through librespot — no re-encoding. Requires a **Spotify Premium** account. On first start the service logs an OAuth login URL; open it, sign in, and the callback (port 8898) completes authentication. Credentials are cached afterwards, so this is a one-time step. Audio quality is set with `BITRATE` (`96`, `160`, or `320`, default 320).

### Webhook callbacks

The built-in services report finished or failed jobs back to the backend via webhooks (`/api/webhooks/torrent`, `/api/webhooks/usenet`, `/api/webhooks/spotdl`), authenticated with a shared secret sent in the `X-Webhook-Secret` header. Both sides read it from the same environment variable:

- Backend: `DOWNLOADER_WEBHOOK_SECRET`
- Downloader containers: `WEBHOOK_SECRET` (plus `WEBHOOK_URL`)

!!! warning "The secret is mandatory"
    The webhook endpoints fail closed: if `DOWNLOADER_WEBHOOK_SECRET` is not set on the backend, callbacks are rejected and completed downloads will never be imported. The standard compose files wire this up for you.

When a job fails, the backend automatically tries an alternative link for the same release, and if none is left it blacklists the release and queues the next candidate.

### Volume and path mapping

Downloaders and backend share files through bind-mounted volumes, and a downloader reports paths *as seen inside its own container*. The backend translates them using a mount map, overridable with the `DOWNLOADER_MOUNT_MAP` environment variable (JSON: `{"<name>": ["<remote_prefix>", "<local_prefix>"]}`). The defaults mirror the standard compose mounts:

| Downloader | Path in downloader | Path in backend |
|------------|--------------------|-----------------|
| `torrent` | `/downloads` | `/torrent-downloads` |
| `spotdl` | `/data/downloads` | `/spotdl-downloads` |
| `usenet` | `/downloads` | `/downloads` |

Only override this if you change the volume layout — a wrong mapping makes imports fail even though downloads complete.

## Monitoring the download queue

Navigate to **Admin → Downloads** to watch the live queue. The table shows media type, title (linked to the media item), status, downloader, progress, speed, creation time, and which user started the download, with a free-text search and a status filter (*Pending, Queued, Downloading, Paused, Completed, Failed, Imported*). The status column also surfaces detail phases such as *"Searching for releases"*, *"Trying another release"*, and *"Importing into library"*.

Active downloads can be **paused**, **resumed**, or **deleted** from the actions column. Progress is refreshed by polling the clients every few seconds; completions from the built-in torrent and Spotify services arrive instantly via webhook.

### Pausing everything and capping the rate

The control card above the table works on the *queue*, not on a single item:

- **Pause all / Resume all** stop or restart every configured downloader at once — useful before maintenance, or when the line is needed for something else. The card shows the resulting state (*Queue paused* / *Queue running*) and survives a page reload because it is read back from the downloader.
- **Limit (KB/s)** caps the download rate; `0` removes the cap. Only downloaders that support a rate limit accept it — SABnzbd and the built-in usenet downloader do, Deluge and Spotify report "not supported".
- The chips next to the buttons show the **live aggregate rate**, how many downloads are **active** and how many are **queued**, plus a progress bar per running job with percentage, speed and transferred bytes.

All three actions are available over the API for scripted maintenance:

```bash
curl -X POST https://streamarr.example.com/api/downloads/control/pause -H "Authorization: Bearer $TOKEN"
curl -X POST https://streamarr.example.com/api/downloads/control/resume -H "Authorization: Bearer $TOKEN"
curl -X POST https://streamarr.example.com/api/downloads/control/speedlimit \
     -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"kbps": 5000}'
curl https://streamarr.example.com/api/downloads/overview -H "Authorization: Bearer $TOKEN"
```

A downloader that is unreachable does not break the page: it is reported per downloader (`reachable: false` plus the error) while the remaining queues stay visible.

The [admin dashboard](dashboard.md) also shows active download activity at a glance, and download metrics are exported for [monitoring](monitoring.md).
