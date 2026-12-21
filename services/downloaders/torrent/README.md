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

For normal operation enable the `torrent` Compose profile and follow the [downloader guide](../../../docs/docs/administration/downloaders.md#the-built-in-downloader-services). Keep the service on the internal network.

## Quickstart (Docker)

For an isolated test, bind the job API to loopback. Keep it private. The webhook secret authenticates outbound callbacks only. Choose a published image tag, for example `beta`.

```bash
docker run -d \
  --name torrent-downloader \
  -p 127.0.0.1:3002:3000 \
  -p 6881:6881 \
  -p 6881:6881/udp \
  -v torrent-data:/data \
  -v torrent-downloads:/downloads \
  ghcr.io/luebke-dev/streamarr-torrent:beta
```

## API

### Create a download job

```bash
curl -X POST http://127.0.0.1:3002/api/jobs \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "My Torrent",
    "magnet_uri": "magnet:?xt=urn:btih:..."
  }'
```

Choose one torrent source.

- `magnet_uri` — Magnet link
- `torrent_url` — URL to a .torrent file (fetched by the server)
- `torrent_content` — Base64-encoded .torrent file bytes

The following fields are optional.

- `name` — Display name (auto-detected from magnet/torrent if omitted)
- `priority` — 1-10, default 5 (higher = processed first)
- `category` — Category tag (e.g. `movies`, `tv`)
- `destination` — Override download directory
- `webhook_url` — Per-job webhook URL override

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

### List jobs

```bash
curl http://127.0.0.1:3002/api/jobs
```

### Get job status

Replace `JOB_ID` with the UUID returned by the create request.

```bash
curl http://127.0.0.1:3002/api/jobs/JOB_ID
```

### Cancel a job

```bash
curl -X DELETE http://127.0.0.1:3002/api/jobs/JOB_ID
```

### Health check

```bash
curl http://127.0.0.1:3002/api/health
```

### Job States

| Status | Description |
|---|---|
| `queued` | Waiting to start |
| `downloading` | Actively downloading |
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
| `WEBHOOK_URL` | _(empty)_ | Default webhook URL for notifications |
| `WEBHOOK_SECRET` | _(empty)_ | Shared callback secret sent in `X-Webhook-Secret` |
| `WEBHOOK_TIMEOUT_SECS` | `10` | Webhook HTTP timeout |
| `WEBHOOK_MAX_RETRIES` | `3` | Webhook retry count with exponential backoff |
| `RUST_LOG` | `torrent_downloader=info,tower_http=info` | Log level |

## Build locally

```bash
cargo build --release --locked
./target/release/torrent-downloader
```
