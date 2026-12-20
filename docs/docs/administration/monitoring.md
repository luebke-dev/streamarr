---
description: Monitor your Streamarr server with application metrics, Prometheus and Grafana.
---

# Monitoring

Use the admin area to check current activity and recent resource usage. You can also collect metrics with an external Prometheus installation.

## Monitoring in the admin UI

- The **[Admin Dashboard](dashboard.md)** shows system health, active streams, downloads, user counts, and storage at a glance.
- **Admin** → **Active Sessions** lists active media playback and games. Device sign-ins are listed under **Devices** and in each user's details.
- **Admin** → **System health** (`/admin/monitor`) shows recent CPU, memory, GPU, video memory, network and storage measurements when available. Redis holds up to 120 samples. At a 30-second interval this covers about an hour. Network rates reflect the API container's network interfaces. GPU measurements require access to the device or a compatible Lightrays server.
- **System health** also shows service checks. Indexer status reflects recent searches and RSS requests. Opening the page does not trigger a new search.
- **Tasks** shows running jobs and their history. Library scans and supported reindex jobs can stop between work units. Other jobs display progress only when the worker reports it.
- **Admin** → **Parties** shows all active watch parties: stat cards for **Active Parties**, **Connected Users**, and **Total Members**, and a table with name, owner, media, members, guest control, created/expires times. Admins can end a party, which disconnects all members.

### Logs

**Admin** → **Logs** combines two views:

**Transcoding session logs** — pick a transcoding session (each option shows title, user, and video/audio codec, with a green marker for running sessions), choose how many lines to tail (50–1000), and press **Load**. The **Auto** toggle re-fetches the log every few seconds for live monitoring.

**Activity Logs** — a filterable table of application events with columns **Created**, **Severity**, **Event Type**, **Entity Type**, and **Message**. Filter by event type, severity (`info` / `warning` / `error`), entity type, and date range.

!!! tip
    Full process logs go to the container's stdout — use `docker compose logs backend-python` (or `kubectl logs`). Set `LOG_LEVEL` and `LOG_FORMAT=json` on the apps/server/worker for structured log shipping; every API request is logged with a request ID that is also returned in the `X-Request-ID` response header.

## Health endpoints

The backend serves two unauthenticated probes at the application root (not under `/api`), intended for Docker healthchecks, Kubernetes probes, and load balancers:

| Endpoint | Purpose | Behavior |
|----------|---------|----------|
| `/healthz` | Liveness | Cheap, no external I/O — answers whether the process serves HTTP |
| `/readyz` | Readiness | Checks PostgreSQL, Redis, and Elasticsearch; returns **503** with per-check `up`/`down` status when any dependency is down |

## Prometheus metrics

**Backend** — the API exposes `/metrics` on port 8000: standard HTTP metrics (request counts, latency histograms, in-progress requests) plus `streamarr_*` domain metrics such as `streamarr_media_items_total`, `streamarr_downloads_total`, `streamarr_websocket_connections`, `streamarr_service_health`, and `streamarr_storage_bytes`. Database-backed gauges are refreshed by a sampler every 30 seconds (`STREAMARR_METRICS_SAMPLE_INTERVAL_SECONDS`).

!!! warning "Metrics are fail-closed"
    `/metrics` returns **404** until you set the `METRICS_TOKEN` environment variable on the backend, and then requires `Authorization: Bearer <token>`. The endpoint reveals route names, user counts, and latency data — keep it off the public internet even with a token.

**Worker** — each worker container uses `python -m streamarr.runtime.worker` to aggregate Taskiq process metrics on port `9100` (`WORKER_METRICS_PORT`): task throughput and failures (`streamarr_worker_task_events_total`), indexer and download counters, and a `streamarr_worker_up` gauge that reads 1 when any worker is ready. Counter files are private to each run. This port is unauthenticated, so expose it only on the internal container network.

```yaml
scrape_configs:
  - job_name: streamarr-backend
    metrics_path: /metrics
    authorization:
      credentials: <METRICS_TOKEN value>
    static_configs:
      - targets: ["backend-python:8000"]
  - job_name: streamarr-worker
    static_configs:
      - targets: ["worker:9100"]
```

!!! note
    With multiple worker replicas behind one Compose DNS name, scrapes round-robin across replicas. Counter rates summed across the job stay correct; for per-replica accuracy use per-instance discovery (e.g. Kubernetes pod discovery).

## Grafana dashboard

Run Prometheus and Grafana separately if you want external monitoring. Use `backend:8000` for production Compose and `backend-python:8000` for the development stack. Import `deployment/monitoring/grafana/dashboards/pyrate-overview.json` into your own Grafana instance.

| Panel group | Panels |
|-------------|--------|
| API traffic | Request rate, error rate, latency percentiles, requests by status, top-10 slowest API handlers |
| Library & users | Media items, media files, missing artwork, user/device/favorite/list signals |
| Downloads | Active downloads, status transitions & retries, downloader client jobs, indexer searches |
| Caches & rendering | Artwork cache files/size/events, rendered layout cache events and render p95 |
| Workers & realtime | Worker task events by category and status, WebSocket connections |
| Health & storage | Per-component service health, downloader client health, storage used per path |

## Postgres query statistics

The development Compose file and the Helm chart provision PostgreSQL with `pg_stat_statements` (tracking all statements) and slow-query logging: any statement over **500 ms** is written to the Postgres log. On other deployments, add the same server flags to get identical visibility.

```sql
SELECT calls, round(mean_exec_time) AS avg_ms, query
FROM pg_stat_statements
ORDER BY mean_exec_time DESC
LIMIT 10;
```

## Backlog fill

Monitoring a title does not download it. New releases are picked up by the RSS
sync, but a title that is monitored and has no file only moves when something
asks for it — either a favourites sweep or the bounded backlog fill:

| Setting | Meaning |
|---------|---------|
| `automation.backfill_max_per_run` | How many non-favourite missing leaves one sweep may search and grab. `0` (default) leaves the backlog untouched; the sweep then only handles favourites. |
| `automation.rss_max_grabs_per_tick` | Cap per RSS tick (default `3`). |
| `automation.favorites_autodownload_enabled` | Master switch for both the favourites sweep and the backlog fill. |

The sweep runs every six hours and takes the least recently searched items first,
so repeated runs walk through the backlog instead of retrying the same titles.
Without the cap a single sweep queued 285 downloads totalling 2.6 TB — the cap is
what turns "the whole library at once" into a controllable trickle.

For database backups and storage cleanup, see [Maintenance & Backups](maintenance.md).
