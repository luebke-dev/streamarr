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

Use the [built-in downloader settings](../../../docs/docs/administration/downloaders.md#the-built-in-downloader-services) in Streamarr. Keep the service on the internal network. Configure NNTP credentials separately from the indexer key.

The API writes `/run/streamarr-nntp/provider.json` with mode `0600`. This file contains the password. Protect the directory and backups, mount it read-only for the downloader and match the service user IDs. The file takes precedence over environment settings for new jobs. A health check can report configuration presence without connecting to the provider.

Enable [WireGuard for downloads](../../../docs/docs/administration/downloaders.md#wireguard-for-downloads) in the service entry before starting jobs that require a VPN. NZB retrieval, NNTP connections and DNS use this downloader’s own tunnel. Keep the whole `/data` volume across upgrades.

## Quickstart (Docker)

For an isolated test, bind the job API to loopback. Set `WEBHOOK_SECRET` in a private `usenet.env` file. Add the Usenet provider variables listed below. Use the same image tag as the backend and worker.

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

Only `GET /api/health` is public. Streamarr signs all other requests. The [shared transport](../../../apps/server/src/streamarr/modules/downloads/service_auth.py) handles authentication. See [paths and callbacks](../../../docs/docs/administration/downloaders.md#paths-and-callbacks) before upgrading.

### Create a download job

Example body for a signed `POST /api/jobs` request

```json
{
    "name": "My Download",
    "nzb_url": "https://example.com/file.nzb"
  }
```

Choose one NZB source.

- `nzb_url` — URL to an NZB file (fetched by the server)
- `nzb_content` — Base64-encoded NZB XML content

The following fields are optional.

- `priority` ranges from 1 to 10. Normal jobs use 1–8 and default to 5. Next-episode prefetch uses 9 and immediate playback uses 10. Each of the two higher tiers temporarily preempts lower tiers.
- `category` — Category tag (e.g. `tv`, `movies`)
- `destination` — Output directory under the download mount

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

### Manage jobs

- `GET /api/jobs` lists jobs.
- `GET /api/jobs/{id}` returns the current status.
- `POST /api/jobs/{id}/promote` raises a queued or running job to immediate playback. Add `?priority=prefetch` for the next episode. Promotion never lowers priority or resumes a paused job.
- `DELETE /api/jobs/{id}` cancels the job.

### Health check

```bash
curl http://127.0.0.1:3003/api/health
```

### Queue control

| Method and path | Action |
| --- | --- |
| `POST /api/jobs/{id}/pause` or `/resume` | Pause or resume one job. |
| `GET /api/status` | Return queue state, job counts, active NNTP connections and cached WireGuard information to Streamarr. |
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
| `WEBHOOK_URL` | _(empty)_ | Only callback destination, including for retries |
| `WEBHOOK_SECRET` | Required | Signing key shared with the Streamarr backend and worker |
| `WEBHOOK_TIMEOUT_SECS` | `10` | Webhook HTTP timeout |
| `WEBHOOK_MAX_RETRIES` | `3` | Webhook retry count with exponential backoff |
| `RUST_LOG` | `usenet_downloader=info,tower_http=info` | Log level |

## Build locally

```bash
cargo build --release --locked
./target/release/usenet-downloader
```
