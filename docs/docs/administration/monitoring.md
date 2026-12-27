---
description: Diagnose Streamarr activity and service health in the admin interface. Inspect logs and collect API and worker metrics from a separate monitoring stack.
---

# Monitoring

## System health

Open **Administration → System health**. The page refreshes while visible. A new installation may show **Waiting for samples**.

| Panel | How to read it |
| --- | --- |
| Resources | Compare CPU, RAM, traffic and individual GPUs. Select a host from **All hosts** to isolate its graphs. Each GPU has its own pair of charts. |
| Disk usage | Multiple directories can share one disk. Check free space before starting a large job. |
| Services | Unavailable services appear first. Check the status of the database, Redis, search and download integrations. An indexer with no search or RSS sample in the past 24 hours can appear as **Unknown**. |

The API and Coordinator can run on the same machine. They then see the same host CPU and RAM. Network rates cover each service's network namespace. Avoid adding readings from shared hosts or interfaces.

CPU and traffic need two samples after a restart. Missing readings leave gaps. If a runner reports **GPU data only**, update that Coordinator instance for CPU, RAM and network counters. A host that misses a sample stays visible. Check its connection and credentials under [Coordinator](coordinator.md).

For a current session, open [Active Sessions](dashboard.md#active-playbacks). For an individual download, open [Downloads](downloaders.md#monitoring-the-download-queue). To inspect a [registered device](user-management.md#devices-and-sessions), open **Users**, select an account and choose **Devices**.

## Logs

- In **Administration → Logs**, choose a transcoding session. The log updates every three seconds while the page is visible. Scroll up to read older lines without jumping back to the end. Direct playback does not need a video transcode container.
- Filter **Activity Logs** by event type, severity, entity type and date. Compare the timestamp with **Tasks → Run History**.
- From the production Compose directory, use the commands below for process logs. Redact credentials, personal information, signed URLs and file paths before sharing output.

```bash
docker compose ps -a
docker compose logs --tail=100 backend worker
```

## Health endpoints

These paths belong to the backend HTTP service on port 8000, outside the `/api` prefix. Test them from the service network. A frontend proxy may serve a different response for these paths.

| Endpoint | Interpretation |
| --- | --- |
| `GET /healthz` | Liveness. The HTTP process can answer. |
| `GET /readyz` | Readiness. Checks PostgreSQL, Redis and Elasticsearch. Returns HTTP 503 with failed checks if any are unavailable. |

**Optional search matters here.** The current readiness handler checks Elasticsearch even on an installation without the optional `search` profile. If only that check is down, compare the deployment profiles with the individual checks before restarting the API. A liveness probe should use `/healthz`.

## Prometheus metrics

The standard Compose stack does not start Prometheus or Grafana. If you already operate a monitoring stack, run the scraper on a network that can reach the services below. Keep metrics private.

- **API**. The internal `/metrics` endpoint returns 404 when `METRICS_TOKEN` is unset and 403 for a missing or incorrect bearer token. Standard Compose generates a token. Mount only the metrics token read-only into the scraper, for example as `/run/secrets/streamarr_metrics`.
- **Worker**. The worker serves metrics separately on port 9100 by default. It aggregates the Taskiq processes in one container. Discover replicas separately to keep counters distinct.

For the production service names, adapt this example to your network and secret mount.

```yaml
scrape_configs:
  - job_name: streamarr-api
    metrics_path: /metrics
    authorization:
      credentials_file: /run/secrets/streamarr_metrics
    static_configs:
      - targets: ["backend:8000"]
  - job_name: streamarr-workers
    dns_sd_configs:
      - names: [worker]
        type: A
        port: 9100
```

The development stack uses `backend-python` for its API. Check the [deployment options](../deployment/overview.md) for other service names.

## Grafana dashboard

Import the [dashboard from the repository](https://github.com/luebke-dev/streamarr/blob/main/deployment/monitoring/grafana/dashboards/pyrate-overview.json) and select the Prometheus data source. Check the targets are up before interpreting empty panels. The dashboard covers API traffic, workers, downloads, the media catalog, caches and storage.
