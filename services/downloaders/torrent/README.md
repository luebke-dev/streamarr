# torrent-downloader

HTTP API for downloading files from torrent magnet links and .torrent files with DHT support, priority queuing, and progress tracking.

## Features

- **REST API** — Create, monitor, and cancel torrent downloads
- **Job Queue** — Priority-based async processing with configurable concurrency
- **SQLite** — Persistent job history (WAL mode) with crash recovery
- **Webhooks** — Configurable notifications with retries and exponential backoff
- **DHT** — Distributed hash table for peer discovery
- **Seeding** — Configurable seed ratio before completion
- **Docker** — Multi-stage build, minimal Alpine image

## Requirements

- Docker or Rust with Cargo. The [container build](Containerfile) uses Rust 1.94.

## Streamarr setup

Use the [built-in downloader settings](../../../docs/docs/administration/downloaders.md#the-built-in-downloader-services) in Streamarr. Keep the service on the internal network. Streamarr signs requests to `GET /api/status` for queue statistics, live peers and cached WireGuard information. The signed `POST /api/control/pause` and `POST /api/control/resume` operations affect this whole queue. The service persists the pause state in SQLite.

Enable [WireGuard for downloads](../../../docs/docs/administration/downloaders.md#wireguard-for-downloads) in the service entry before starting jobs that require a VPN. Torrent file retrieval, trackers, DNS, supported peer discovery and outgoing peer connections use this downloader’s own tunnel. Keep the whole `/data` volume across upgrades.

## Quickstart (Docker)

For an isolated test, bind the job API to loopback. Set `WEBHOOK_SECRET` in a private `torrent.env` file. Use the same image tag as the backend and worker.

```bash
docker run -d \
  --env-file ./torrent.env \
  --name torrent-downloader \
  -p 127.0.0.1:3002:3000 \
  -p 6881:6881 \
  -p 6881:6881/udp \
  -v torrent-data:/data \
  -v torrent-downloads:/downloads \
  ghcr.io/luebke-dev/streamarr-torrent:beta
```

## API

Only `GET /api/health` is public. Streamarr signs all other requests. The [shared transport](../../../apps/server/src/streamarr/modules/downloads/service_auth.py) handles authentication. See [paths and callbacks](../../../docs/docs/administration/downloaders.md#paths-and-callbacks) before upgrading.

### Create a download job

Example body for a signed `POST /api/jobs` request

```json
{
    "name": "My Torrent",
    "magnet_uri": "magnet:?xt=urn:btih:..."
  }
```

Choose one torrent source.

- `magnet_uri` — Magnet link
- `torrent_url` — URL to a .torrent file (fetched by the server)
- `torrent_content` — Base64-encoded .torrent file bytes

The following fields are optional.

- `name` — Display name (auto-detected from magnet/torrent if omitted)
- `priority` ranges from 1 to 10. Normal jobs use 1–8 and default to 5. Next-episode prefetch uses 9 and immediate playback uses 10. Each of the two higher tiers temporarily preempts lower tiers.
- `category` — Category tag (e.g. `movies`, `tv`)
- `destination` — Output directory under the download mount

Example fields from a `201 Created` response

```json
{
  "id": "a1b2c3d4-...",
  "name": "My Torrent",
  "status": "queued",
  "priority": 5,
  "progress": 0,
  "created_at": "2026-03-14T23:45:25Z"
}
```

### Manage jobs

- `GET /api/jobs` lists jobs.
- `GET /api/jobs/{id}` returns the current status.
- `GET /api/status/jobs?ids=…` returns final transfer outcomes for up to 128 comma-separated job UUIDs. The server signs this request and checks the import separately.
- `POST /api/jobs/{id}/pause` pauses a queued or downloading torrent and frees its slot. The pause survives a service restart and a queue-wide resume.
- `POST /api/jobs/{id}/resume` returns the torrent to the queue at its existing priority. The service checks saved pieces before continuing. A queue-wide pause stays in effect.
- `POST /api/jobs/{id}/promote` raises a queued or running job to immediate playback. Add `?priority=prefetch` for the next episode. Promotion never lowers priority or resumes a paused job.
- `DELETE /api/jobs/{id}` cancels the job.

Each new job downloads into its own directory named after its UUID under the selected destination. Keep the directory intact while the job is paused. The client only reuses files inside the job's own directory.

### Health check

```bash
curl http://127.0.0.1:3002/api/health
```

### Job States

| Status | Description |
|---|---|
| `queued` | Waiting to start |
| `downloading` | Actively downloading |
| `paused` | Individually paused, waiting for a resume request |
| `seeding` | Download complete, seeding to target ratio |
| `completed` | Finished |
| `failed` | Download failed |
| `cancelled` | Manually cancelled |

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `SERVER_HOST` | `0.0.0.0` | HTTP server bind address |
| `SERVER_PORT` | `3000` | HTTP server port |
| `DATABASE_PATH` | `/data/torrent-downloader.db` | SQLite database path |
| `DOWNLOAD_DIR` | `/downloads` | Directory for downloaded files |
| `MAX_CONCURRENT_DOWNLOADS` | `5` | Maximum parallel downloads |
| `ENABLE_DHT` | `true` | Enable DHT for peer discovery |
| `LISTEN_PORT` | `6881` | Port for incoming torrent connections |
| `SEED_RATIO` | `0.0` | Seed ratio before marking complete (0 = no seeding) |
| `WEBHOOK_URL` | _(empty)_ | Only callback destination, including for retries |
| `WEBHOOK_SECRET` | Required | Signing key shared with the Streamarr backend and worker |
| `WEBHOOK_TIMEOUT_SECS` | `10` | Webhook HTTP timeout |
| `WEBHOOK_MAX_RETRIES` | `3` | Webhook retry count with exponential backoff |
| `RUST_LOG` | `torrent_downloader=info,tower_http=info` | Log level |

## Build locally

```bash
cargo build --release --locked
./target/release/torrent-downloader
```
