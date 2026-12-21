---
description: Compare Streamarr Compose profiles, Helm and Podman units. Plan a safe database migration, storage, network access and recovery before upgrading.
---

# Deployment options

Use [Docker Compose on Linux](../getting-started/installation.md) for a first installation. The repository's `compose.yaml` includes the same production file as the standalone download. [`compose.dev.yaml`](../developer-guide/overview.md#running-the-full-stack) is the source-build stack.

| Deployment | Best fit | Before you start |
| --- | --- | --- |
| Compose | One Linux server | Choose a persistent data directory. Enable extra services only when needed. |
| Helm | A managed Kubernetes environment | Supply images, credentials, storage and an accessible database for the migration hook. |
| Podman Quadlet | A manually managed systemd host | Adapt the unit files, network, mounts and published ports to the host. |

## Service topology and ports

The production Compose frontend publishes `127.0.0.1:3000` and proxies API and WebSocket traffic. The backend, PostgreSQL, Redis, worker and scheduler stay on the internal network. Set `FRONTEND_BIND` and `FRONTEND_PORT` to change the published address. For a remote reverse proxy, forward WebSocket upgrades as well as HTTP requests.

[Included services](../getting-started/installation.md#included-services) run on the private Compose network. Lightrays, the Link gateway, Usenet and Torrent start by default. The [gaming override](../getting-started/installation.md#game-containers) gives Lightrays host networking and Docker access. Review the [runner's network requirements](../administration/game-streaming.md) before launching games.

Upgrading an older stack? Remove `monitoring` from the profile list. Compose no longer manages coturn, Prometheus or Grafana. Confirm external relay connectivity and preserve monitoring data before retiring any older services.

## Kubernetes (Helm)

Use the [local chart](https://github.com/luebke-dev/streamarr/tree/main/deployment/helm/streamarr) and check the values for your release. Compose image names do not map directly to all chart defaults. Review the rendered image references, pull secrets, ingress and storage before installation.

!!! warning "Prepare the database before the first migration"
    The migration Job is a **pre-install** and **pre-upgrade** hook. A new database and Secret created as regular resources by the same release cannot be assumed to exist when it runs. For a first installation, pre-provision a reachable database and the referenced Secrets, or manage migrations separately before starting application workloads.

A minimal **rendering example** for an existing PostgreSQL database follows. Replace the sample host and Secret names. Configure your images and storage separately.

```yaml title="my-values.yaml"
secrets:
  existingSecret: streamarr-keys
postgres:
  enabled: false
  external:
    host: database.example.org
    port: 5432
    database: streamarr
    user: streamarr
    existingSecret:
      name: streamarr-database
      passwordKey: password
downloaders:
  torrent:
    service:
      dhtNodePort: 0
```

```bash
helm lint ./deployment/helm/streamarr -f my-values.yaml
helm template streamarr ./deployment/helm/streamarr \
  --namespace streamarr -f my-values.yaml
```

The application Secret needs `secret-key`, `lightrays-jwt-secret` and `downloader-webhook-secret`. The example uses a separate database password Secret. For chart-managed PostgreSQL, also supply `postgres-password` in the application Secret.

- **Storage**. Use ReadWriteMany volumes for shared claims. With `hostPath`, place all components on nodes with access to the same storage at the same paths.
- **Media**. The chart includes one [Lightrays host](../administration/lightrays.md) for delivery, media analysis and transcoding. Place it using `lightrays.nodeSelector`. To share DRM devices, review `lightrays.gpu.enabled`. For vendor device plugins, set `lightrays.resources.limits`.
- **Gaming**. Set `lightrays.gaming=true` to start game pods using the session namespace and RBAC. Keep them on the node with the compositor sockets. Docker mode needs a trusted Docker host and socket.
- **Transfers**. The chart supports an in-cluster Usenet worker with a provider Secret and persistent state. Configure its image explicitly. Review the torrent DHT NodePort against your cluster's allowed range. Setting it to zero disables this NodePort.

## Podman quadlets

The [systemd units](https://github.com/luebke-dev/streamarr/tree/main/deployment/quadlets) supply SABnzbd as their downloader. Review them as templates before use. They have their own image references and port bindings, including direct access to the backend.

1. Choose reachable images and prepare `/etc/streamarr/streamarr.env`, readable only by the service administrator. Check the resolved credentials and absolute paths for each unit.
2. Install both `*.container` and `streamarr.network` under `/etc/containers/systemd/`. Check the subnet for overlaps. The units resolve each other by container name.
3. Review published ports, privileges and the container socket mounts. A service with runtime socket access can control the host's containers.
4. Reload systemd, inspect the generated units and start the database, Redis and search dependencies first. Verify the migration unit succeeds before starting the API, worker, scheduler and frontend.

See the [deployment notes](https://github.com/luebke-dev/streamarr/blob/main/deployment/README.md) for unit names and diagnostics.

## Migrations, secrets, Elasticsearch

| Platform | Migration owner | Secret source |
| --- | --- | --- |
| Compose | `migrate` runs Alembic after database readiness. API, worker and scheduler wait for success. | `DATA_DIR/secrets` |
| Helm | Migration Job when `migrations.enabled` is true | Kubernetes Secrets |
| Quadlet | `streamarr-migrate.service` | Environment file and unit configuration |

With production Compose, PostgreSQL serves search unless you enable `search`. The optional Elasticsearch service defaults to 9.2.0. Check compatibility before overriding `ES_IMAGE_TAG`.

## Observability and disaster recovery

[Monitoring](../administration/monitoring.md) covers the built-in tools and external metrics. Keep a [deployment snapshot](../getting-started/installation.md#updates-and-recovery) with the database and keys. Include media, game state, user files and any custom mounts in a separate backup. A [Link backup](../administration/link.md#backups-via-link) contains a database dump only.
