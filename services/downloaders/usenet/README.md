# usenet-downloader

HTTP API for downloading files from Usenet newsgroups via NZB files using NNTP with multi-connection support, progress tracking, and priority queuing.

## Features

- **REST API** — Create, monitor, and cancel Usenet downloads
- **Job Queue** — Priority-based async processing with configurable concurrency
- **SQLite** — Persistent job history (WAL mode) with crash recovery
- **Webhooks** — Configurable notifications with retries and exponential backoff
- **Multi-Connection** — Parallel NNTP connections for maximum throughput
- **TLS** — Encrypted connections to Usenet providers
- **yEnc Decoding** — Built-in binary content decoding
- **Docker** — Multi-stage build, Debian runtime image

## Requirements

- Usenet provider account (host, username, password)
- Docker or Rust with Cargo. The [container build](Containerfile) uses Rust 1.94.

## Streamarr setup

Enable the `usenet` Compose profile and configure the provider under **Extensions → Usenet provider (NNTP)** during setup. After setup, use the [administrator API](../../../docs/docs/administration/downloaders.md#usenet-provider) to update the provider. The indexer API key is separate.

The API writes `/run/streamarr-nntp/provider.json` with mode `0600`. This file contains the password. Protect the directory and backups, mount it read-only for the downloader and match the service user IDs. The file takes precedence over environment settings for new jobs. A health check can report configuration presence without connecting to the provider.

## Quickstart (Docker)

For an isolated test, bind the job API to loopback. Keep it private. The webhook secret authenticates outbound callbacks only. Supply provider variables in a private `usenet.env` file using the names below. Choose a published image tag, for example `beta`.

```bash
docker run -d \
  --name usenet-downloader \
  -p 127.0.0.1:3003:3000 \
  -v usenet-data:/data \
  -v usenet-downloads:/downloads \
  --env-file ./usenet.env \
  ghcr.io/luebke-dev/streamarr-usenet:beta
```

## API

### Create a download job

```bash
curl -X POST http://127.0.0.1:3003/api/jobs \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "My Download",
    "nzb_url": "https://example.com/file.nzb"
  }'
```

Choose one NZB source.

- `nzb_url` — URL to an NZB file (fetched by the server)
- `nzb_content` — Base64-encoded NZB XML content

The following fields are optional.

- `priority` — 1-10, default 5 (higher = processed first)
- `category` — Category tag (e.g. `tv`, `movies`)
- `destination` — Override download directory
- `webhook_url` — Per-job webhook URL override

Example fields from a `201 Created` response

```json
{
  "id": "a1b2c3d4-...",
  "name": "My Download",
  "status": "queued",
  "priority": 5,
  "progress": 0,
  "created_at": "2026-03-14T23:45:25Z"
}
```

### List jobs

```bash
curl http://127.0.0.1:3003/api/jobs
```

### Get job status

Replace `JOB_ID` with the UUID returned by the create request.

```bash
curl http://127.0.0.1:3003/api/jobs/JOB_ID
```

### Cancel a job

```bash
curl -X DELETE http://127.0.0.1:3003/api/jobs/JOB_ID
```

### Health check

```bash
curl http://127.0.0.1:3003/api/health
```

### Queue control

| Method and path | Action |
| --- | --- |
| `POST /api/jobs/{id}/pause` or `/resume` | Pause or resume one job. |
| `GET /api/control` | Read `paused` and `speed_limit_kbps`. |
| `POST /api/control/pause` or `/api/control/resume` | Change the queue state. |
| `POST /api/control/speedlimit` | Send a JSON object such as `{"kbps": 2048}`. Use zero to remove the limit. |

### Job States

| Status | Description |
|---|---|
| `queued` | Waiting to start |
| `downloading` | Actively downloading |
| `paused` | Paused by the operator |
| `completed` | Successfully downloaded |
| `failed` | Download failed |
| `cancelled` | Manually cancelled |

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `SERVER_HOST` | `0.0.0.0` | HTTP server bind address |
| `SERVER_PORT` | `3000` | HTTP server port |
| `DATABASE_PATH` | `/data/usenet.db` | SQLite database path |
| `DOWNLOAD_DIR` | `/downloads` | Directory for downloaded files |
| `DOWNLOAD_TEMP_DIR` | `/downloads/.tmp` | Temp directory for in-progress downloads |
| `DOWNLOAD_MAX_CONCURRENT_JOBS` | `3` | Maximum parallel downloads |
| `USENET_HOST` | _(empty)_ | Usenet server hostname |
| `USENET_PORT` | `563` | Usenet server port |
| `USENET_TLS` | `true` | Enable TLS encryption |
| `USENET_USERNAME` | _(empty)_ | Usenet account username |
| `USENET_PASSWORD` | _(empty)_ | Usenet account password |
| `USENET_CONNECTIONS` | `20` | Number of parallel NNTP connections |
| `NNTP_TIMEOUT_SECS` | `60` | NNTP timeout in seconds |
| `NNTP_PIPELINE_REQUESTS` | `2` | Requests in flight per connection |
| `SPEED_LIMIT_KBPS` | `0` | Initial queue speed limit |
| `WEBHOOK_URL` | _(empty)_ | Default webhook URL for notifications |
| `WEBHOOK_SECRET` | _(empty)_ | Shared callback secret sent in `X-Webhook-Secret` |
| `WEBHOOK_TIMEOUT_SECS` | `10` | Webhook HTTP timeout |
| `WEBHOOK_MAX_RETRIES` | `3` | Webhook retry count with exponential backoff |
| `RUST_LOG` | `usenet_downloader=info,tower_http=info` | Log level |

## Build locally

```bash
cargo build --release --locked
./target/release/usenet-downloader
```
